#!/usr/bin/env python3
"""Restore or inspect a Claude Code agent "molt" made by agent-molt.

Standard library only.

    python3 unmolt.py inspect MOLT [--config-dir DIR]
    python3 unmolt.py install MOLT [--project DIR] [--config-dir DIR] [--new-id] [--force] [--no-memory]

MOLT is a molt folder or .zip. `install` puts the chat logs where `claude --resume` finds
them for the destination project, rewriting each log line's "cwd" from the source path
(Windows or POSIX, e.g. a Docker container's /workspace/app) to the destination path. Other
content is left as it was. Memory files are copied, but never overwritten. Conflicting files are
saved as <name>.from-molt-<label>.md for the agent to merge.
"""
import argparse
import filecmp
import json
import ntpath
import os
import posixpath
import re
import shutil
import sys
import tempfile
import uuid
import zipfile
from pathlib import Path

FORMAT_PREFIX = "agent-molt/"


def config_dir(arg):
    if arg:
        return Path(arg).expanduser()
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(env).expanduser() if env else Path.home() / ".claude"


def slugify(path):
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def open_molt(path, tmp):
    p = Path(path).resolve()
    if p.is_file() and p.suffix == ".zip":
        with zipfile.ZipFile(p) as z:
            for n in z.namelist():  # refuse path traversal
                if n.startswith(("/", "\\")) or ".." in Path(n).parts or ":" in n:
                    sys.exit(f"Unsafe path in zip: {n}")
            z.extractall(tmp)
        found = [m.parent for m in Path(tmp).rglob("manifest.json")]
        if len(found) != 1:
            sys.exit("Zip doesn't contain exactly one molt")
        p = found[0]
    man = p / "manifest.json"
    if not man.is_file():
        sys.exit(f"Not a molt (no manifest.json): {p}")
    m = json.loads(man.read_text(encoding="utf-8"))
    if not str(m.get("format", "")).startswith(FORMAT_PREFIX):
        sys.exit(f"Unknown molt format: {m.get('format')}")
    return p, m


class PathMapper:
    def __init__(self, src, src_style, dest):
        self.src_mod = ntpath if src_style == "windows" else posixpath
        self.src = self.src_mod.normpath(src)
        self.dest = os.path.normpath(dest)
        self.mapped = 0
        self.unmapped = set()

    def __call__(self, p):
        m = self.src_mod
        norm = m.normpath(p)
        a, b = (norm.lower(), self.src.lower()) if m is ntpath else (norm, self.src)
        if a == b:
            self.mapped += 1
            return self.dest
        if a.startswith(b.rstrip(m.sep) + m.sep):
            tail = norm[len(self.src.rstrip(m.sep)) + 1:]
            self.mapped += 1
            return os.path.join(self.dest, *tail.split(m.sep))
        self.unmapped.add(p)
        return p


def rewrite_jsonl(src, dst, mapper, id_map):
    with open(src, encoding="utf-8") as fin, open(dst, "w", encoding="utf-8", newline="") as fout:
        for line in fin:
            body = line.rstrip("\r\n")
            ending = line[len(body):]
            try:
                d = json.loads(body)
            except ValueError:
                fout.write(line)
                continue
            if not isinstance(d, dict):
                fout.write(line)
                continue
            changed = False
            if isinstance(d.get("cwd"), str):
                new = mapper(d["cwd"])
                if new != d["cwd"]:
                    d["cwd"] = new
                    changed = True
            if id_map and d.get("sessionId") in id_map:
                d["sessionId"] = id_map[d["sessionId"]]
                changed = True
            fout.write(json.dumps(d, ensure_ascii=False, separators=(",", ":")) + ending if changed else line)


def copy_sidecar(src_dir, dst_dir, mapper, id_map):
    for p in src_dir.rglob("*"):
        rel = p.relative_to(src_dir)
        out = dst_dir / rel
        if p.is_dir():
            out.mkdir(parents=True, exist_ok=True)
        elif p.suffix == ".jsonl":
            out.parent.mkdir(parents=True, exist_ok=True)
            rewrite_jsonl(p, out, mapper, id_map)
        else:
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, out)


def skill_files(d):
    return {str(p.relative_to(d)).replace("\\", "/") for p in d.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"}


def compare_skills(molt, cfg):
    """How the molt's bundled skills differ from the ones installed here (a visitor may have changed them)."""
    out = []
    for b in sorted((molt / "skills").glob("*/")):
        inst = cfg / "skills" / b.name
        if not inst.is_dir():
            out.append(f"{b.name}: not installed here")
            continue
        mine, theirs = skill_files(inst), skill_files(b)
        changed = sorted(f for f in mine & theirs if not filecmp.cmp(inst / f, b / f, shallow=False))
        diffs = [f"changed {f}" for f in changed] + [f"only in molt {f}" for f in sorted(theirs - mine)] \
            + [f"only installed {f}" for f in sorted(mine - theirs)]
        out.append(f"{b.name}: " + ("same as installed" if not diffs else
                                    "DIFFERS from installed (" + "; ".join(diffs) + f")  [installed: {inst}]"))
    return out


def cmd_inspect(a):
    with tempfile.TemporaryDirectory() as tmp:
        molt, m = open_molt(a.molt, tmp)
        src = m["source"]
        print(f"Molt '{m.get('name')}' ({m['format']}), created {m.get('created')}")
        print(f"  source: {src['project_path']}  [{src.get('path_style')}, {src.get('os')}]")
        home = m.get("home")
        if home and home.get("project_path") != src["project_path"]:
            print(f"  home project: {home['project_path']}  [{home.get('os')}]  (this agent was visiting from there)")
        own = m.get("git") if m.get("visit_of") else None  # the visited folder's own repo: what the notes describe
        home_pin = (home or {}).get("git")
        pins = [("git", own or home_pin or m.get("git"))]
        if own and home_pin and home_pin.get("commit") != own.get("commit"):
            pins.append(("home git", home_pin))
        for label, pin in pins:
            if pin:
                print(f"  {label}: {pin['commit']} on {pin.get('branch')} ({pin.get('remote') or 'no remote'}), "
                      f"{pin.get('uncommitted_changes', 0)} uncommitted change(s), committed {pin.get('commit_date')}")
            else:
                print(f"  {label}: none")
        kind = m.get("kind", "full")
        print(f"  kind: {kind}" + ("" if kind == "full" else " (no chat log; can be merged, not resumed)"))
        for s in m.get("sessions", []):
            print(f"  session {s['id']}  {s.get('title') or '(untitled)'}  {s.get('lines')} lines, last {s.get('last_timestamp')}")
        idx = molt / "code-index.json"  # older molts; newer ones keep the table in CODE-REFERENCES.md
        if idx.is_file():
            files = [e for e in json.loads(idx.read_text(encoding="utf-8")) if e.get("in_project")]
            print(f"  code index: {len(files)} project files; most edited:")
            for e in files[:12]:
                print(f"    {e['path']}  (edits {e['edits']}, reads {e['reads']}, searches {e['searches']})")
        mem = molt / "memory"
        if mem.is_dir():
            print("  memory: " + ", ".join(sorted(str(p.relative_to(mem)) for p in mem.rglob("*") if p.is_file())))
        else:
            print("  memory: none")
        for line in compare_skills(molt, config_dir(a.config_dir)):
            print(f"  bundled skill {line}")
        h = molt / "HANDOFF.md"
        if h.is_file():
            print("\n----- HANDOFF.md -----")
            print(h.read_text(encoding="utf-8"))
        else:
            print("  handoff: none")
        c = molt / "CODE-REFERENCES.md"
        if c.is_file():
            print("\n----- CODE-REFERENCES.md -----")
            print(c.read_text(encoding="utf-8"))
        if mem.is_dir():
            for p in sorted(mem.rglob("*.md")):
                print(f"\n----- memory/{p.relative_to(mem)} -----")
                print(p.read_text(encoding="utf-8"))


def cmd_install(a):
    dest = str(Path(a.project).resolve())
    if not Path(dest).is_dir():
        sys.exit(f"Destination project folder doesn't exist: {dest}")
    projects = config_dir(a.config_dir) / "projects"
    pdir = projects / slugify(dest)

    with tempfile.TemporaryDirectory() as tmp:
        molt, m = open_molt(a.molt, tmp)
        src = m["source"]
        label = re.sub(r"[^A-Za-z0-9_.-]", "-", m.get("name") or "molt")
        mapper = PathMapper(src["project_path"], src.get("path_style", "posix"), dest)
        logs = sorted((molt / "sessions").glob("*.jsonl"))
        if not logs:
            sys.exit("This molt has no chat log (a knowledge-only molt), so there is nothing to resume. "
                     "Merge it instead (agent-unmolt mode B), or ask its owner for a --full molt.")
        id_map = {p.stem: str(uuid.uuid4()) for p in logs} if a.new_id else {}

        # Check everything before writing anything.
        clashes = [pdir / f"{id_map.get(p.stem, p.stem)}.jsonl" for p in logs
                   if (pdir / f"{id_map.get(p.stem, p.stem)}.jsonl").exists()]
        if clashes and not a.force:
            sys.exit("Session(s) already installed here (use --new-id for a separate clone, or --force to overwrite):\n  "
                     + "\n  ".join(map(str, clashes)))

        pdir.mkdir(parents=True, exist_ok=True)
        installed = []
        for log in logs:
            new_id = id_map.get(log.stem, log.stem)
            rewrite_jsonl(log, pdir / f"{new_id}.jsonl", mapper, id_map)
            side = log.with_suffix("")
            if side.is_dir():
                target = pdir / new_id
                if target.exists() and a.force:
                    shutil.rmtree(target)
                copy_sidecar(side, target, mapper, id_map)
            installed.append((log.stem, new_id))

        added, same, conflicts = [], [], []
        mem = molt / "memory"
        copy_memory = mem.is_dir() and not a.no_memory
        if copy_memory:
            dmem = pdir / "memory"
            for p in sorted(mem.rglob("*")):
                if not p.is_file():
                    continue
                rel = p.relative_to(mem)
                out = dmem / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                if not out.exists():
                    shutil.copy2(p, out)
                    added.append(str(rel))
                elif filecmp.cmp(p, out, shallow=False):
                    same.append(str(rel))
                else:
                    alt = out.with_name(f"{out.stem}.from-molt-{label}{out.suffix}")
                    shutil.copy2(p, alt)
                    conflicts.append(str(alt.relative_to(dmem)))

    print(f"Installed into {pdir}")
    print(f"  cwd rewritten: {src['project_path']} -> {dest} ({mapper.mapped} lines)")
    if mapper.unmapped:
        print(f"  left unchanged (outside the source project): {', '.join(sorted(mapper.unmapped))}")
    for old, new in installed:
        print(f"  session {new}" + (f"  (clone of {old})" if old != new else ""))
    if copy_memory:
        print(f"  memory: added {len(added)}, identical {len(same)}, conflicts {len(conflicts)}")
        for c in conflicts:
            print(f"    merge needed: memory/{c}")
    print(f"Resume: cd \"{dest}\" && claude --resume" + (f" {installed[-1][1]}" if installed else ""))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("inspect", help="show manifest, HANDOFF.md and memory")
    i.add_argument("molt")
    i.add_argument("--config-dir", default=None, help="Claude config dir, to compare bundled skills with installed ones")
    i.set_defaults(func=cmd_inspect)
    n = sub.add_parser("install", help="install chat logs + memory for a destination project")
    n.add_argument("molt")
    n.add_argument("--project", default=os.getcwd(), help="destination project folder (default: current dir)")
    n.add_argument("--config-dir", default=None, help="Claude config dir (default: $CLAUDE_CONFIG_DIR or ~/.claude)")
    n.add_argument("--new-id", action="store_true", help="give sessions new ids (a clone that can coexist with the original)")
    n.add_argument("--force", action="store_true", help="overwrite sessions with the same id")
    n.add_argument("--no-memory", action="store_true", help="don't copy memory files")
    n.set_defaults(func=cmd_install)
    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")  # Windows pipes default to cp1252
    main()
