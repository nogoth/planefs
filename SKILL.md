# planefs skill

planefs mounts an LLM agent as a POSIX filesystem. You interact with it
using standard Unix tools — cat, echo, ls. No special syntax.

## Discovering agents

A shared registry is maintained at `/tmp/agents/registry`.
Always read it first to see what agents are running:

```bash
cat /tmp/agents/registry
```

Output looks like:
```
# planefs agent registry
# name	mountpoint	tools
coder     /tmp/agents/coder       calc, llm, runTests
researcher  /tmp/agents/researcher  calc, llm, webSearch
```

Then read each agent's root README for full details:

```bash
cat /tmp/agents/researcher/README
cat /tmp/agents/researcher/name
```

## Discovering tools

```bash
cat /tmp/planefs/tools/index       # list all tools
cat /tmp/planefs/tools/<n>/README  # learn a specific tool's interface
```

Always read README before using a tool.

## Using a synchronous tool (e.g. calc)

Write input, read result immediately:

```bash
echo "2 ** 10" > /tmp/planefs/tools/calc/query
cat /tmp/planefs/tools/calc/result
```

## Using an asynchronous tool (TypeScript tools, llm)

Write input, poll status, read result:

```bash
echo '{"documentId":"abc"}' > /tmp/planefs/tools/getDocument/query

# poll until ready
while [ "$(cat /tmp/planefs/tools/getDocument/status)" != "ready" ]; do
  sleep 0.2
done

cat /tmp/planefs/tools/getDocument/result
```

Status values: `idle` | `queued` | `running` | `ready` | `error`

## Multi-turn conversation

Write to `/llm/prompt`, poll `/llm/status`, read `/llm/response`.
History is preserved automatically across turns.

```bash
echo "what is a merkle tree?" > /tmp/planefs/llm/prompt
while [ "$(cat /tmp/planefs/llm/status)" != "ready" ]; do sleep 0.2; done
cat /tmp/planefs/llm/response

echo "how is it used in git?" > /tmp/planefs/llm/prompt
while [ "$(cat /tmp/planefs/llm/status)" != "ready" ]; do sleep 0.2; done
cat /tmp/planefs/llm/response   # remembers prior turn
```

## Persistent memory

Write `.md` files to `/memories/` to inject context into every LLM call:

```bash
echo "you are a senior Rust engineer" > /tmp/planefs/memories/role.md
echo "project goal: rewrite planefs in Rust" > /tmp/planefs/memories/goal.md
```

These are included as the system prompt automatically.

## Inspecting conversation history

```bash
ls /tmp/planefs/llm/memories/
cat /tmp/planefs/llm/memories/0001_user.md
cat /tmp/planefs/llm/memories/0001_assistant.md
```

## Chaining agents

If multiple agents are mounted, you can pipe output from one into another.
Each agent is fully independent — no shared state unless you write it explicitly.

### Simple pipe

```bash
# ask researcher, feed answer to coder
cat /tmp/agents/researcher/llm/response \
  | tee /tmp/agents/coder/llm/prompt

while [ "$(cat /tmp/agents/coder/llm/status)" != "ready" ]; do sleep 0.2; done
cat /tmp/agents/coder/llm/response
```

### Structured handoff

Save intermediate results to a file, then feed them forward:

```bash
cat /tmp/agents/researcher/llm/response > /tmp/handoff.md
echo "given this context:" > /tmp/agents/coder/llm/prompt
cat /tmp/handoff.md >> /tmp/agents/coder/llm/prompt
```

### Sharing memory across agents

Write the same memory file to both agents:

```bash
echo "project: rewrite planefs in Rust" \
  | tee /tmp/agents/researcher/memories/project.md \
  | tee /tmp/agents/coder/memories/project.md
```

### Iterative refinement loop

```bash
for i in 1 2 3; do
  # researcher produces a draft
  echo "iteration $i: improve the plan" > /tmp/agents/researcher/llm/prompt
  while [ "$(cat /tmp/agents/researcher/llm/status)" != "ready" ]; do sleep 0.2; done

  # coder critiques it
  cat /tmp/agents/researcher/llm/response > /tmp/agents/coder/llm/prompt
  while [ "$(cat /tmp/agents/coder/llm/status)" != "ready" ]; do sleep 0.2; done

  # save critique as memory for next researcher turn
  cat /tmp/agents/coder/llm/response > /tmp/agents/researcher/memories/critique.md
done
```

## Rules of thumb

- always read README and tools/index before acting
- poll status — never assume an async result is ready
- use /memories/ to give an agent its role and context before first use
- when chaining, be explicit about what you're passing — agents share nothing by default
- inspect /llm/memories/ to debug what the model has seen
