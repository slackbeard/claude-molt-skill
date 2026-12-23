# agent-molt

Send a Claude Code agent somewhere else to work: another machine, a Docker container, another developer.
It takes everything it knows about your project, but not the project itself. When it's done, it comes back,
and your agent at home merges what it learned.

> **Made with Claude Code.** This project was written by Claude, Anthropic's AI, working as Claude Code
> agents: the scripts, the skills, this README and the animation. A human, [slackbeard](https://github.com/slackbeard),
> set the direction, made the design decisions and tested it. Fittingly, the work was passed between agents
> using these molt skills.

<p align="center"><img src="assets/molt-journey.svg" alt="The home agent molts, wakes up in a container without the project, does the research, and molts again; the home agent merges the findings" width="800"></p>

A *molt* is the agent's shell, left behind so the agent can move on. It's a small folder (and a zip of it) holding:

- **HANDOFF.md**, a short briefing the agent writes: who it works for and how, what it knows, what worked, what's open.
- **CODE-REFERENCES.md**, its notes on the code behind its decisions, pinned to a git commit, plus an automatic table of the files it touched.
- Its **memory** notes.
- Copies of the two skills, so the destination needs nothing installed.

Start Claude Code inside the molt folder and the agent wakes up.

## Example: research in a clean container

Your agent has spent a week on your Android app. You want it to try a new SDK version in a throwaway
container, without copying your source code there.

**1. Molt at home.** In your project, ask:

> Molt yourself so you can research the SDK upgrade in a container.

The agent writes its handoff and code notes and packs them into `molt-myapp-20261223-1400.zip`.

**2. Wake it up in the container.**

```
docker cp molt-myapp-20261223-1400.zip box:/work/
docker exec -it box bash
cd /work && unzip molt-myapp-20261223-1400.zip && cd molt-myapp-20261223-1400 && claude
```

The agent introduces itself and asks what to do. Pick **Continue here**. It knows your app's design, its
decisions and its pitfalls, and it can try the SDK in a scratch project.

**3. Molt again when it's done.** Ask it to molt to report back. Its findings go into a new HANDOFF.md.

**4. Merge at home.**

```
docker cp box:/work/molt-myapp-20261223-1400/molt-myapp-20261223-1630.zip .
```

In your project, ask: *Merge this molt: molt-myapp-20261223-1630.zip.* Your agent reads the visitor's handoff and memory,
proposes what to add to its own memory, and waits for your OK. Dead ends stay out.

The same works with another developer: send them the zip, and send theirs back.

## Install

The skills are plain folders. Copy both into your Claude Code skills folder:

```
git clone https://github.com/slackbeard/claude-molt-skill.git
cp -r claude-molt-skill/skills/agent-molt claude-molt-skill/skills/agent-unmolt ~/.claude/skills/
```

On Windows, the folder is `%USERPROFILE%\.claude\skills\`. If you set `CLAUDE_CONFIG_DIR`, use its `skills/`
folder. The scripts need only Python 3 (standard library).

## Two kinds of molt

| | Knowledge (default) | Full (`--full`) |
| --- | --- | --- |
| Holds | Handoff, code notes, memory, skills | All that, plus the raw chat log |
| Size | Kilobytes | Megabytes |
| Can be | Continued from its notes, or merged | Resumed with `claude --resume`, continued, or merged |
| Use it to | Send the agent to other machines and people | Move or back up the agent on your own machines |

To resume a full molt elsewhere, use agent-unmolt's `install`. It rewrites paths between Windows, Linux and
containers, and `--new-id` makes a clone that can live next to the original.

## Privacy

A molt knows what your agent knows. A knowledge molt carries the agent's notes and memory, so whatever made
it into those travels with it. A full molt also carries the conversation itself. Share a molt the way you'd
share those notes or that conversation. Credentials are never included: resuming needs you to log in at the
destination.

## Limits

- **Molt last.** A molt is a snapshot, so the agent's words after it aren't in it.
- **Storage format.** Claude Code's chat log format isn't a documented public format, so a future version may
  change it. Knowledge molts and merges don't depend on it.
- **Approximate file counts.** The "Files touched" table reads files out of shell commands, so its counts are
  close, not exact.

## License

MIT. See [LICENSE](LICENSE).
