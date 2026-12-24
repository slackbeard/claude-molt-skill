#!/usr/bin/env python3
"""Pack a project's Claude Code agent state (chat logs + memory) into a portable "molt".

Standard library only. Read-only on the source: it never modifies ~/.claude or the project.

    python3 molt.py [--project DIR] [--out DIR] [--sessions all|latest|ID[,ID...]] [--name NAME]
                    [--handoff FILE] [--code-refs FILE] [--full] [--no-zip] [--config-dir DIR]
    python3 molt.py --index-only [--project DIR] [--sessions ...]   # print the referenced-file index

Two kinds of molt:
    knowledge (default)    the notes only: handoff, code references, memory. For sending to other
                           machines, containers or people. No chat log, so it can't be resumed.
    full (--full)          also the raw chat log, so `claude --resume` works at the destination. Keep it
                           on your own machines: the log holds account IDs, paths and viewed images.

By default it writes the folder and a .zip of it next to each other (--no-zip: folder only).

Layout of the molt:
    AGENTS.md              self-unpacking instructions: start Claude Code in this folder
    CLAUDE.md              just `@AGENTS.md`, so Claude Code loads the same instructions
    HANDOFF.md             distilled briefing written by the agent (--handoff)
    CODE-REFERENCES.md     notes on the code the agent worked with (--code-refs), ending with an automatic
                           "Files touched" table built from the chat log's tool calls and shell commands
    manifest.json          format, source path/OS, git pin, sessions
    memory/                the project's memory folder, if any
    sessions/<id>.jsonl    chat log; sessions/<id>/ sidecar (subagents, tool results, title); --full only
    skills/                copies of agent-molt and agent-unmolt, so the molt carries its own unpacker
"""
import argparse
import collections
import datetime as dt
import json
import ntpath
import os
import platform
import posixpath
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

FORMAT = "agent-molt/1"
PATH_KEYS = ("file_path", "absolutePath", "path", "notebook_path", "filePath")


def config_dir(arg):
    if arg:
        return Path(arg).expanduser()
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(env).expanduser() if env else Path.home() / ".claude"


def slugify(path):
    # Claude Code names a project's folder after its absolute path, with every
    # non-alphanumeric character replaced by "-" (C:\Users\me\proj -> C--Users-me-proj).
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def path_style(p):
    return "windows" if re.match(r"^[A-Za-z]:[\\/]", p) else "posix"


def first_cwd(jsonl):
    try:
        with open(jsonl, encoding="utf-8") as f:
            for i, line in enumerate(f):
                if i > 400:
                    break
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("cwd"):
                    return d["cwd"]
    except OSError:
        pass
    return None


def find_project_dir(projects, project_path):
    """The computed slug usually matches; otherwise look for logs whose cwd is the project."""
    guess = projects / slugify(project_path)
    if guess.is_dir():
        return guess
    norm = os.path.normcase(os.path.normpath(project_path))
    for d in projects.iterdir() if projects.is_dir() else []:
        for j in d.glob("*.jsonl"):
            cwd = first_cwd(j)
            if cwd and os.path.normcase(os.path.normpath(cwd)) == norm:
                return d
    return None


def session_info(jsonl):
    custom = ai = last_ts = None
    lines = 0
    with open(jsonl, encoding="utf-8") as f:
        for line in f:
            lines += 1
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            custom = d.get("customTitle") or custom
            ai = d.get("aiTitle") or ai
            last_ts = d.get("timestamp") or last_ts
    return {"id": jsonl.stem, "title": custom or ai, "lines": lines, "last_timestamp": last_ts,
            "bytes": jsonl.stat().st_size}


# ---------- code context ----------

def git(project, *args):
    try:
        r = subprocess.run(["git", "-C", project, *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def git_pin(project):
    commit = git(project, "rev-parse", "HEAD")
    if not commit:
        return None
    remote = git(project, "remote", "get-url", "origin")
    if remote:
        remote = re.sub(r"//[^/@]+@", "//", remote)  # drop any embedded credentials
    status = git(project, "status", "--porcelain") or ""
    return {
        "commit": commit,
        "branch": git(project, "rev-parse", "--abbrev-ref", "HEAD"),
        "remote": remote,
        "uncommitted_changes": len([l for l in status.splitlines() if l.strip()]),
        "commit_date": git(project, "show", "-s", "--format=%cI", "HEAD"),
    }


def tool_kind(name):
    n = name.lower()
    if any(k in n for k in ("edit", "write", "replace", "create_file", "delete")):
        return "edits"
    if any(k in n for k in ("grep", "glob", "search", "find")):
        return "searches"
    if any(k in n for k in ("read", "view", "outline", "open", "cat")):
        return "reads"
    return None


def is_shell(name):
    n = name.lower()
    return any(k in n for k in ("bash", "shell", "powershell", "run_command", "terminal"))


# Shell commands are parsed loosely: path-like tokens are resolved against the working folder and
# kept only if they name a file inside the project. Each one counts as an edit, search or read
# depending on the command around it. Works for bash and PowerShell alike; it's approximate.
TOKEN = re.compile(r"[A-Za-z0-9_.~\-/\\:$%*?{}<>]+")
WRITE = re.compile(r"\bsed\s+(?:-\w+\s+)*-i|\btee\b|\b(?:mv|cp|rm|touch|patch|truncate)\s|Set-Content|Out-File|"
                   r"Add-Content|Move-Item|Copy-Item|Remove-Item|Rename-Item|New-Item|write_text|write_bytes|"
                   r"\.write\(|open\([^)\n]*['\"][wax]b?\+?['\"]", re.I)
SEARCH = re.compile(r"\b(?:grep|rg|ag|find|fd|ls|dir|tree|Select-String|Get-ChildItem)\b", re.I)
REDIR = re.compile(r"(?<![0-9&<>=-])>{1,2}\s*['\"]?([^\s'\";|&()]+)")
CODE_EXT = re.compile(r"\.(py|js|ts|tsx|jsx|kt|kts|java|go|rs|rb|c|h|cc|cpp|hpp|cs|swift|m|sh|ps1|bat|md|txt|json|"
                      r"ya?ml|toml|ini|cfg|xml|html|css|scss|sql|gradle|properties|lock)$", re.I)
HEREDOC = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?")
SYSTEM = re.compile(r"^(/(usr|etc|proc|sys|dev|bin|sbin|lib|lib64|var|boot|run)(/|$)|[A-Za-z]:[\\/](Windows|Program Files))"
                    r"|[\\/]\.claude[\\/]", re.I)
TEMP = re.compile(r"(^|[\\/])(tmp|temp|scratchpad)([\\/]|$)|[\\/]var[\\/]folders[\\/]", re.I)


def shell_segments(cmd):
    """(text, kind) pieces of a command; a heredoc stays with the line that opens it."""
    lines, i = cmd.splitlines(), 0
    while i < len(lines):
        line, i = lines[i], i + 1
        h = HEREDOC.search(line)
        if h:
            body = []
            while i < len(lines) and lines[i].strip() != h.group(1):
                body.append(lines[i])
                i += 1
            i += 1
            pieces = [line + "\n" + "\n".join(body)]
        else:
            pieces = re.split(r";|&&|\|\||\|", line)
        for t in pieces:
            yield t, "edits" if WRITE.search(t) else "searches" if SEARCH.search(t) else "reads"


def is_native(mod):
    return (os.name == "nt") == (mod is ntpath)


def isfile(p):
    return os.path.isfile(p)


def shell_paths(cmd, cwd, project, outside=False):
    mod = ntpath if path_style(project) == "windows" else posixpath
    native = is_native(mod)
    root = mod.normpath(project)
    key = (lambda x: x.lower()) if mod is ntpath else (lambda x: x)
    base = cwd or project

    def resolve(tok):
        tok = tok.strip("'\"`").rstrip(".,:;)")
        if not tok or "://" in tok or tok.startswith("-") or re.search(r"[$%*?{}<>]", tok):
            return None  # flags, variables, globs, URLs
        if native and re.match(r"^~[\\/]", tok):
            tok = os.path.expanduser(tok)
        if mod is ntpath:
            m = re.match(r"^/mnt/([A-Za-z])(/.*)?$", tok)  # a WSL path into a Windows project
            if m:
                tok = m.group(1).upper() + ":" + (m.group(2) or "/")
        p = mod.normpath(tok if mod.isabs(tok) else mod.join(base, tok))
        if not key(p).startswith(key(root.rstrip(mod.sep) + mod.sep)):
            # Outside files count only on a visit (the work happens outside the molt folder).
            if not outside or not mod.isabs(tok) or TEMP.search(p) or SYSTEM.search(p):
                return None
        # Off this OS the file can't be checked, so ask for a path with a folder and a known extension.
        ok = isfile(p) if native else (re.search(r"[\\/]", tok) and CODE_EXT.search(p))
        return p if ok else None

    seen = set()
    for text, kind in shell_segments(cmd):
        for r in REDIR.finditer(text):
            p = resolve(r.group(1))
            if p and (p, "edits") not in seen:
                seen.add((p, "edits"))
                yield "edits", p
        for t in TOKEN.findall(text):
            p = resolve(t)
            if p and not any(q == p for q, _ in seen):
                seen.add((p, kind))
                yield kind, p


def iter_tool_paths(jsonl, project, outside=False):
    with open(jsonl, encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            m = d.get("message") if isinstance(d, dict) else None
            if not isinstance(m, dict) or not isinstance(m.get("content"), list):
                continue
            for c in m["content"]:
                if not (isinstance(c, dict) and c.get("type") == "tool_use"):
                    continue
                name = str(c.get("name", ""))
                inp = c.get("input") if isinstance(c.get("input"), dict) else {}
                if is_shell(name) and isinstance(inp.get("command"), str):
                    for kind, p in shell_paths(inp["command"], d.get("cwd"), project, outside):
                        yield kind, p, d.get("timestamp")
                    continue
                kind = tool_kind(name)
                if not kind:
                    continue
                for k in PATH_KEYS:
                    v = inp.get(k)
                    if isinstance(v, str) and v.strip():
                        yield kind, v, d.get("timestamp")


def code_index(logs, project, outside=False):
    mod = ntpath if path_style(project) == "windows" else posixpath
    root = mod.normpath(project)
    key = (lambda s: s.lower()) if mod is ntpath else (lambda s: s)
    stats = collections.OrderedDict()
    for log in logs:
        files = [log] + sorted(log.with_suffix("").rglob("*.jsonl")) if log.with_suffix("").is_dir() else [log]
        for f in files:
            for kind, p, ts in iter_tool_paths(f, project, outside):
                norm = mod.normpath(p)
                if key(norm) == key(root):
                    rel, inside = ".", True
                elif key(norm).startswith(key(root.rstrip(mod.sep) + mod.sep)):
                    rel, inside = norm[len(root.rstrip(mod.sep)) + 1:].replace("\\", "/"), True
                elif TEMP.search(norm):
                    continue  # scratch files: noise, and their paths can be private
                else:
                    rel, inside = norm, False
                e = stats.setdefault(rel, {"path": rel, "in_project": inside, "reads": 0, "edits": 0,
                                           "searches": 0, "last_used": None})
                e[kind] += 1
                e["last_used"] = ts or e["last_used"]
    items = list(stats.values())
    items.sort(key=lambda e: (not e["in_project"], -e["edits"], -(e["reads"] + e["searches"]), e["path"]))
    return items


def files_table(index, limit=60, outside_limit=15, outside_label="Outside the project:"):
    def use(e):
        return "edited" if e["edits"] else "read" if e["reads"] else "searched"

    def ranked(es):  # strongest use first (edited > read > searched), then most recently used
        es = sorted(es, key=lambda e: e["last_used"] or "", reverse=True)
        return sorted(es, key=lambda e: ("edited", "read", "searched").index(use(e)))

    def rows(es):
        return [f"| `{e['path']}` | {use(e)} | {(e['last_used'] or '')[:10]} |" for e in es]
    head = ["| File | Use | Last used |", "| --- | --- | --- |"]
    inside = ranked(e for e in index if e["in_project"])
    outside = ranked(e for e in index if not e["in_project"])
    out = ["## Files touched", "",
           "Built automatically from the chat log: tool calls, plus files named in shell commands (so the use is "
           "approximate). Use is the strongest action on the file; edited first, then by last use.", ""]
    if inside:
        out += head + rows(inside[:limit])
        if len(inside) > limit:
            out += ["", f"...and {len(inside) - limit} more project files."]
    else:
        out.append("No project files found in the chat log.")
    if outside:
        out += ["", outside_label, ""] + head + rows(outside[:outside_limit])
        if len(outside) > outside_limit:
            out += ["", f"...and {len(outside) - outside_limit} more."]
    return "\n".join(out) + "\n"


# ---------- self-unpacking ----------

def home_of(m):
    """The project the agent's knowledge is about. A visitor's molt carries its home forward."""
    return m.get("home") or {"project_path": m["source"]["project_path"], "os": m["source"].get("os"),
                             "path_style": m["source"].get("path_style"), "git": m.get("git")}


def repo_at(pin, path):
    """'commit X (branch) of repo Y, plus N uncommitted change(s)'."""
    repo = f"`{pin['remote']}`" if pin.get("remote") else f"the local repo at `{path}`"
    dirty = f", plus {pin['uncommitted_changes']} uncommitted change(s)" if pin.get("uncommitted_changes") else ""
    return f"commit `{pin['commit'][:12]}` ({pin.get('branch')}) of {repo}{dirty}"


def agents_md(m):
    home = home_of(m)
    own = m.get("git") if m.get("visit_of") else None  # a visitor folder with its own repo: the notes are about it
    pin, path = (own, m["source"]["project_path"]) if own else (home.get("git"), home["project_path"])
    if pin:
        code_line = (f"They describe the code at {repo_at(pin, path)}. "
                     "If you can reach that repo, check out the commit to see the real code; otherwise trust the notes "
                     "as a description of that version, not of the current code.")
    else:
        code_line = (f"They describe the code of `{path}` at molt time (it had no git commit to pin).")
    if own:
        hp = home.get("git")
        code_line += (f" The agent's home project is `{home['project_path']}`"
                      + (f", at commit `{hp['commit'][:12]}` ({hp.get('branch')})" if hp else "") + ".")
    full = m.get("kind", "full") == "full"
    holds = "its distilled knowledge, memory and chat log" if full else "its distilled knowledge and memory (no chat log)"
    log_step = ("2. Don't read `sessions/*.jsonl` whole (it's large). Search it for specifics when the notes aren't enough.\n"
                if full else "")
    n = 3 if full else 2
    resume = ("   2. **Resume the original session** in a project folder (full conversation, `claude --resume`). Ask for the\n"
              "      folder, then run `python3 skills/agent-unmolt/scripts/unmolt.py install . --project <folder> [--new-id]`\n"
              if full else "")
    privacy = ("This folder contains private conversation data. Don't commit, upload or publish it." if full else
               "This folder holds the agent's private notes. Don't commit or publish it unless the user says so.")
    return f"""# This folder is a Claude Code agent molt

The agent **{m['name']}**, packed {m['created']} from `{m['source']['project_path']}` ({m['source']['os']}):
{holds}. Don't modify the files here.

## When you start in this folder

1. Read `HANDOFF.md`, then `memory/` (start at `memory/MEMORY.md` if present), then
   `CODE-REFERENCES.md`. {code_line}
{log_step}{n}. Introduce yourself in one sentence, as this agent (from the handoff). Then let the user pick one option.
   If you have a multiple-choice question tool (`AskUserQuestion` in Claude Code), use it. Otherwise list the
   options numbered, so the user can reply with a number:
   1. **Continue here** as this agent, working from the handoff and memory. Nothing to install.
{resume}   {n}. **Merge into another agent**: the user opens Claude Code in that agent's project and has it follow
      `skills/agent-unmolt/SKILL.md`, mode B, pointing at this folder.

## Rules

- {privacy}
- When you finish work here and the user wants your findings back, molt again (agent-molt in `skills/`).
- On Windows, use `python` if `python3` isn't on PATH.
- `skills/` holds copies of agent-molt and agent-unmolt. Install them only if the user asks: copy both into
  `~/.claude/skills/` (or `$CLAUDE_CONFIG_DIR/skills/`).
"""


def molt_origin(project):
    """The manifest of the molt this project folder is, if the agent is a visitor molting again."""
    try:
        m = json.loads((Path(project) / "manifest.json").read_text(encoding="utf-8"))
        return m if str(m.get("format", "")).startswith("agent-molt/") else None
    except (OSError, ValueError, KeyError):
        return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", default=os.getcwd(), help="project folder (default: current dir)")
    ap.add_argument("--out", default=None, help="where to create the molt (default: current dir)")
    ap.add_argument("--sessions", default="latest", help="all | latest (default) | comma-separated session ids")
    ap.add_argument("--name", default=None, help="short label for the molt (default: project folder name)")
    ap.add_argument("--handoff", default=None, help="markdown file to include as HANDOFF.md")
    ap.add_argument("--code-refs", default=None, help="markdown file to include as CODE-REFERENCES.md")
    ap.add_argument("--index-only", action="store_true", help="print the referenced-file index and git pin, write nothing")
    ap.add_argument("--full", action="store_true",
                    help="include the raw chat log so the session can be resumed (keep on your own machines)")
    ap.add_argument("--no-zip", action="store_true", help="write the folder only, no .zip next to it")
    ap.add_argument("--config-dir", default=None, help="Claude config dir (default: $CLAUDE_CONFIG_DIR or ~/.claude)")
    a = ap.parse_args()

    project = str(Path(a.project).resolve())
    cfg = config_dir(a.config_dir)
    projects = cfg / "projects"
    pdir = find_project_dir(projects, project)
    if not pdir:
        sys.exit(f"No Claude Code data found for {project} under {projects}")

    logs = sorted(pdir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
    if not logs:
        sys.exit(f"No chat logs in {pdir}")
    if a.sessions == "all":
        chosen = logs
    elif a.sessions == "latest":
        chosen = logs[-1:]
    else:
        ids = [s.strip() for s in a.sessions.split(",") if s.strip()]
        chosen = [p for p in logs if p.stem in ids]
        missing = set(ids) - {p.stem for p in chosen}
        if missing:
            sys.exit(f"Unknown session id(s): {', '.join(sorted(missing))}. Available: "
                     + ", ".join(p.stem for p in logs))

    origin = molt_origin(project)
    index = code_index(chosen, project, outside=bool(origin))
    pin = git_pin(project)
    if origin and pin and Path(git(project, "rev-parse", "--show-toplevel") or "").resolve() != Path(project):
        pin = None  # a visitor folder inside some other repo: that repo isn't what the notes describe
    if a.index_only:
        print(json.dumps({"git": pin, "files": index}, indent=2))
        return

    name = a.name or (origin or {}).get("name") or Path(project).name
    name = re.sub(r"[^A-Za-z0-9_.-]", "-", name)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    out_root = Path(a.out).resolve() if a.out else Path.cwd()
    molt = out_root / f"molt-{name}-{stamp}"
    if molt.exists():
        sys.exit(f"{molt} already exists")
    molt.mkdir(parents=True)
    zpath = molt.with_suffix(".zip")
    if not a.no_zip and zpath.exists():
        sys.exit(f"{zpath} already exists")

    sessions = []
    for log in chosen:
        if a.full:
            (molt / "sessions").mkdir(exist_ok=True)
            shutil.copy2(log, molt / "sessions" / log.name)
            side = log.with_suffix("")
            if side.is_dir():
                shutil.copytree(side, molt / "sessions" / side.name)
        sessions.append(session_info(log))

    mem = pdir / "memory"
    has_memory = mem.is_dir() and any(mem.iterdir())
    if has_memory:
        shutil.copytree(mem, molt / "memory")
    if a.handoff:
        shutil.copy2(a.handoff, molt / "HANDOFF.md")
    notes = Path(a.code_refs).read_text(encoding="utf-8").rstrip() + "\n\n" if a.code_refs else \
        "# Code references\n\nNo notes were written for this molt.\n\n"
    with open(molt / "CODE-REFERENCES.md", "w", encoding="utf-8", newline="\n") as f:
        f.write(notes + (files_table(index, outside_limit=40, outside_label="Outside the molt folder (the visit's work):")
                         if origin else files_table(index)))

    # Carry the unpacker: copies of both skills (they're siblings of this skill's folder).
    skills_root = Path(__file__).resolve().parents[2]
    bundled = []
    for s in ("agent-molt", "agent-unmolt"):
        src = skills_root / s
        if src.is_dir():
            shutil.copytree(src, molt / "skills" / s, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            bundled.append(s)

    manifest = {
        "format": FORMAT,
        "created": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "name": name,
        "source": {"project_path": project, "path_style": path_style(project), "os": platform.system(),
                   "project_dir_name": pdir.name},
        "git": pin,
        "home": home_of(origin) if origin else {"project_path": project, "os": platform.system(),
                                                 "path_style": path_style(project), "git": pin},
        "visit_of": {"name": origin.get("name"), "created": origin.get("created")} if origin else None,
        "kind": "full" if a.full else "knowledge",
        "sessions": sessions,
        "memory": has_memory,
        "handoff": bool(a.handoff),
        "code_references": bool(a.code_refs),
        "code_index_files": len(index),
        "bundled_skills": bundled,
    }
    (molt / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    text = agents_md(manifest)
    (molt / "AGENTS.md").write_text(text, encoding="utf-8")
    (molt / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")  # Claude Code import; one source of truth

    if not a.no_zip:
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(molt.rglob("*")):
                z.write(p, p.relative_to(molt.parent))

    total = sum(s["bytes"] for s in sessions)
    inside = sum(1 for e in index if e["in_project"])
    kind = "full, with chat log" if a.full else "knowledge only, no chat log"
    print(f"Molt written ({kind}): {molt}")
    if not a.no_zip:
        print(f"  zip: {zpath}  ({zpath.stat().st_size / 1e6:.1f} MB). Send this. To self-unpack, extract it and")
        print("       start Claude Code in the folder; agent-unmolt can read the zip directly.")
    print(f"  source: {project}  ({pdir.name})")
    hp = (pin if origin else None) or manifest["home"]["git"]
    if origin:
        print(f"  visit from: {manifest['home']['project_path']}")
    print("  git: " + (f"{hp['commit'][:12]} on {hp.get('branch')}, {hp['uncommitted_changes']} uncommitted"
                       if hp else "none (the notes describe the code at molt time)"))
    for s in sessions:
        print(f"  session {s['id']}  {s['title'] or '(untitled)'}  {s['lines']} lines")
    print(f"  memory: {'yes' if has_memory else 'none'}; chat logs "
          + (f"{total / 1e6:.1f} MB" if a.full else "not included (use --full to include them)"))
    print(f"  code index: {inside} project files, {len(index) - inside} outside")
    print(f"  handoff: {'yes' if a.handoff else 'MISSING'}; code references: {'yes' if a.code_refs else 'MISSING'}")
    print(f"  bundled skills: {', '.join(bundled) or 'none'}")
    print()
    if a.full:
        print("Note: this molt includes the full chat log. Whatever you shared with this agent, the molted agent knows")
        print("too, so share the molt as you would share the conversation itself.")
    else:
        print("Note: this molt carries what the agent knows: its notes and memory, not the chat log. Anything you told")
        print("this agent that made it into those notes travels with it, so share the molt as you would its notes.")


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")  # Windows pipes default to cp1252
    main()
