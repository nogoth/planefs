#!/usr/bin/env python3
"""
planefs.py — Mount an LLM agent as a POSIX filesystem. Inspired by Plan 9.

Install deps:
    pip install fusepy anthropic

Run:
    mkdir -p /tmp/planefs
    python planefs.py /tmp/planefs

With tools and memory:
    python planefs.py /tmp/planefs --tools ./tools/ --memory-dir ./memories/

With a name (for multi-agent chaining):
    python planefs.py /tmp/planefs --name researcher

Registry (auto-managed, default on):
    agents register themselves in /tmp/agents/registry on start
    and remove themselves on Ctrl+C
    cat /tmp/agents/registry  # see all running agents and their tools
    use --no-registry to opt out

Filesystem layout:
    /
    ├── README                  <- this file's purpose and protocol
    ├── name                    <- agent name (read-only)
    ├── memories/               <- persistent context, survives sessions
    │   ├── README
    │   └── <any>.md            <- create/edit freely
    ├── tools/
    │   ├── index               <- discover available tools
    │   ├── calc/               <- built-in: evaluate math
    │   │   ├── README
    │   │   ├── query
    │   │   └── result
    │   └── <ts_tool>/          <- loaded from --tools dir
    │       ├── README
    │       ├── query
    │       ├── result
    │       └── status
    └── llm/
        ├── README
        ├── prompt              <- write a message here
        ├── response            <- read the reply
        ├── status              <- idle | thinking | ready | error
        └── memories/           <- conversation history (read-only)
            ├── 0001_user.md
            ├── 0001_assistant.md
            └── ...

Multi-turn conversation:
    echo "what is the capital of France?" > /tmp/planefs/llm/prompt
    cat /tmp/planefs/llm/status
    cat /tmp/planefs/llm/response
    echo "what language do they speak?" > /tmp/planefs/llm/prompt
    cat /tmp/planefs/llm/response   # remembers France

Persistent memory:
    echo "user prefers concise answers" > /tmp/planefs/memories/prefs.md

Chaining agents:
    Mount a second agent at /tmp/planefs2 --name coder
    From the first agent's context, write to /tmp/planefs2/llm/prompt
    Read /tmp/planefs2/llm/response
    Pass results back into /tmp/planefs/llm/prompt

Unmount:
    fusermount -u /tmp/planefs   (Linux)
    umount /tmp/planefs          (Mac)
"""

import errno
import glob
import os
import re
import shlex
import stat
import subprocess
import time
import threading
from fuse import FUSE, FuseOSError, Operations


# ---------------------------------------------------------------------------
# Memory store
# ---------------------------------------------------------------------------

class MemoryStore:
    def __init__(self, memory_dir=None):
        self._persistent: dict = {}
        self._convo: dict = {}
        self._turn = 0
        self._lock = threading.Lock()

        if memory_dir and os.path.isdir(memory_dir):
            for path in glob.glob(os.path.join(memory_dir, "*.md")):
                name = os.path.basename(path)
                with open(path, "rb") as f:
                    self._persistent[name] = f.read()
            print(f"Loaded {len(self._persistent)} persistent memory file(s).")

    def list_persistent(self):
        with self._lock:
            return list(self._persistent.keys())

    def read_persistent(self, name):
        with self._lock:
            return self._persistent.get(name, b"")

    def write_persistent(self, name, data):
        with self._lock:
            self._persistent[name] = data

    def delete_persistent(self, name):
        with self._lock:
            self._persistent.pop(name, None)

    def list_convo(self):
        with self._lock:
            return list(self._convo.keys())

    def read_convo(self, name):
        with self._lock:
            return self._convo.get(name, b"")

    def append_exchange(self, user_msg, assistant_msg):
        with self._lock:
            self._turn += 1
            n = f"{self._turn:04d}"
            self._convo[f"{n}_user.md"] = user_msg.encode()
            self._convo[f"{n}_assistant.md"] = assistant_msg.encode()

    def build_messages(self, new_prompt):
        with self._lock:
            messages = []
            for key in sorted(self._convo.keys()):
                role = "user" if "_user" in key else "assistant"
                messages.append({"role": role, "content": self._convo[key].decode()})
            messages.append({"role": "user", "content": new_prompt})
            return messages

    def build_system(self):
        with self._lock:
            if not self._persistent:
                return None
            parts = ["You have the following persistent memory context:\n"]
            for name, content in sorted(self._persistent.items()):
                parts.append(f"--- {name} ---\n{content.decode()}\n")
            return "\n".join(parts)


# ---------------------------------------------------------------------------
# Built-in tools
# ---------------------------------------------------------------------------

class CalcTool:
    name = "calc"
    readme = """\
tool: calc
description: Evaluate a math expression and return the result.
interface:
  write: query  — a Python math expression
  read:  result — the computed answer
protocol:
  1. write your expression to ./query
  2. read ./result immediately (synchronous)
example:
  echo "2 ** 10" > query
  cat result
  # 1024
"""

    def __init__(self):
        self._result = b""

    def write_query(self, data):
        try:
            result = eval(data.decode().strip(), {"__builtins__": {}})
            self._result = str(result).encode() + b"\n"
        except Exception as e:
            self._result = f"error: {e}\n".encode()

    def read_result(self):
        return self._result


class LLMTool:
    readme = """\
tool: llm
description: Multi-turn conversation with a language model.
interface:
  write: prompt        — your message
  read:  status        — idle | queued | thinking | ready | error
  read:  response      — the model's latest reply
  read:  memories/<n>  — conversation history (read-only)
protocol:
  1. write your message to ./prompt
  2. poll ./status until "ready"
  3. read ./response
  4. repeat — history is preserved automatically
notes:
  - add persistent context by writing .md files to /memories/
  - conversation history lives in ./memories/
example:
  echo "what is the capital of France?" > prompt
  cat status && cat response
  echo "what language do they speak?" > prompt
  cat response   # remembers prior turn
"""

    def __init__(self, memory_store):
        self.memories = memory_store
        self._response = b""
        self._status = b"idle\n"
        self._lock = threading.Lock()
        self._queue = __import__("queue").Queue()
        t = threading.Thread(target=self._worker, daemon=True)
        t.start()

    def _worker(self):
        while True:
            prompt = self._queue.get()
            self._call(prompt)

    def write_prompt(self, data):
        prompt = data.decode().strip()
        with self._lock:
            self._status = b"queued\n"
            self._response = b""
        self._queue.put(prompt)

    def _call(self, prompt):
        with self._lock:
            self._status = b"thinking\n"
        try:
            messages = self.memories.build_messages(prompt)
            system = self.memories.build_system()
            api_key = os.environ.get("ANTHROPIC_API_KEY")

            if not api_key:
                time.sleep(0.5)
                result = f"[stub] You said: {prompt}\nSet ANTHROPIC_API_KEY for real responses.\n"
            else:
                import anthropic
                client = anthropic.Anthropic(api_key=api_key)
                kwargs = dict(
                    model="claude-haiku-4-5-20251001",
                    max_tokens=1024,
                    messages=messages,
                )
                if system:
                    kwargs["system"] = system
                r = client.messages.create(**kwargs)
                result = r.content[0].text

            self.memories.append_exchange(prompt, result)
            with self._lock:
                self._response = result.encode()
                self._status = b"ready\n"

        except Exception as e:
            with self._lock:
                self._response = f"error: {e}\n".encode()
                self._status = b"error\n"

    def read_response(self):
        with self._lock:
            return self._response

    def read_status(self):
        with self._lock:
            return self._status


# ---------------------------------------------------------------------------
# External TypeScript tool
# ---------------------------------------------------------------------------

class TSTool:
    def __init__(self, ts_path):
        self.ts_path = ts_path
        self.name = os.path.splitext(os.path.basename(ts_path))[0]
        self._result = b""
        self._status = b"idle\n"
        self._lock = threading.Lock()

    @property
    def readme(self):
        try:
            with open(self.ts_path) as f:
                source = f.read()
        except Exception as e:
            return f"error reading source: {e}\n".encode()

        match = re.search(r"/\*\*.*?\*/", source, re.DOTALL)
        if match:
            lines = match.group(0).splitlines()
            clean = [l.strip().lstrip("/*").strip() for l in lines if l.strip().lstrip("/*").strip()]
            header = "\n".join(clean)
        else:
            header = source

        return (
            f"tool: {self.name}\n"
            f"source: {self.ts_path}\n"
            f"interface:\n"
            f"  write: query  — space-separated CLI args (e.g. resolve-library-id --query react)\n"
            f"  read:  result — stdout from the tool (asynchronous)\n"
            f"  read:  status — idle | queued | running | ready | error\n"
            f"protocol:\n"
            f"  1. write CLI args to ./query (e.g. resolve-library-id --flag value)\n"
            f'  2. poll ./status until "ready"\n'
            f"  3. read ./result\n"
            f"notes:\n{header}\n"
        ).encode()

    def __init_queue(self):
        if not hasattr(self, "_queue"):
            import queue
            self._queue = queue.Queue()
            t = threading.Thread(target=self._worker, daemon=True)
            t.start()

    def _worker(self):
        while True:
            query = self._queue.get()
            self._run(query)

    def write_query(self, data):
        self.__init_queue()
        query = data.decode().strip()
        with self._lock:
            self._status = b"queued\n"
            self._result = b""
        self._queue.put(query)

    def _run(self, query):
        with self._lock:
            self._status = b"running\n"
        try:
            result = subprocess.run(
                ["bun", self.ts_path] + shlex.split(query),
                capture_output=True, text=True, timeout=30,
            )
            output = result.stdout or result.stderr or "(no output)\n"
            with self._lock:
                self._result = output.encode()
                self._status = b"ready\n"
        except subprocess.TimeoutExpired:
            with self._lock:
                self._result = b"error: tool timed out\n"
                self._status = b"error\n"
        except Exception as e:
            with self._lock:
                self._result = f"error: {e}\n".encode()
                self._status = b"error\n"

    def read_result(self):
        with self._lock:
            return self._result

    def read_status(self):
        with self._lock:
            return self._status


# ---------------------------------------------------------------------------
# Static content
# ---------------------------------------------------------------------------

def make_root_readme(name):
    return f"""\
agent: {name}
protocol: planefs

This is a planefs agent mounted as a POSIX filesystem.

directories:
  /memories/   — persistent context loaded on every LLM call
                 create, edit, or delete .md files freely
  /tools/      — available tools; read index then each README
  /llm/        — language model interface

quick start:
  cat /tools/index
  cat /tools/<n>/README
  echo "hello" > /llm/prompt && cat /llm/status && cat /llm/response

chaining agents:
  if other agents are mounted (e.g. /tmp/agent2/), you can pipe
  output from one into another's /llm/prompt or /tools/<n>/query.
  agents are independent — no shared state unless you write it explicitly.
  example:
    cat /tmp/agent1/llm/response | tee /tmp/agent2/llm/prompt
    cat /tmp/agent2/llm/response
""".encode()


PERSISTENT_MEMORY_README = b"""\
directory: /memories
description: Persistent context included as system prompt on every LLM call.
usage:
  create any .md file here to inject persistent context
  the model sees these on every turn automatically
  useful for: preferences, project context, long-term facts, agent roles
example:
  echo "you are a research assistant" > /tmp/planefs/memories/role.md
  echo "project: rewriting agentfs in Rust" > /tmp/planefs/memories/project.md
  echo "always respond in bullet points" > /tmp/planefs/memories/style.md
"""


def build_index(ts_tools):
    lines = [
        "tools available in this namespace:",
        "  calc — evaluate a math expression (synchronous)",
        "  llm  — multi-turn language model (asynchronous, poll status)",
    ]
    for t in ts_tools.values():
        lines.append(f"  {t.name} — TypeScript tool (asynchronous, poll status)")
    lines += [
        "",
        "to use a tool:",
        "  cat /tools/<name>/README   # learn the interface",
        "  echo <input> > /tools/<name>/query",
        "  cat /tools/<name>/status   # poll until ready (async tools)",
        "  cat /tools/<name>/result",
    ]
    return "\n".join(lines).encode() + b"\n"


# ---------------------------------------------------------------------------
# Filesystem
# ---------------------------------------------------------------------------

class PlaneFS(Operations):
    def __init__(self, name="agent", tools_dir=None, memory_dir=None):
        self._now = time.time()
        self._name = name
        self.memories = MemoryStore(memory_dir)
        self.calc = CalcTool()
        self.llm = LLMTool(self.memories)
        self.ts_tools: dict = {}

        if tools_dir:
            for ts_path in glob.glob(os.path.join(tools_dir, "**", "*.ts"), recursive=True):
                t = TSTool(ts_path)
                self.ts_tools[t.name] = t
            print(f"Loaded {len(self.ts_tools)} TypeScript tool(s): {list(self.ts_tools)}")

        self._index = build_index(self.ts_tools)
        self._root_readme = make_root_readme(name)

    # -----------------------------------------------------------------------
    # Helpers
    # -----------------------------------------------------------------------

    def _stat_dir(self):
        return dict(st_mode=stat.S_IFDIR | 0o755, st_nlink=2, st_size=0,
                    st_atime=self._now, st_mtime=self._now, st_ctime=self._now,
                    st_uid=os.getuid(), st_gid=os.getgid())

    def _stat_file(self, size=0, writable=False):
        mode = stat.S_IFREG | (0o644 if writable else 0o444)
        return dict(st_mode=mode, st_nlink=1, st_size=size,
                    st_atime=self._now, st_mtime=self._now, st_ctime=self._now,
                    st_uid=os.getuid(), st_gid=os.getgid())

    def _ts_tool_for_path(self, path):
        parts = path.strip("/").split("/")
        if len(parts) >= 2 and parts[0] == "tools":
            name = parts[1]
            if name in self.ts_tools:
                return self.ts_tools[name], (parts[2] if len(parts) > 2 else None)
        return None, None

    # -----------------------------------------------------------------------
    # FUSE ops
    # -----------------------------------------------------------------------

    def getattr(self, path, fh=None):
        if path in ("/", "/tools", "/llm", "/llm/memories", "/memories"):
            return self._stat_dir()

        if path == "/README":
            return self._stat_file(size=len(self._root_readme))
        if path == "/name":
            return self._stat_file(size=len(self._name.encode()) + 1)

        # Persistent memories
        if path == "/memories/README":
            return self._stat_file(size=len(PERSISTENT_MEMORY_README))
        if path.startswith("/memories/"):
            name = path[len("/memories/"):]
            if name in self.memories.list_persistent():
                return self._stat_file(size=len(self.memories.read_persistent(name)), writable=True)
            return self._stat_file(size=0, writable=True)

        # Conversation history
        if path.startswith("/llm/memories/"):
            name = path[len("/llm/memories/"):]
            if name in self.memories.list_convo():
                return self._stat_file(size=len(self.memories.read_convo(name)))
            raise FuseOSError(errno.ENOENT)

        # TS tools
        tool, filename = self._ts_tool_for_path(path)
        if tool is not None:
            if filename is None:
                return self._stat_dir()
            if filename == "README":
                return self._stat_file(size=len(tool.readme))
            if filename == "query":
                return self._stat_file(size=0, writable=True)
            if filename == "result":
                return self._stat_file(size=len(tool.read_result()))
            if filename == "status":
                return self._stat_file(size=len(tool.read_status()))
            raise FuseOSError(errno.ENOENT)

        # Built-ins
        sizes = {
            "/tools/index":        len(self._index),
            "/tools/calc":         None,  # dir
            "/tools/calc/README":  len(self.calc.readme),
            "/tools/calc/query":   0,
            "/tools/calc/result":  len(self.calc.read_result()),
            "/llm/README":         len(self.llm.readme),
            "/llm/prompt":         0,
            "/llm/response":       len(self.llm.read_response()),
            "/llm/status":         len(self.llm.read_status()),
        }
        if path in sizes:
            if sizes[path] is None:
                return self._stat_dir()
            writable = path in ("/tools/calc/query", "/llm/prompt")
            return self._stat_file(size=sizes[path], writable=writable)

        raise FuseOSError(errno.ENOENT)

    def readdir(self, path, fh):
        if path == "/":
            return [".", "..", "README", "name", "tools", "llm", "memories"]
        if path == "/tools":
            return [".", "..", "index", "calc"] + list(self.ts_tools.keys())
        if path == "/tools/calc":
            return [".", "..", "README", "query", "result"]
        if path == "/llm":
            return [".", "..", "README", "prompt", "response", "status", "memories"]
        if path == "/llm/memories":
            return [".", ".."] + self.memories.list_convo()
        if path == "/memories":
            return [".", "..", "README"] + self.memories.list_persistent()

        tool, filename = self._ts_tool_for_path(path)
        if tool is not None and filename is None:
            return [".", "..", "README", "query", "result", "status"]

        raise FuseOSError(errno.ENOENT)

    def read(self, path, size, offset, fh):
        if path == "/README":
            return self._root_readme[offset:offset + size]
        if path == "/name":
            data = self._name.encode() + b"\n"
            return data[offset:offset + size]

        if path == "/memories/README":
            return PERSISTENT_MEMORY_README[offset:offset + size]
        if path.startswith("/memories/"):
            name = path[len("/memories/"):]
            data = self.memories.read_persistent(name)
            return data[offset:offset + size]

        if path.startswith("/llm/memories/"):
            name = path[len("/llm/memories/"):]
            data = self.memories.read_convo(name)
            return data[offset:offset + size]

        tool, filename = self._ts_tool_for_path(path)
        if tool is not None and filename:
            data = {"README": tool.readme, "result": tool.read_result(),
                    "status": tool.read_status(), "query": b""}.get(filename)
            if data is None:
                raise FuseOSError(errno.ENOENT)
            return data[offset:offset + size]

        table = {
            "/tools/index":       self._index,
            "/tools/calc/README": self.calc.readme,
            "/tools/calc/result": self.calc.read_result(),
            "/tools/calc/query":  b"",
            "/llm/README":        self.llm.readme,
            "/llm/response":      self.llm.read_response(),
            "/llm/status":        self.llm.read_status(),
            "/llm/prompt":        b"",
        }
        if path in table:
            return table[path][offset:offset + size]

        raise FuseOSError(errno.ENOENT)

    def write(self, path, buf, offset, fh):
        if path.startswith("/memories/") and path != "/memories/README":
            name = path[len("/memories/"):]
            existing = self.memories.read_persistent(name)
            self.memories.write_persistent(name, existing + buf if offset > 0 else buf)
            return len(buf)

        tool, filename = self._ts_tool_for_path(path)
        if tool is not None and filename == "query":
            tool.write_query(buf)
            return len(buf)

        if path == "/tools/calc/query":
            self.calc.write_query(buf)
            return len(buf)
        if path == "/llm/prompt":
            self.llm.write_prompt(buf)
            return len(buf)

        raise FuseOSError(errno.EACCES)

    def create(self, path, mode, fi=None):
        if path.startswith("/memories/") and path.endswith(".md"):
            name = path[len("/memories/"):]
            self.memories.write_persistent(name, b"")
            return 0
        raise FuseOSError(errno.EACCES)

    def unlink(self, path):
        if path.startswith("/memories/") and path != "/memories/README":
            self.memories.delete_persistent(path[len("/memories/"):])
            return
        raise FuseOSError(errno.EACCES)

    def open(self, path, flags):
        return 0

    def truncate(self, path, length, fh=None):
        if path.startswith("/memories/") and path != "/memories/README":
            if length == 0:
                self.memories.write_persistent(path[len("/memories/"):], b"")
            return
        tool, filename = self._ts_tool_for_path(path)
        if tool is not None and filename == "query":
            return
        if path in ("/tools/calc/query", "/llm/prompt"):
            return
        raise FuseOSError(errno.EACCES)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

REGISTRY_PATH = "/tmp/agents/registry"


def registry_add(name, mountpoint, tools):
    """Add this agent to the shared registry file."""
    os.makedirs(os.path.dirname(REGISTRY_PATH), exist_ok=True)

    # Read existing entries, remove any stale entry for this mountpoint
    entries = []
    if os.path.exists(REGISTRY_PATH):
        with open(REGISTRY_PATH) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    parts = line.split("\t")
                    if len(parts) >= 2 and parts[1] != mountpoint:
                        entries.append(line)

    tool_list = ", ".join(["calc", "llm"] + list(tools)) or "calc, llm"
    entries.append(f"{name}\t{mountpoint}\t{tool_list}")

    with open(REGISTRY_PATH, "w") as f:
        f.write("# planefs agent registry\n")
        f.write("# name\tmountpoint\ttools\n")
        for entry in sorted(entries):
            f.write(entry + "\n")

    print(f"Registered in {REGISTRY_PATH}")


def registry_remove(mountpoint):
    """Remove this agent from the registry on unmount."""
    if not os.path.exists(REGISTRY_PATH):
        return
    entries = []
    with open(REGISTRY_PATH) as f:
        for line in f:
            line = line.strip()
            if line.startswith("#") or not line:
                entries.append(line)
                continue
            parts = line.split("\t")
            if len(parts) >= 2 and parts[1] != mountpoint:
                entries.append(line)
    with open(REGISTRY_PATH, "w") as f:
        f.write("\n".join(entries) + "\n")


if __name__ == "__main__":
    import argparse
    import signal

    parser = argparse.ArgumentParser(description="Mount a planefs agent as a filesystem.")
    parser.add_argument("mountpoint", help="Directory to mount on")
    parser.add_argument("--name", default="agent", help="Agent name (default: agent)")
    parser.add_argument("--tools", metavar="DIR", help="Directory of .ts tool files")
    parser.add_argument("--memory-dir", metavar="DIR", help="Directory of .md files for persistent memory")
    parser.add_argument("--no-registry", action="store_true", help="Don't write to the shared registry")
    args = parser.parse_args()

    mountpoint = os.path.abspath(args.mountpoint)
    fs = PlaneFS(name=args.name, tools_dir=args.tools, memory_dir=args.memory_dir)

    if not args.no_registry:
        registry_add(args.name, mountpoint, fs.ts_tools)

        def _cleanup(sig, frame):
            registry_remove(mountpoint)
            raise SystemExit(0)

        signal.signal(signal.SIGINT, _cleanup)
        signal.signal(signal.SIGTERM, _cleanup)

    print(f"Mounting planefs agent '{args.name}' at {mountpoint}")
    print(f"Registry: {REGISTRY_PATH}")
    print("Press Ctrl+C to unmount.")

    FUSE(
        fs,
        mountpoint,
        nothreads=False,
        foreground=True,
        allow_other=False,
    )
