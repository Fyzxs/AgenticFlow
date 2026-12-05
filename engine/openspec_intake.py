r"""OpenSpec changes as FyzxsFlow input: parse a change, check the run traces it, tick its tasks, archive it.

  python -I engine/openspec_intake.py list [--root .]
      -> the active changes in openspec/changes/ (one per line), or "none"
  python -I engine/openspec_intake.py parse --run <dir> --change <id | change folder | file in it> [--root .]
      -> writes <run>/openspec.json (requirements, scenarios, tasks, decisions, each with path:line) and
         <run>/openspec-criteria.md (draft AC lines for the Work Summarizer, in order, each carrying its source).
         Runs `openspec validate <id> --strict` first when the openspec CLI is on PATH.
         Exit 1 when the change is invalid (the issues are printed); the run stops at Intake.
  python -I engine/openspec_intake.py check --run <dir> [--stage intake|plan|deliver]
      intake:  every scenario (and every scenario-less or REMOVED requirement, and every "unchanged" guard) has a
               brief criterion citing it; every citation names something that exists; a cited delta whose text
               changed since the criterion was written fails (re-run parse, then amend the criterion).
      plan:    also every task in tasks.md is mapped to a work package (`- OpenSpec tasks: 1.1, 1.2`) or listed
               as not built, with a reason, in reports/build-coordinator.plan.md under
               `## OpenSpec tasks not built` (`- 1.3: <reason>`); every mapped task exists.
      deliver: also every task mapped to a done package is ticked, and the change was archived, or the archive
               was switched off or left to the owner (no CLI), as `archive` recorded.
      Exit 0 = pass, 1 = fail, 2 = usage error.
  python -I engine/openspec_intake.py tick --run <dir>
      -> ticks (`- [x]`) in the change's tasks.md every task mapped to a package whose status is done.
  python -I engine/openspec_intake.py archive --run <dir>
      -> with the step `openspec-archive` on and the openspec CLI on PATH, runs `openspec archive <id> --yes`
         (it merges the deltas into openspec/specs/ and moves the change to changes/archive/). Records the
         outcome in <run>/openspec-archive.json: archived | off | left-to-owner | failed. Exit 1 only on failed.

A brief criterion cites its source in an HTML comment the scripts read and readers can skip:
    - **AC-3** (stated): Given ..., when ..., then ... <!-- openspec: <key> #<hash> -->
The key is `<capability>/<requirement>/<scenario>` (a scenario), `<capability>/<requirement>` (a requirement with
no scenario, or a REMOVED one), or `spec:<capability>/<requirement>/<scenario>` (an "unchanged" guard from
openspec/specs/). The hash is the first 8 hex digits of the sha1 of the source's normalised text. A withdrawn
criterion's comment (`<!-- withdrawn AC-n: ... openspec: <key> ... -->`) still accounts for its source.
"""

import argparse
import datetime
import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

OPS = ("ADDED", "MODIFIED", "REMOVED", "RENAMED")
OP_HEAD = re.compile(r"^##\s+(ADDED|MODIFIED|REMOVED|RENAMED)\s+Requirements\s*$", re.I)
H2 = re.compile(r"^##\s+(.+?)\s*$")
REQ = re.compile(r"^###\s+Requirement:\s*(.+?)\s*$", re.I)
SCEN = re.compile(r"^####\s+Scenario:\s*(.+?)\s*$", re.I)
H3 = re.compile(r"^###\s+(.+?)\s*$")
DECISION = re.compile(r"^###\s+Decision:\s*(.+?)\s*$", re.I)
FENCE = re.compile(r"^\s*(```|~~~)")
TASK = re.compile(r"^(\s*-\s*\[)( |x|X)(\]\s*)(?:(\d+(?:\.\d+)*)\.?\s+)?(.*)$")
TASK_GROUP = re.compile(r"^##\s+(?:(\d+)\.?\s+)?(.+?)\s*$")
RENAME = re.compile(r"^\s*-\s*(FROM|TO)\s*:\s*(?:`)?\s*(?:###\s+Requirement:\s*)?(.+?)\s*(?:`)?\s*$", re.I)
KEYWORD = re.compile(r"^\s*[-*]\s*(?:\*\*)?(GIVEN|WHEN|THEN|AND|BUT)(?:\*\*)?\s*:?\s*(?:\*\*)?\s*(.*)$", re.I)
CITE = re.compile(r"openspec:\s*([^\s#>][^#>]*?)\s*(?:#([0-9a-f]{8}))?\s*-->", re.I)
TAG = re.compile(r"\*\*AC-\d+\*\*\s*\((stated|inferred)\b", re.I)
BRIEF_AC_LINE = re.compile(r"^\s*-\s*\*\*(AC-\d+)\*\*.*$", re.M)
WP_TASKS = re.compile(r"^\s*-\s*OpenSpec tasks:\s*(.+)$", re.M | re.I)
NOT_BUILT_HEAD = re.compile(r"^##\s+OpenSpec tasks not built\s*$", re.I | re.M)
NOT_BUILT_LINE = re.compile(r"^\s*-\s*`?([\w.]+)`?\s*[:—-]\s*(\S.*)$")
SKIP_SPECS = re.compile(r"^\s*skip_specs\s*:\s*(true|yes)\s*$", re.I | re.M)
STATUS = re.compile(r"^status:\s*(\w+)", re.M)


def h8(text: str) -> str:
    return hashlib.sha1(" ".join(text.split()).encode("utf-8")).hexdigest()[:8]


def rel(root: pathlib.Path, path: pathlib.Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def lines_of(path: pathlib.Path) -> list:
    """(line number, text) pairs outside fenced code blocks."""
    out, fenced = [], False
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if FENCE.match(line):
            fenced = not fenced
            continue
        if not fenced:
            out.append((n, line.rstrip()))
    return out


# ---------------------------------------------------------------- finding the change

def openspec_dir(root: pathlib.Path) -> pathlib.Path:
    return root / "openspec"


def active_changes(root: pathlib.Path) -> list:
    changes = openspec_dir(root) / "changes"
    if not changes.is_dir():
        return []
    return sorted(p.name for p in changes.iterdir() if p.is_dir() and p.name != "archive")


def resolve(root: pathlib.Path, ref: str, archived_ok: bool = False) -> pathlib.Path:
    """A change id, its folder, or any file inside it -> the change folder. Raises SystemExit with a reason."""
    changes = openspec_dir(root) / "changes"
    ref = ref.strip().strip('"').strip("'")
    candidate = pathlib.Path(ref)
    if not candidate.is_absolute():
        candidate = root / candidate
    if candidate.exists():
        path = candidate.resolve()
        if path.is_file():
            path = path.parent
        # Walk up to the folder directly under changes/ (or changes/archive/).
        while path.parent not in (changes.resolve(), (changes / "archive").resolve()) and path != path.parent:
            path = path.parent
        if path.parent == (changes / "archive").resolve() and not archived_ok:
            raise SystemExit(f"{rel(root, path)} is already archived: OpenSpec considers it shipped")
        if path.parent in (changes.resolve(), (changes / "archive").resolve()):
            return path
        raise SystemExit(f"{ref} is not inside {rel(root, changes)}/<change-id>/")
    if (changes / ref).is_dir():
        return changes / ref
    archived = sorted((changes / "archive").glob(f"*-{ref}")) if (changes / "archive").is_dir() else []
    if archived and archived_ok:
        return archived[-1]
    if archived:
        raise SystemExit(f"{ref} is already archived ({rel(root, archived[-1])}): OpenSpec considers it shipped")
    have = active_changes(root)
    raise SystemExit(f"no OpenSpec change {ref!r} in {rel(root, changes)}/; active: {', '.join(have) or 'none'}")


# ---------------------------------------------------------------- parsing

def scenario_text(body: list) -> str:
    """Scenario bullets -> one sentence: 'Given a, when b, then c, and d.'"""
    parts = []
    for _, line in body:
        m = KEYWORD.match(line)
        if m:
            word, rest = m.group(1).capitalize(), m.group(2).replace("**", "").strip()
            parts.append(f"{word if not parts else word.lower()} {rest}".strip())
        elif line.strip() and parts:
            parts[-1] += " " + line.strip().lstrip("-* ").replace("**", "")
        elif line.strip():
            parts.append(line.strip().lstrip("-* ").replace("**", ""))
    text = ", ".join(p.rstrip(".;,") for p in parts)
    return text + "." if text else ""


def plain(body: list) -> str:
    return " ".join(l.strip().replace("**", "") for _, l in body if l.strip())


def parse_requirements(path: pathlib.Path, root: pathlib.Path, capability: str, delta: bool) -> tuple:
    """-> (requirements, renames). Each requirement: op, name, text, line, scenarios[{name, text, line}]."""
    reqs, renames, op, cur, scen = [], [], None if delta else "CURRENT", None, None
    in_reqs = not delta

    def close_scen():
        nonlocal scen
        if scen is not None and cur is not None:
            scen["text"] = scenario_text(scen.pop("body"))
            cur["scenarios"].append(scen)
        scen = None

    def close_req():
        nonlocal cur
        close_scen()
        if cur is not None:
            cur["text"] = plain(cur.pop("body"))
            reqs.append(cur)
        cur = None

    for n, line in lines_of(path):
        m = OP_HEAD.match(line)
        if m:
            close_req()
            op, in_reqs = m.group(1).upper(), True
            continue
        if H2.match(line) and not line.startswith("###"):
            close_req()
            in_reqs = (not delta) and line.strip().lower() == "## requirements"
            if delta:
                op = None
            continue
        if not in_reqs:
            continue
        if op == "RENAMED":
            r = RENAME.match(line)
            if r and r.group(1).upper() == "FROM":
                renames.append({"from": r.group(2), "to": None, "line": n})
            elif r and renames and renames[-1]["to"] is None:
                renames[-1]["to"] = r.group(2)
            continue
        m = REQ.match(line)
        if m:
            close_req()
            cur = {"op": op, "capability": capability, "name": m.group(1), "line": n, "body": [], "scenarios": [],
                   "file": rel(root, path)}
            continue
        m = SCEN.match(line)
        if m and cur is not None:
            close_scen()
            scen = {"name": m.group(1), "line": n, "body": []}
            continue
        if H3.match(line):
            close_req()
            continue
        if scen is not None:
            scen["body"].append((n, line))
        elif cur is not None:
            cur["body"].append((n, line))
    close_req()
    return reqs, renames


def parse_tasks(path: pathlib.Path) -> list:
    tasks, group, unnumbered = [], "", 0
    for n, line in lines_of(path):
        g = TASK_GROUP.match(line)
        if g and not line.startswith("###"):
            group = line[2:].strip()
            continue
        m = TASK.match(line)
        if m:
            tid = m.group(4)
            if not tid:
                unnumbered += 1
                tid = f"L{n}"
            tasks.append({"id": tid, "text": m.group(5).strip(), "done": m.group(2).lower() == "x", "line": n,
                          "group": group})
    return tasks


def sections(path: pathlib.Path) -> list:
    return [{"heading": m.group(1), "line": n} for n, l in lines_of(path) for m in [H2.match(l)] if m]


def parse_change(root: pathlib.Path, change: pathlib.Path) -> dict:
    data = {"change": change.name, "path": rel(root, change), "proposal": [], "decisions": [], "requirements": [],
            "renamed": [], "tasks": [], "skip_specs": False, "issues": []}
    meta = change / ".openspec.yaml"
    if meta.exists() and SKIP_SPECS.search(meta.read_text(encoding="utf-8")):
        data["skip_specs"] = True
    if (change / "proposal.md").exists():
        data["proposal"] = sections(change / "proposal.md")
    else:
        data["issues"].append(f"{data['path']}/proposal.md is missing")
    if (change / "design.md").exists():
        data["decisions"] = [{"name": m.group(1), "line": n, "file": rel(root, change / "design.md")}
                             for n, l in lines_of(change / "design.md") for m in [DECISION.match(l)] if m]
        data["design"] = sections(change / "design.md")
    if (change / "tasks.md").exists():
        data["tasks"] = parse_tasks(change / "tasks.md")
        ids = [t["id"] for t in data["tasks"]]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            data["issues"].append(f"tasks.md repeats task ids: {', '.join(dupes)}")
    for spec in sorted((change / "specs").glob("*/spec.md")) if (change / "specs").is_dir() else []:
        reqs, renames = parse_requirements(spec, root, spec.parent.name, delta=True)
        for r in reqs:
            if r["op"] is None:
                data["issues"].append(f"{r['file']}:{r['line']}: requirement {r['name']!r} is under no "
                                      "ADDED/MODIFIED/REMOVED heading")
            elif r["op"] in ("ADDED", "MODIFIED") and not r["text"] and not r["scenarios"]:
                data["issues"].append(f"{r['file']}:{r['line']}: requirement {r['name']!r} is empty")
            for s in r["scenarios"] if r["op"] in ("ADDED", "MODIFIED") else []:
                if not s["text"]:
                    data["issues"].append(f"{r['file']}:{s['line']}: scenario {s['name']!r} has no steps")
        data["requirements"] += [r for r in reqs if r["op"]]
        data["renamed"] += [{**x, "capability": spec.parent.name, "file": rel(root, spec)} for x in renames]
    if not data["requirements"] and not data["renamed"] and not data["skip_specs"]:
        data["issues"].append(f"{data['path']} has no spec deltas (specs/<capability>/spec.md) and does not say "
                              "skip_specs: true in .openspec.yaml")
    data["guards"] = guards(root, data)
    data["criteria"] = criteria(data)
    return data


def guards(root: pathlib.Path, data: dict) -> list:
    """Scenarios of current specs this change modifies (MODIFIED/REMOVED/RENAMED) that it leaves untouched."""
    touched = {}
    for r in data["requirements"]:
        if r["op"] in ("MODIFIED", "REMOVED"):
            touched.setdefault(r["capability"], set())
    for x in data["renamed"]:
        touched.setdefault(x["capability"], set())
    for r in data["requirements"]:
        touched.get(r["capability"], set()).add(r["name"].lower())
    for x in data["renamed"]:
        touched[x["capability"]].update(n.lower() for n in (x["from"], x["to"]) if n)
    out = []
    for cap, names in sorted(touched.items()):
        spec = openspec_dir(root) / "specs" / cap / "spec.md"
        if not spec.exists():
            continue
        reqs, _ = parse_requirements(spec, root, cap, delta=False)
        for r in reqs:
            if r["name"].lower() in names:
                continue
            for s in r["scenarios"]:
                out.append({"key": f"spec:{cap}/{r['name']}/{s['name']}", "text": s["text"],
                            "cite": f"{r['file']}:{s['line']}"})
    return out


def criteria(data: dict) -> list:
    """The criteria the brief must account for, in order: ADDED/MODIFIED scenarios (stated), scenario-less
    requirements (stated), REMOVED requirements (stated), then the unchanged guards (inferred)."""
    out = []
    for r in data["requirements"]:
        base = f"{r['capability']}/{r['name']}"
        if r["op"] == "REMOVED":
            text = f"The requirement \"{r['name']}\" ({r['capability']}) is removed: the behaviour it described " \
                   f"no longer happens." + (f" {r['text']}" if r["text"] else "")
            out.append({"key": base, "kind": "removed", "tag": "stated", "text": text,
                        "hash": h8(r["text"] + "|removed"), "cite": f"{r['file']}:{r['line']}"})
        elif r["scenarios"]:
            for s in r["scenarios"]:
                out.append({"key": f"{base}/{s['name']}", "kind": "scenario", "tag": "stated", "text": s["text"],
                            "hash": h8(s["text"]), "cite": f"{r['file']}:{s['line']}"})
        else:
            out.append({"key": base, "kind": "requirement", "tag": "stated", "text": r["text"],
                        "hash": h8(r["text"]), "cite": f"{r['file']}:{r['line']}"})
    for g in data["guards"]:
        out.append({"key": g["key"], "kind": "guard", "tag": "inferred",
                    "text": f"Unchanged: {g['text']}", "hash": h8(g["text"]), "cite": g["cite"]})
    return out


def draft(data: dict) -> str:
    lines = [f"# Draft criteria from OpenSpec change `{data['change']}`", "",
             "<!-- Written by openspec_intake.py parse. The Work Summarizer copies these into brief.md in this order,",
             "     keeping each line's openspec comment. Stated lines keep the spec's words; split a line only to keep",
             "     one behaviour per criterion, each part keeping the same comment. -->", ""]
    for i, c in enumerate(data["criteria"], 1):
        lines.append(f"- **AC-{i}** ({c['tag']}): {c['text']} <!-- openspec: {c['key']} #{c['hash']} -->")
        lines.append(f"  - source: `{c['cite']}`")
    if data["decisions"]:
        lines += ["", "## Settled design decisions (design.md, for Constraints)"]
        lines += [f"- {d['name']} — `{d['file']}:{d['line']}`" for d in data["decisions"]]
    if data["renamed"]:
        lines += ["", "## Renamed requirements (for Constraints, no criterion)"]
        lines += [f"- {x['capability']}: \"{x['from']}\" → \"{x['to']}\" — `{x['file']}:{x['line']}`"
                  for x in data["renamed"]]
    if data["tasks"]:
        done = [t["id"] for t in data["tasks"] if t["done"]]
        lines += ["", f"## Tasks ({len(data['tasks'])}; already ticked: {', '.join(done) or 'none'})",
                  "<!-- For the Build Coordinator: map each to a package (`- OpenSpec tasks: ...`) or list it as not",
                  "     built. A ticked task may already be in the code: the Code Indicator checks it. -->"]
        lines += [f"- {t['id']} [{'x' if t['done'] else ' '}] {t['text']}" for t in data["tasks"]]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- the CLI validator (optional)

def cli_validate(root: pathlib.Path, change_id: str) -> dict:
    exe = shutil.which("openspec")
    if not exe:
        return {"present": False, "result": "skipped", "detail": "openspec CLI not on PATH"}
    proc = subprocess.run([exe, "validate", change_id, "--strict"], cwd=root, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL)
    tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-15:])
    return {"present": True, "result": "pass" if proc.returncode == 0 else "fail", "detail": tail}


# ---------------------------------------------------------------- commands

def repo_root(start: pathlib.Path) -> pathlib.Path:
    for p in [start.resolve(), *start.resolve().parents]:
        if (p / ".fyzxsflow").is_dir() or (p / "openspec").is_dir() or (p / ".git").exists():
            return p
    return start.resolve()


def run_root(run: pathlib.Path) -> pathlib.Path:
    for p in run.resolve().parents:
        if p.name == ".fyzxsflow":
            return p.parent
    return repo_root(run)


def cmd_list(args) -> int:
    have = active_changes(pathlib.Path(args.root).resolve())
    print("\n".join(have) if have else "none")
    return 0


def cmd_parse(args) -> int:
    run = pathlib.Path(args.run)
    root = pathlib.Path(args.root).resolve() if args.root else run_root(run)
    try:
        change = resolve(root, args.change)
    except SystemExit as e:
        print(e, file=sys.stderr)
        return 1
    data = parse_change(root, change)
    data["cli"] = cli_validate(root, change.name) if not args.no_cli else {"present": False, "result": "skipped",
                                                                           "detail": "--no-cli"}
    data["parsed"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (run / "openspec.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    (run / "openspec-criteria.md").write_text(draft(data), encoding="utf-8", newline="\n")
    n_scen = sum(1 for c in data["criteria"] if c["kind"] == "scenario")
    print(f"change={data['change']} path={data['path']} requirements={len(data['requirements'])} "
          f"scenarios={n_scen} guards={len(data['guards'])} tasks={len(data['tasks'])} "
          f"decisions={len(data['decisions'])} criteria={len(data['criteria'])} cli={data['cli']['result']}")
    bad = list(data["issues"])
    if data["cli"]["result"] == "fail":
        bad.append("openspec validate --strict failed:\n" + data["cli"]["detail"])
    for issue in bad:
        print(f"INVALID {issue}")
    print(f"wrote {rel(root, run / 'openspec.json')} and {rel(root, run / 'openspec-criteria.md')}")
    return 1 if bad else 0


def load(run: pathlib.Path) -> dict:
    path = run / "openspec.json"
    if not path.exists():
        raise SystemExit(f"{path} is missing: run `openspec_intake.py parse --run {run} --change <id>` first")
    return json.loads(path.read_text(encoding="utf-8"))


def work_packages(run: pathlib.Path) -> list:
    folder = run / "work-packages"
    return sorted(folder.glob("WP-*.md")) if folder.is_dir() else []


def wp_status(text: str) -> str:
    fm = text.split("---", 2)[1] if text.startswith("---") else ""
    m = STATUS.search(fm)
    return m.group(1).lower() if m else "planned"


def task_map(run: pathlib.Path) -> tuple:
    """-> ({task id: [(package stem, status)]}, {task id: reason}, problems)"""
    mapped, problems = {}, []
    for wp in work_packages(run):
        text = wp.read_text(encoding="utf-8")
        for m in WP_TASKS.finditer(text):
            for tid in re.split(r"[,\s]+", m.group(1).strip()):
                tid = tid.strip("`").rstrip(".")
                if tid:
                    mapped.setdefault(tid, []).append((wp.stem, wp_status(text)))
    not_built = {}
    plan = run / "reports" / "build-coordinator.plan.md"
    if plan.exists():
        text = plan.read_text(encoding="utf-8")
        head = NOT_BUILT_HEAD.search(text)
        if head:
            for line in text[head.end():].splitlines():
                if line.startswith("#"):
                    break
                m = NOT_BUILT_LINE.match(line)
                if m:
                    not_built[m.group(1)] = m.group(2).strip()
    return mapped, not_built, problems


def archive_state(run: pathlib.Path) -> dict:
    path = run / "openspec-archive.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def cmd_check(args) -> int:
    run = pathlib.Path(args.run)
    root = run_root(run)
    try:
        stored = load(run)
    except SystemExit as e:
        print(f"FAIL {e}")
        return 1
    problems, notes = [], []
    try:
        change = resolve(root, stored["change"], archived_ok=True)
        current = parse_change(root, change)
        current["guards"], current["criteria"] = stored["guards"], [c for c in current["criteria"]
                                                                    if c["kind"] != "guard"] + \
            [c for c in stored["criteria"] if c["kind"] == "guard"]
    except SystemExit as e:
        problems.append(str(e))
        current = stored
        change = None
    brief = run / "brief.md"
    text = brief.read_text(encoding="utf-8") if brief.exists() else ""
    if not text:
        problems.append("brief.md is missing")
    cited, tags = {}, {}
    for line in text.splitlines():
        tag = TAG.search(line)
        for m in CITE.finditer(line):
            key = m.group(1).strip()
            cited.setdefault(key, []).append(m.group(2))
            if tag:
                tags.setdefault(key, set()).add(tag.group(1).lower())
    want = {c["key"]: c for c in current["criteria"]}
    for key, c in want.items():
        if key not in cited:
            problems.append(f"{c['kind']} {key} ({c['cite']}) has no brief criterion citing it")
            continue
        if not any(cited[key]):
            problems.append(f"the citation of {key} has no #hash: copy it from openspec-criteria.md")
        elif c["hash"] not in cited[key]:
            problems.append(f"{key} changed since its criterion was written (now #{c['hash']}, cited "
                            f"#{', #'.join(h for h in cited[key] if h)}): re-run parse and amend the criterion")
        want_tag = "inferred" if c["kind"] == "guard" else "stated"
        if tags.get(key, set()) - {want_tag}:
            problems.append(f"{key} is a {c['kind']}: its criterion is tagged ({want_tag}), not "
                            f"({', '.join(sorted(tags[key] - {want_tag}))})")
    for key in cited:
        if key not in want:
            problems.append(f"brief cites openspec: {key}, which the change does not define")
    acs = BRIEF_AC_LINE.findall(text)
    notes.append(f"{len(want)} source(s), {len(cited)} cited, {len(acs)} brief criteria")

    if args.stage in ("plan", "deliver"):
        mapped, not_built, extra = task_map(run)
        problems += extra
        ids = {t["id"] for t in current["tasks"]}
        for t in current["tasks"]:
            if t["id"] not in mapped and t["id"] not in not_built:
                problems.append(f"task {t['id']} ({t['text'][:60]}) is in no package and not listed under "
                                "## OpenSpec tasks not built in reports/build-coordinator.plan.md")
        for tid in sorted(set(mapped) | set(not_built)):
            if tid not in ids:
                problems.append(f"task {tid} is mapped but tasks.md has no such task")
        notes.append(f"{len(ids)} task(s): {len(set(mapped) & ids)} mapped, {len(set(not_built) & ids)} not built")

        if args.stage == "deliver":
            for t in current["tasks"]:
                pkgs = mapped.get(t["id"], [])
                live = [p for p in pkgs if p[1] != "deferred"]
                if live and all(s == "done" for _, s in live) and not t["done"]:
                    problems.append(f"task {t['id']} is built ({', '.join(p for p, _ in live)}) but not ticked: "
                                    "run openspec_intake.py tick")
            state = archive_state(run).get("state")
            if state == "archived":
                notes.append(f"archived as {archive_state(run).get('archived_as', '?')}")
            elif state in ("off", "left-to-owner"):
                notes.append(f"archive {state}: {archive_state(run).get('detail', '')}")
            elif state == "failed":
                problems.append(f"openspec archive failed: {archive_state(run).get('detail', '')}")
            else:
                problems.append("the change was not archived: run openspec_intake.py archive")

    for p in problems:
        print(f"FAIL {p}")
    print(f"{'FAIL' if problems else 'PASS'} openspec {args.stage}: " + "; ".join(notes))
    return 1 if problems else 0


def cmd_tick(args) -> int:
    run = pathlib.Path(args.run)
    root = run_root(run)
    stored = load(run)
    change = resolve(root, stored["change"])
    tasks_md = change / "tasks.md"
    if not tasks_md.exists():
        print("no tasks.md: nothing to tick")
        return 0
    mapped, _, _ = task_map(run)
    built = {tid for tid, pkgs in mapped.items()
             if [p for p in pkgs if p[1] != "deferred"] and all(s == "done" for _, s in pkgs if s != "deferred")}
    by_line = {t["line"]: t for t in parse_tasks(tasks_md) if t["id"] in built and not t["done"]}
    raw = tasks_md.read_text(encoding="utf-8")
    eol = "\r\n" if "\r\n" in raw else "\n"
    out = []
    for n, line in enumerate(raw.splitlines(), 1):
        if n in by_line:
            m = TASK.match(line)
            line = f"{m.group(1)}x{line[m.end(2):]}"
        out.append(line)
    if by_line:
        tasks_md.write_text(eol.join(out) + (eol if raw.endswith(("\n", "\r\n")) else ""), encoding="utf-8",
                            newline="")
    ticked = sorted(t["id"] for t in by_line.values())
    print(f"ticked {len(ticked)}: {', '.join(ticked) or 'none'} in {rel(root, tasks_md)}")
    return 0


def cmd_archive(args) -> int:
    run = pathlib.Path(args.run)
    root = run_root(run)
    stored = load(run)
    import steps as smod  # noqa: E402
    on, source = smod.state(root, run)["openspec-archive"]
    record = {"change": stored["change"], "at": datetime.datetime.now(datetime.timezone.utc)
              .strftime("%Y-%m-%dT%H:%M:%SZ")}
    exe = shutil.which("openspec")
    if not on:
        record.update(state="off", detail=f"step openspec-archive switched off ({source}): run `openspec archive "
                                          f"{stored['change']}` yourself")
    elif not exe:
        record.update(state="left-to-owner", detail=f"openspec CLI not on PATH: run `openspec archive "
                                                    f"{stored['change']}` yourself")
    else:
        proc = subprocess.run([exe, "archive", stored["change"], "--yes"], cwd=root, capture_output=True, text=True)
        tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-15:])
        archived = sorted((openspec_dir(root) / "changes" / "archive").glob(f"*-{stored['change']}"))
        if proc.returncode == 0 and archived:
            record.update(state="archived", archived_as=rel(root, archived[-1]), detail=tail)
        else:
            record.update(state="failed", detail=tail or f"exit {proc.returncode}")
    (run / "openspec-archive.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"archive={record['state']} {record.get('archived_as', '')} {record['detail'].splitlines()[-1] if record['detail'] else ''}".rstrip())
    return 1 if record["state"] == "failed" else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("list")
    s.add_argument("--root", default=".")
    s.set_defaults(fn=cmd_list)
    s = sub.add_parser("parse")
    s.add_argument("--run", required=True)
    s.add_argument("--change", required=True)
    s.add_argument("--root", default=None)
    s.add_argument("--no-cli", action="store_true", help="skip `openspec validate` even when the CLI is present")
    s.set_defaults(fn=cmd_parse)
    s = sub.add_parser("check")
    s.add_argument("--run", required=True)
    s.add_argument("--stage", choices=("intake", "plan", "deliver"), default="intake")
    s.set_defaults(fn=cmd_check)
    for name, fn in (("tick", cmd_tick), ("archive", cmd_archive)):
        s = sub.add_parser(name)
        s.add_argument("--run", required=True)
        s.set_defaults(fn=fn)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
