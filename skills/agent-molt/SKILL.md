---
name: agent-molt
description: Pack this Claude Code agent (a distilled HANDOFF.md briefing, notes on the code it worked with, its memory, and optionally its chat logs) into a portable, self-unpacking "molt" folder and zip. Use it to resume the agent on another machine or path, move it out of a Docker container, or send it to visit another project and later report back. Use when the user asks to molt, pack up, export, back up, clone, or move this agent or session. Restore or merge with the agent-unmolt skill.
---

# agent-molt

A molt is the agent's shell, left behind so the agent can move on. There are two kinds:

- **Knowledge** (default): the notes only. Use it to send the agent to another machine, container or developer to work with what it knows about this project, without copying the project, and to bring its findings home. It can be merged but not resumed.
- **Full** (`--full`): adds the raw chat log, so `claude --resume` works at the destination. Use it only to move or back up the agent on the user's own machines: the log holds account IDs, file paths and any images the agent viewed, and it's usually ~99% of the size.

It holds:

| File | Contents |
| --- | --- |
| `HANDOFF.md` | A short, distilled briefing you write. Other agents read this to merge your knowledge. |
| `CODE-REFERENCES.md` | Notes you write on the code behind your decisions, so the molt works without the source tree. The script appends a "Files touched" table: each file you edited, read or searched (the strongest use), from tool calls and shell commands. |
| `manifest.json` | Source path and OS, git pin (commit, branch, remote, uncommitted count), sessions. |
| `memory/` | The project's auto-memory notes. |
| `sessions/` | Full molts only: the raw chat log and its sidecar folder (enough for `claude --resume` elsewhere). |
| `AGENTS.md` | Self-unpacking instructions: starting Claude Code inside the molt folder brings this agent up. `CLAUDE.md` only imports it (`@AGENTS.md`). |
| `skills/` | Copies of agent-molt and agent-unmolt, so the destination doesn't need them installed. |

## Steps

1. **Ask only what you can't infer:**
   - which sessions to include (default: the current/latest; `all` for every session in this project)
   - where to write the molt (default: the current folder; inside Docker, use a mounted volume)

   State the kind you assume: **knowledge** (visit and report back; the default, and the only kind for sending to other people) or **full** (resume this exact session elsewhere on the user's own machines).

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

   Skip trivial files, generated code, and anything secret: `.env` files, keys, credentials, `local.properties` values. Say which git commit the notes describe. Don't copy whole files, and don't write a file list: the script adds the "Files touched" table.

5. **Pack it.** The script is read-only on `~/.claude` and the project:
   ```
   python3 "<this skill's folder>/scripts/molt.py" --project . --out <dir> --handoff <HANDOFF.md> --code-refs <CODE-REFERENCES.md> [--sessions ...] [--full] [--no-zip]
   ```
   It writes the molt folder and a `.zip` of it side by side. The zip is what travels; the folder is there to check. Use `--no-zip` only when the molt stays on this machine.
   It finds the data under `$CLAUDE_CONFIG_DIR` or `~/.claude`. If that fails, pass `--config-dir`. Delete your temp files afterwards.

6. **Tell the user what it carries**, calmly and in a sentence or two: the molted agent knows what this agent knew.
   - **Full molt:** it includes the chat log, so anything shared in the conversation (file contents, paths, images, personal details) goes with it. Share it as you would the conversation itself.
   - **Knowledge molt:** it carries the notes and memory, not the chat log. Whatever made it into those notes goes with it.
   - If the output folder is inside a git repo, make sure it's ignored. Never upload or publish a molt yourself: sending it is the user's call.

7. **Report:** the zip's path and size, the kind, the git pin, and the next step:
   - Docker: `docker cp <container>:<molt>.zip .`
   - At the destination, extract the zip and start Claude Code in the folder (self-unpacking), or point agent-unmolt at the zip directly.

   Molting is your last action in the session: the chat after it isn't in the molt. Put any final remarks in HANDOFF.md, then keep the report short.

## Caveats to tell the user

- **Snapshot:** a full molt of the *running* session misses everything after the pack step, so molt last.
- **Docker:** a container's `~/.claude` disappears with the container unless it's on a volume, so molt before removing the container.
- **Format:** Claude Code's storage format isn't a documented public format, so a future version may change it. The manifest records the source so problems can be diagnosed.
