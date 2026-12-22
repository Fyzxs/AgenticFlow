r"""Acceptance-criteria traceability gate for a run.

  python -I engine/ac_trace.py --run <dir>                     # plan check (after Locate)
  python -I engine/ac_trace.py --run <dir> --require-evidence  # delivery check (before Deliver)

Plan check fails when:
  - brief.md has no acceptance criteria, or a criterion is not tagged (stated) or (inferred);
  - a work package has no "## Acceptance criteria" section, or the section names nothing;
  - a brief criterion is served by no work package;
  - a package claims to serve a criterion the brief does not define.
  - a work package's "## Flag plan" does not state exactly one of: a flag (`flag: \`name\``), `unflaggable`, or
    `not-required`; or an unflaggable / not-required plan gives no `revert:` path;
  - a package says `not-required` while neither the project policy (.fyzxsflow/feature-flags.md
    "Policy: not-required") nor the brief (`flags: not-required`) allows it.
Delivery check also fails when a criterion (brief AC-n or package WP-xx.n) has no report row marking it
"met" with evidence that resolves, or when any Validator report (reports/*.validator.*.md) marks it not met: the
checker's verdict wins over the author's. A Validator's "partial" means not yet: it blocks until a Validator's own
row marks the criterion met with evidence that resolves. Evidence resolves when it names at least one of:
  - `path:line` (or `path:line-line`) for a file that exists, relative to the repo root (the line is not held
    to the file: lines move as the code changes), or `path#Symbol` for a file that contains the symbol;
  - a Runner summary (`runner/<invocation>.json`, relative to the run) whose result is pass;
  - a test, written `test <Name>` or test `<Name>`, whose name appears in a tracked source file;
  - an existing file, relative to the repo root or the run (a screenshot, a proof file).
A package with `status: deferred` (the owner held it: lanes.py park) still traces, marked "(deferred)": a brief
criterion only deferred packages serve is reported as deferred, not unserved, and neither it nor the deferred
packages' own criteria need evidence at delivery. The PR description says what was deferred.
Exit 0 = pass, 1 = fail, 2 = usage error.
"""

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from layout import HOME, PACKAGE  # noqa: E402

BRIEF_AC = re.compile(r"\*\*(AC-\d+)\*\*\s*\((stated|inferred)\b", re.I)  # also "(stated, amended (owner, ...))"
ANY_BRIEF_AC = re.compile(r"\*\*(AC-\d+)\*\*")
SERVES = re.compile(r"^\s*-\s*Serves:\s*(.+)$", re.M | re.I)
AC_ID = re.compile(r"\bAC-\d+\b")
WP_CRIT = re.compile(r"\*\*(WP-\d+\.\d+)\*\*")
BAD_WP_CRIT = re.compile(r"\*\*(WP-\d+\.\d+[^\d*\s][^*]*|WP-\d+\.\d+\s*\([^)]*\))\*\*")
RANGE = re.compile(r"AC-\d+\s*(?:\.\.|–|—|-|to)\s*(?:AC-)?\d+\b", re.I)
PATH_LINE = re.compile(r"([\w./\-]+\.[\w]+):(\d+)(?:-(\d+))?")
RUNNER_REF = re.compile(r"(runner/[\w.-]+\.json)")
TEST_REF = re.compile(r"\btest\s+`?([A-Za-z_][\w.]*)`?", re.I)
SYMBOL_REF = re.compile(r"([\w./\-]+\.[\w]+)#([A-Za-z_$][\w$-]*(?:\.[\w$-]+)*)")
PATH_REF = re.compile(r"`([^`\s]+[/.][^`\s]+)`|(?<![\w`])((?:[\w.-]+/)+[\w.-]+\.\w+)")
SKIP_DIRS = {".git", "node_modules", "bin", "obj", ".venv", "venv", "__pycache__", HOME, "dist", "build"}
REPORT_ROW = re.compile(r"^\|\s*((?:AC|WP)-[\d.]+)\s*\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|", re.M)


POLICY = re.compile(r"^Policy:\s*`?(required|not-required)`?", re.M | re.I)
BRIEF_FLAGS = re.compile(r"\A---\n.*?^flags:\s*(not-required|required|project-policy)\b.*?\n---\n", re.M | re.S | re.I)
FLAGGED = re.compile(r"^\s*-\s*flag:\s*`(?!<)[^`]+`", re.M)
UNFLAGGABLE = re.compile(r"^\s*-\s*unflaggable\b", re.M | re.I)
NOT_REQUIRED = re.compile(r"^\s*-\s*not-required\b", re.M | re.I)
REVERT = re.compile(r"revert:\s*(?!<)\S", re.I)


def project_policy(root: pathlib.Path) -> str:
    """Fail closed: no file or no Policy line means flags are required."""
    path = root / HOME / "feature-flags.md"
    if not path.exists():
        return "required"
    m = POLICY.search(path.read_text(encoding="utf-8"))
    return m.group(1).lower() if m else "required"


def flag_problems(name: str, plan: str, allowed_not_required: bool) -> list:
    lines = [l for l in plan.splitlines() if "<" not in l]  # unfilled template lines carry <placeholders>
    filled = "\n".join(lines)
    kinds = [k for k, rx in (("flag", FLAGGED), ("unflaggable", UNFLAGGABLE), ("not-required", NOT_REQUIRED))
             if rx.search(filled)]
    if len(kinds) != 1:
        return [f"{name}: flag plan must state exactly one of a flag, unflaggable, or not-required (found {kinds or 'none'})"]
    kind = kinds[0]
    problems = []
    if kind in ("unflaggable", "not-required") and not REVERT.search(filled):
        problems.append(f"{name}: a {kind} flag plan must state its revert path (revert: ...)")
    if kind == "not-required" and not allowed_not_required:
        problems.append(f"{name}: not-required, but neither the project policy nor the brief allows skipping flags")
    return problems


def section(text: str, heading: str) -> str:
    m = re.search(r"^##\s+" + re.escape(heading) + r"\s*$(.*?)(?=^##\s|\Z)", text, re.M | re.S | re.I)
    return m.group(1) if m else ""


def strip_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def name_in_repo(root: pathlib.Path, name: str, untracked: bool = False) -> bool:
    if subprocess.run(["git", "rev-parse", "--git-dir"], cwd=root, capture_output=True).returncode == 0:
        also = ["--untracked"] if untracked else []
        found = subprocess.run(["git", "grep", "-q", *also, "-w", "-F", name, "--", ".", f":(exclude){HOME}"],
                               cwd=root, capture_output=True)
        return found.returncode == 0
    for dirpath, dirnames, filenames in os.walk(root):  # not a git repo: a bounded scan of source files
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            f = pathlib.Path(dirpath) / fn
            try:
                if f.stat().st_size < 1_000_000 and re.search(rf"\b{re.escape(name)}\b", f.read_text(encoding="utf-8")):
                    return True
            except (OSError, UnicodeDecodeError):
                continue
    return False


def evidence_resolves(evidence: str, run: pathlib.Path, root: pathlib.Path, untracked: bool = False):
    """None when some piece of the evidence checks out, else why none did. untracked: a test in a file not added to
    git yet counts too (a report checked before its package is committed)."""
    tried = []
    for m in PATH_LINE.finditer(evidence):
        if (root / m.group(1)).is_file():
            return None
        tried.append(f"{m.group(1)} does not exist")
    for m in SYMBOL_REF.finditer(evidence):
        f, symbol = root / m.group(1), m.group(2).rstrip(".")
        if not f.is_file():
            tried.append(f"{m.group(1)} does not exist")
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        if symbol in text or symbol.lower().replace("-", " ") in text.lower():
            return None
        tried.append(f"{symbol} does not appear in {m.group(1)}")
    for m in RUNNER_REF.finditer(evidence):
        f = run / m.group(1)
        try:
            result = json.loads(f.read_text(encoding="utf-8")).get("result")
        except (OSError, ValueError):
            result = None
        if result == "pass":
            return None
        tried.append(f"{m.group(1)} " + ("is missing" if result is None else f"has result {result}"))
    for m in TEST_REF.finditer(evidence):
        name = m.group(1).split(".")[-1]
        if name_in_repo(root, name):
            return None
        tried.append(f"test {name} is not found in the repo")
    rest = RUNNER_REF.sub(" ", SYMBOL_REF.sub(" ", PATH_LINE.sub(" ", evidence)))  # a failed citation isn't a bare path
    for m in PATH_REF.finditer(rest):
        ref = (m.group(1) or m.group(2)).rstrip(".,;")
        if (root / ref).exists() or (run / ref).exists():
            return None
        tried.append(f"{ref} does not exist")
    return "; ".join(tried) if tried else "names no path:line, path#Symbol, Runner summary, test or file"


def check(run: pathlib.Path, require_evidence: bool, root: pathlib.Path = None):
    problems = []
    brief_path = run / "brief.md"
    if not brief_path.exists():
        return ["brief.md is missing"], {}
    raw_brief = brief_path.read_text(encoding="utf-8")
    brief = strip_comments(raw_brief)
    if root is None:  # the folder containing .fyzxsflow/, wherever the run sits under runs/
        root = next((p.parent for p in run.resolve().parents if p.name == HOME), run.parent)
    m = BRIEF_FLAGS.match(raw_brief)
    brief_flags = m.group(1).lower() if m else "project-policy"
    allowed_not_required = brief_flags == "not-required" or (
        brief_flags != "required" and project_policy(root) == "not-required")
    ac_section = section(brief, "Acceptance criteria")
    defined = ANY_BRIEF_AC.findall(ac_section)
    if not defined:
        problems.append("brief.md defines no acceptance criteria (no work may be implemented without them)")
    tagged = {m.group(1).upper() for m in BRIEF_AC.finditer(ac_section) if m.group(2)}
    for ac in defined:
        if ac.upper() not in tagged:
            problems.append(f"{ac} is not tagged (stated) or (inferred)")
    brief_acs = {a.upper() for a in defined}

    served = {}
    package_criteria = []
    packages = sorted((run / "work-packages").glob("*.md")) if (run / "work-packages").is_dir() else []
    if not packages:
        problems.append("no work packages")
    deferred_acs, deferred_crits = set(), set()
    live_served = set()
    for wp in packages:
        text = strip_comments(wp.read_text(encoding="utf-8"))
        fm = re.match(r"\A---\n(.*?)\n---", text, re.S)
        deferred = bool(fm and re.search(r"^status:\s*deferred\b", fm.group(1), re.M))
        sec = section(text, "Acceptance criteria")
        for m in SERVES.finditer(sec):
            if RANGE.search(m.group(1)):
                problems.append(f"{wp.name}: 'Serves: {m.group(1).strip()}' uses a range; list every id "
                                "(a range counts only its two ends)")
        serves = [a.upper() for m in SERVES.finditer(sec) for a in AC_ID.findall(m.group(1))]
        crits = WP_CRIT.findall(sec)
        for bad in BAD_WP_CRIT.findall(sec):
            problems.append(f"{wp.name}: criterion id **{bad}** is not traced: ids are digits only (WP-nn.n)")
        if not serves and not crits:
            problems.append(f"{wp.name}: acceptance criteria section is missing or empty")
        if deferred:
            deferred_crits.update(c.upper() for c in crits)
        else:
            live_served.update(serves)
        for a in serves:
            served.setdefault(a, []).append(wp.name + (" (deferred)" if deferred else ""))
            if a not in brief_acs:
                problems.append(f"{wp.name}: serves {a}, which brief.md does not define")
        package_criteria.extend(crits)
        problems.extend(flag_problems(wp.name, section(text, "Flag plan"), allowed_not_required))
    for a in sorted(brief_acs - set(served)):
        problems.append(f"{a} is not served by any work package")
    deferred_acs = {a for a in served if a not in live_served}

    if require_evidence:
        met, unresolved, refuted, partial, confirmed = {}, {}, {}, {}, set()
        reports = sorted((run / "reports").glob("*.md")) if (run / "reports").is_dir() else []
        for r in reports:
            is_validator = ".validator." in r.name
            for crit, status, evidence in REPORT_ROW.findall(strip_comments(r.read_text(encoding="utf-8"))):
                crit, status, evidence = crit.upper(), status.strip().lower(), evidence.strip()
                if is_validator and status == "not met":
                    refuted[crit] = r.name
                elif is_validator and status == "partial":
                    partial[crit] = r.name
                if status != "met" or evidence in ("", "-", "..."):
                    continue
                why = evidence_resolves(evidence, run, root)
                if why is None:
                    met[crit] = r.name
                    if is_validator:
                        confirmed.add(crit)
                else:
                    unresolved.setdefault(crit, f"{r.name}: '{evidence[:80]}' ({why})")
        for crit in sorted((brief_acs | {c.upper() for c in package_criteria}) - deferred_acs - deferred_crits):
            if crit in refuted:
                problems.append(f"{crit} is marked not met by {refuted[crit]} (a Validator's verdict wins)")
            elif crit in partial and crit not in confirmed:
                problems.append(f"{crit} is marked partial by {partial[crit]}: it needs a Validator's row marking "
                                "it met")
            elif crit not in met:
                problems.append(f"{crit} has no report marking it met with evidence that resolves"
                                + (f": {unresolved[crit]}" if crit in unresolved else ""))
    return problems, served


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--run", required=True)
    p.add_argument("--require-evidence", action="store_true")
    p.add_argument("--root", help="repo root (default: the folder containing .fyzxsflow/)")
    args = p.parse_args(argv)
    if getattr(args, "run", None):  # a bare run id resolves under .fyzxsflow/runs/
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        from layout import resolve_run
        args.run = str(resolve_run(args.run))
    run = pathlib.Path(args.run).resolve()
    if not run.is_dir():
        print(f"run folder not found: {run}", file=sys.stderr)
        return 2
    problems, served = check(run, args.require_evidence, pathlib.Path(args.root).resolve() if args.root else None)
    for a, wps in sorted(served.items()):
        print(f"{a}: {', '.join(wps)}" + ("  -> deferred" if all(w.endswith("(deferred)") for w in wps) else ""))
    for prob in problems:
        print(f"FAIL {prob}")
    print(f"ac_trace: {'pass' if not problems else 'fail'} ({len(problems)} problems)")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
