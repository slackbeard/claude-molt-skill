---
name: agent-unmolt
description: Restore or merge a Claude Code agent "molt" made by agent-molt. Either install its chat logs and memory so the agent can be resumed here (rewriting paths, e.g. from a Docker container to the host), or merge a visiting agent's HANDOFF.md and memory into this agent's own memory after it returns from another project. Use when the user asks to unmolt, restore, import, resume, or merge an agent or molt, or when an agent comes back from a visit with a molt.
---

# agent-unmolt

The scripts are in this skill's folder, usually `~/.claude/skills/agent-unmolt/scripts/`. Use `python` on Windows if `python3` isn't on PATH. Start by inspecting the molt, which reads it without changing anything:

```
python3 "<skill folder>/scripts/unmolt.py" inspect <molt folder or .zip>
```

This prints the source, the git pin, HANDOFF.md, CODE-REFERENCES.md and the memory notes, and whether the molt's bundled skills differ from the ones installed here. Then choose a mode with the user.

The skill doesn't need to be installed at the destination. Every molt carries copies of both skills in `skills/`, and its `AGENTS.md` lets a fresh Claude Code session started in the molt folder unpack it.

## Code context (both modes)

The agent's decisions refer to its home project's code at the commit `inspect` shows (a visitor's molt carries its home project and commit forward). Without git there's no commit, only the home path.

- **If the repo is reachable** (same remote, or the project is present locally), compare the pinned commit with the current code (`git log <commit>..HEAD -- <file>`) before relying on old decisions. Look at the real code rather than the notes.
- **If it isn't reachable**, use CODE-REFERENCES.md as a description of the code at that commit, and say so when it matters.
- **If neither covers it**, search the molt's `sessions/*.jsonl` for the file name.

Never assume the current code still matches the notes.

## Mode A: resume (the same agent continues here)

Use this to move an agent to another machine or path, out of a Docker container, or to clone it. It needs a **full** molt (`inspect` shows the kind); a knowledge-only molt has no chat log to resume, so use mode B.

```
python3 "<skill folder>/scripts/unmolt.py" install <molt> --project <destination project folder> [--new-id]
```

- It writes to `<config dir>/projects/<slug of destination>/` and rewrites each log line's `cwd` to the destination. Windows and POSIX paths both work, e.g. `/workspace/app/src` becomes `C:\code\app\src`. The conversation text keeps its old paths, which is expected.
- It refuses to overwrite an existing session. `--new-id` installs a separate clone that can sit next to the original, which is useful when the original still exists on this machine. Use `--force` only if the user asks.
- Memory files are added and never overwritten. Each conflict is saved as `<name>.from-molt-<label>.md`. Merge those as in mode B, step 3, then delete them.
- Tell the user to run `claude --resume` from the destination folder, using the printed command. A resume needs the user to be logged in on this machine; credentials are never in a molt.

## Mode B: merge (a visitor reports back)

Use this when the user's home agent (you) sent a copy to work on another project and it has come back with a molt. The goal is knowledge, not the chat log. Don't install its sessions unless the user asks.

1. Read HANDOFF.md and the molt's memory notes from `inspect`.
2. Ask the user anything that's unclear. Don't guess about conflicts between the visitor's notes and yours.
3. Propose a merge before writing anything:
   - **New lasting facts and preferences:** add them as memory notes, following this environment's memory conventions (one fact per file, index in MEMORY.md).
   - **Duplicates:** skip them.
   - **Conflicts:** show both versions and let the user decide.
   - **Project-specific detail from the visited project:** don't copy it into memory. Record one pointer instead (e.g. "AR emulator findings: <path>/FINDINGS.md").
   - **Disproven theories and dead ends:** drop them.
4. After the user agrees, write the notes and summarize what changed.
5. **Bundled skills:** if `inspect` says a bundled skill differs from the installed one, the visitor may have changed the shared tools (or one side is just older). Show the user `diff -ru <installed skill> <molt>/skills/<skill>` with a one-line summary per change, and let them choose. Never overwrite installed skills without asking.

## Caveats

- **Private data:** molts contain private conversations. Don't commit, upload or publish them. Delete temporary copies when done.
- **Format changes:** Claude Code's storage format isn't a documented public format. If a resumed session doesn't appear in `claude --resume`, check that the destination path matches exactly (case and drive letter included). Mode B still works regardless.
