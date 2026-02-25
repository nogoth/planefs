planefs — Mount an LLM agent as a POSIX filesystem

An implementation of Plan 9-style file-based I/O for multi-agent LLM systems. Agents are mounted at mount points and controlled via standard Unix tools: cat, echo, ls.

## Installation

use `uv`. It's a great way to get the freedom from strange venvs or other awesome coding practices that actually aren't.

```bash
uv sync
```

On Linux, you may need libfuse2:

```bash
sudo apt-get install libfuse2  # Debian/Ubuntu
```

## Quick start

Mount an agent and talk to it:

```bash
mkdir -p /tmp/planefs
uv run planefs.py /tmp/planefs

# In another terminal:
echo "what is 2 to the power of 10?" > /tmp/planefs/llm/prompt
cat /tmp/planefs/llm/status      # idle, queued, thinking, or ready
cat /tmp/planefs/llm/response
```

## Command-line options

```bash
uv run planefs.py <mountpoint> [options]

  <mountpoint>         Where to mount the agent filesystem (e.g. /tmp/planefs)
  --name <name>        Agent name, used for registry and identification (default: agent)
  --memory-dir <dir>   Directory of persistent .md files to load as system prompt
  --tools <dir>        Directory of TypeScript tools to load (searched recursively)
  --no-registry        Disable automatic registry at /tmp/agents/registry
```

Example with all options:

```bash
uv run planefs.py /tmp/agents/researcher \
  --name researcher \
  --memory-dir ./memories/researcher \
  --tools ./tools \
  --no-registry
```

## Filesystem layout

When mounted, the agent exposes this structure:

```
/
├── README                 Agent description and quick start
├── name                   Agent's registered name (read-only)
├── memories/              Persistent context files
│   ├── README
│   └── <any>.md          Any .md file injected as system prompt
├── tools/                 Available tools for this agent
│   ├── index             Lists all tools
│   ├── calc/             Built-in calculator tool
│   │   ├── README
│   │   ├── query        (write a math expression)
│   │   └── result       (read the computed answer)
│   └── <name>/           External tools (TypeScript, CLI)
│       ├── README
│       ├── query        (write tool input)
│       ├── result       (read tool output)
│       └── status       (idle | queued | running | ready | error)
└── llm/                   Language model interface
    ├── README
    ├── prompt           (write your message here)
    ├── response         (read the model's reply)
    ├── status           (idle | queued | thinking | ready | error)
    └── memories/        Conversation history (read-only)
        ├── 0001_user.md
        ├── 0001_assistant.md
        ├── 0002_user.md
        └── ...
```

## Core concepts

### Synchronous tools (calc)

Write input and read output immediately with no polling:

```bash
echo "2 ** 10" > /tmp/planefs/tools/calc/query
cat /tmp/planefs/tools/calc/result
# Output: 1024
```

### Asynchronous tools (llm, TypeScript, CLI)

Write input, poll status until "ready", then read output:

```bash
echo "how old is the earth?" > /tmp/planefs/llm/prompt
while [ "$(cat /tmp/planefs/llm/status)" != "ready" ]; do sleep 0.2; done
cat /tmp/planefs/llm/response
```

Status transitions: idle -> queued -> running -> ready (or error)

### Persistent memory

Create .md files in the memories directory to inject context into every LLM call:

```bash
echo "you are a research assistant" > /tmp/planefs/memories/role.md
echo "always provide citations" > /tmp/planefs/memories/style.md
```

The agent sees these automatically as system prompt context. Useful for:
- Agent roles and persona
- Project context and goals
- User preferences
- Long-term facts or shared knowledge

### Multi-turn conversation

Conversation history is preserved automatically:

```bash
echo "what is a merkle tree?" > /tmp/planefs/llm/prompt
while [ "$(cat /tmp/planefs/llm/status)" != "ready" ]; do sleep 0.2; done
cat /tmp/planefs/llm/response

# Second turn remembers the first
echo "how is it used in git?" > /tmp/planefs/llm/prompt
while [ "$(cat /tmp/planefs/llm/status)" != "ready" ]; do sleep 0.2; done
cat /tmp/planefs/llm/response
```

History is stored in `/llm/memories/` as numbered user/assistant pairs.

## Using tools

Discover what tools are available:

```bash
cat /tmp/planefs/tools/index
```

Read a tool's documentation:

```bash
cat /tmp/planefs/tools/myTool/README
```

### Calculator (built-in, synchronous)

```bash
echo "sin(3.14159 / 2)" > /tmp/planefs/tools/calc/query
cat /tmp/planefs/tools/calc/result
# Output: 0.9999996829
```

Any Python expression works (limited builtins for safety):

```bash
echo "[x ** 2 for x in range(5)]" > /tmp/planefs/tools/calc/query
cat /tmp/planefs/tools/calc/result
# Output: [0, 1, 4, 9, 16]
```

### TypeScript tools (asynchronous)

Tools are written in TypeScript and executed with bun:

```bash
# Write input
echo "query-term --limit 10" > /tmp/planefs/tools/search/query

# Poll until ready
while [ "$(cat /tmp/planefs/tools/search/status)" != "ready" ]; do sleep 0.2; done

# Read output
cat /tmp/planefs/tools/search/result
```

## Multi-agent chaining

Run multiple agents in separate terminals, each mounted at its own point:

```bash
# Terminal 1
uv run planefs.py /tmp/agents/researcher --name researcher --memory-dir ./memories/researcher

# Terminal 2
uv run planefs.py /tmp/agents/coder --name coder --memory-dir ./memories/coder
```

Then pipe data between them:

```bash
# Ask researcher
echo "what are recent advances in quantum computing?" > /tmp/agents/researcher/llm/prompt
while [ "$(cat /tmp/agents/researcher/llm/status)" != "ready" ]; do sleep 0.2; done

# Feed answer to coder
cat /tmp/agents/researcher/llm/response > /tmp/agents/coder/llm/prompt
while [ "$(cat /tmp/agents/coder/llm/status)" != "ready" ]; do sleep 0.2; done

# Read coder's response
cat /tmp/agents/coder/llm/response
```

### Iterative refinement

Have agents critique each other's work:

```bash
for i in 1 2 3; do
  # Researcher drafts
  echo "iteration $i: improve the plan" > /tmp/agents/researcher/llm/prompt
  while [ "$(cat /tmp/agents/researcher/llm/status)" != "ready" ]; do sleep 0.2; done

  # Coder critiques
  cat /tmp/agents/researcher/llm/response > /tmp/agents/coder/llm/prompt
  while [ "$(cat /tmp/agents/coder/llm/status)" != "ready" ]; do sleep 0.2; done

  # Save critique for next iteration
  cat /tmp/agents/coder/llm/response > /tmp/agents/researcher/memories/iteration_${i}_feedback.md
done
```

### Sharing context across agents

Write memory to both agents:

```bash
CONTEXT="The system uses PostgreSQL 15 with async replication"

echo "$CONTEXT" | tee \
  /tmp/agents/researcher/memories/db-context.md \
  /tmp/agents/coder/memories/db-context.md
```

## Agent registry

When started, agents register themselves at `/tmp/agents/registry`:

```bash
cat /tmp/agents/registry
```

Output format:

```
# planefs agent registry
# name	mountpoint	tools
researcher	/tmp/agents/researcher	calc, llm, search
coder	/tmp/agents/coder	calc, llm, parse
```

Disable with `--no-registry` flag.

## Unmounting

Linux:

```bash
fusermount -u /tmp/planefs
```

macOS:

```bash
umount /tmp/planefs
```

## Examples

### Example 1: Ask an agent about a project

```bash
# Set up context
echo "You are reviewing a Python project for code quality issues." \
  > /tmp/planefs/memories/role.md

# Ask a question
echo "What are the main issues in this codebase?" > /tmp/planefs/llm/prompt
while [ "$(cat /tmp/planefs/llm/status)" != "ready" ]; do sleep 0.2; done
cat /tmp/planefs/llm/response

# Follow-up (remembers context)
echo "How would you fix the first issue?" > /tmp/planefs/llm/prompt
while [ "$(cat /tmp/planefs/llm/status)" != "ready" ]; do sleep 0.2; done
cat /tmp/planefs/llm/response
```

### Example 2: Use a tool

```bash
# Discover tools
cat /tmp/planefs/tools/index

# Check documentation
cat /tmp/planefs/tools/myTool/README

# Use the tool
echo "input-data --option value" > /tmp/planefs/tools/myTool/query
while [ "$(cat /tmp/planefs/tools/myTool/status)" != "ready" ]; do sleep 0.1; done
cat /tmp/planefs/tools/myTool/result
```

### Example 3: Chain agents with feedback

```bash
# Researcher proposes a solution
echo "propose a solution for reducing database latency" \
  > /tmp/agents/researcher/llm/prompt
while [ "$(cat /tmp/agents/researcher/llm/status)" != "ready" ]; do sleep 0.2; done

# Coder reviews it
PROPOSAL=$(cat /tmp/agents/researcher/llm/response)
echo "Review this proposal and suggest improvements: $PROPOSAL" \
  > /tmp/agents/coder/llm/prompt
while [ "$(cat /tmp/agents/coder/llm/status)" != "ready" ]; do sleep 0.2; done

# Get final verdict
cat /tmp/agents/coder/llm/response
```

### Example 4: Batch processing with tools

```bash
# Process a list of items
for item in "item1" "item2" "item3"; do
  echo "$item" > /tmp/planefs/tools/process/query
  while [ "$(cat /tmp/planefs/tools/process/status)" != "ready" ]; do
    sleep 0.1
  done
  cat /tmp/planefs/tools/process/result >> results.txt
done
```

### Example 5: Multi-agent workflow

```bash
# Researcher gathers information
echo "summarize the latest developments in AI safety" \
  > /tmp/agents/researcher/llm/prompt
while [ "$(cat /tmp/agents/researcher/llm/status)" != "ready" ]; do sleep 0.2; done

# Coder translates to implementation plan
SUMMARY=$(cat /tmp/agents/researcher/llm/response)
echo "Based on this summary, create an implementation roadmap: $SUMMARY" \
  > /tmp/agents/coder/llm/prompt
while [ "$(cat /tmp/agents/coder/llm/status)" != "ready" ]; do sleep 0.2; done

# Save result
cat /tmp/agents/coder/llm/response > implementation_plan.md
```

## Environment variables

Required:

```bash
export ANTHROPIC_API_KEY="sk-..."
```

Without this, the LLM tool returns stub responses.

## Limitations and future work

- Tools currently support TypeScript (executed via bun). CLI tool wrapping is planned.
- Async tools have a 30-second timeout.
- File size limits are not enforced; very large reads/writes may be slow.
