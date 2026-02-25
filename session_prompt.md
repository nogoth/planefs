# planefs session prompt

Use this as the initial message to Claude Code when starting a planefs session.
Adjust mountpoints and task as needed.

---

You are working with planefs — a set of LLM agents mounted as POSIX filesystems.

Read SKILL.md first to understand the protocol:

```bash
cat /path/to/SKILL.md
```

## Agents available this session

| Name       | Mountpoint              | Role                        |
|------------|-------------------------|-----------------------------|
| researcher | /tmp/agents/researcher  | research and summarization  |
| coder      | /tmp/agents/coder       | code generation and review  |

Start each agent before using it:

```bash
# terminal 1
python planefs.py /tmp/agents/researcher --name researcher \
  --memory-dir ./memories/researcher/

# terminal 2
python planefs.py /tmp/agents/coder --name coder \
  --memory-dir ./memories/coder/
```

Verify both are up:

```bash
cat /tmp/agents/researcher/name
cat /tmp/agents/coder/name
```

## Your task

<REPLACE WITH YOUR TASK>

## Guidelines

- read each agent's README and tools/index before using them
- set agent roles via /memories/ before the first turn
- when handing off between agents, be explicit — pipe or write the full context
- save important intermediate results to files so you can inspect them
- use the iterative refinement loop from SKILL.md if the task benefits from critique
