---
name: agent-molt
description: Pack this Claude Code agent (the project's chat logs, memory, a distilled HANDOFF.md briefing, and notes on the code it worked with) into a portable, self-unpacking "molt" folder or zip. Use it to resume the agent on another machine or path, move it out of a Docker container, or send it to visit another project and later report back. Use when the user asks to molt, pack up, export, back up, clone, or move this agent or session. Restore or merge with the agent-unmolt skill.
---

# agent-molt

A molt is the agent's shell, left behind so the agent can move on. It holds:

| File | Contents |
| --- | --- |
| `HANDOFF.md` | A short, distilled briefing you write. Other agents read this to merge your knowledge. |
| `CODE-REFERENCES.md` | Notes you write on the code behind your decisions, so the molt works without the source tree. |
| `code-index.json` | Project files you read, edited or searched, taken from the chat log's tool calls (automatic). |
| `manifest.json` | Source path and OS, git pin (commit, branch, remote, uncommitted count), sessions. |
| `memory/` | The project's auto-memory notes. |
| `sessions/` | The raw chat log and its sidecar folder (enough for `claude --resume` elsewhere). |
| `AGENTS.md` | Self-unpacking instructions: starting Claude Code inside the molt folder brings this agent up. `CLAUDE.md` only imports it (`@AGENTS.md`). |
| `skills/` | Copies of agent-molt and agent-unmolt, so the destination doesn't need them installed. |

## Steps

1. **Ask only what you can't infer:**
   - which sessions to include (default: the current/latest; `all` for every session in this project)
   - where to write the molt (default: the current folder; inside Docker, use a mounted volume)
   - whether to zip it

   State the purpose you assume: a full move (resume elsewhere) or a visit-and-report (HANDOFF.md matters most).

2. **Get the file index:**
   ```
   python3 "<this skill's folder>/scripts/molt.py" --index-only --project . [--sessions ...]
   ```
   On Windows, use `python` if `python3` isn't on PATH. The skill folder is usually `~/.claude/skills/agent-molt`.

3. **Write HANDOFF.md** to a temp file outside the molt. Keep it brief: what definitely worked, what to avoid, and no theories that turned out wrong. Sections:
   - *Who I work for and how*: the owner's preferences and working style
   - *What I know*: key facts, decisions and constraints, each one line
   - *Results*: what worked, what to avoid
   - *Open threads*: unfinished work and pending questions
   - *Where things live*: files, docs and commands that hold the details

4. **Write CODE-REFERENCES.md** to a temp file. Use the index (most-edited files first) and your own knowledge of the code, and keep it to roughly 200 lines or less. For each file that matters:
   - its path (relative to the project) and what it's for, in one line
   - key classes and functions, with signatures, and what they do
   - the decisions and findings tied to it ("hit tests skip feature points without a surface normal because ...")
   - short excerpts only where the exact code matters

   Skip trivial files, generated code, and anything secret: `.env` files, keys, credentials, `local.properties` values. Say which git commit the notes describe. Don't copy whole files.

5. **Pack it.** The script is read-only on `~/.claude` and the project:
   ```
   python3 "<this skill's folder>/scripts/molt.py" --project . --out <dir> --handoff <HANDOFF.md> --code-refs <CODE-REFERENCES.md> [--sessions ...] [--zip]
   ```
   It finds the data under `$CLAUDE_CONFIG_DIR` or `~/.claude`. If that fails, pass `--config-dir`. Delete your temp files afterwards.

6. **Protect it.** The molt contains private conversation data, account IDs, and any images the agent viewed.
   - If the output folder is inside a git repo, make sure it's ignored.
   - Never upload or publish a molt.

7. **Report:** the molt's path and size, its sessions, the git pin, and the next step:
   - Docker: `docker cp <container>:<molt> .`
   - Otherwise, open Claude Code in the molt folder (self-unpacking), or use agent-unmolt at the destination.

## Caveats to tell the user

- **Snapshot:** a molt of the *running* session can miss its last moments. Molting as the final step of a session is best.
- **Docker:** a container's `~/.claude` disappears with the container unless it's on a volume, so molt before removing the container.
- **Format:** Claude Code's storage format isn't a documented public format, so a future version may change it. The manifest records the source so problems can be diagnosed.
