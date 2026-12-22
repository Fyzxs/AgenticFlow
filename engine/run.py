"""Create and track fyzxsflow run folders.

  python -I engine/run.py new --source prompt --ref "add a pull list page" [--branch <name> | --stay | --worktree]
                              [--base-branch <branch>]
      -> prints the run folder. In a git repo it first creates and switches to the run's working branch
         (default fyzxsflow/<run-id>) from HEAD, and records branch, base commit and base branch in input.md;
         --stay keeps the current branch (only when the owner asks for it); --worktree leaves this checkout alone
         and gives the run its own worktree beside the repo (<repo>.runs/<run-id>/), so several runs can be in
         flight at once: work on that run from there. base_branch (the roll-up PR's target unless the profile
         names one) is the branch you were on; from a detached HEAD it is --base-branch, else the remote's default
         branch (origin/HEAD), else the run refuses to start: it never records "HEAD"
  python -I engine/run.py log <run-dir> <stage> <status> "<message>"          -> appends a ledger line
      status: started | done | failed | gated | resumed | skipped | decided (an owner decision: "owner: <what they
      chose>", in their words where they gave them)
  python -I engine/run.py status <run-dir> [--lines 8]                        -> prints the latest ledger lines
  python -I engine/run.py checkpoint <run-dir> <stage>                        -> commits the run folder (only it)
  python -I engine/run.py edits <run-dir> [--record]                          -> lists files changed since the last checkpoint
  python -I engine/run.py close <run-dir> --outcome completed|abandoned [--note "PR #12"] [--override "<owner's words>"]
      -> `completed` is refused (exit 3, naming them) while a review in reviews.jsonl still waits for the owner;
         --override records the owner's words in the ledger and closes anyway. `abandoned` always closes.
         Removes the run's merged lanes (lanes.py close); a lane whose work isn't merged is kept.
  python -I engine/run.py list [--root .]          -> active runs in every worktree of the repo, with their last ledger line
  python -I engine/run.py packages <run-dir> [--current WP-04 [--agent implementer]]
      -> the plan with each package's status; with --current, "Package n of N: <title>", done packages, the next
         package, and (with --agent) the readable review file name reviews/<package file stem>.<agent>.md
  python -I engine/run.py stamp <report> --agent <a> [--host claude] [--up N | --down] [--model <override>]
      -> writes tier, model (host:model or host:inherit) and escalated into the report's frontmatter and commits
         the run folder: the agent's output is handed off the moment it returns. A report that doesn't say which
         model did the work gets model_reported: unknown (a note, not a refusal). Warns on a criteria row that
         isn't a bare id.
  python -I engine/run.py models <run-dir>      -> every report with its dispatched and self-reported model
  python -I engine/run.py package-status <run-dir> --wp WP-04 --status planned|building|done|deferred
                                       [--override "<the owner's words>"]
      -> sets the package's `status:` frontmatter line and nothing else (no hand edit). `done` is refused (exit 3,
         naming what's missing) until the package has: its maker's report (implementer, iac-implementer or
         e2e-implementer) and a Validator pass on it; a tester report from a separate dispatch and a Validator
         pass on it (not for iac-/e2e-implementer packages; a tests-only package's maker is its tester); a passing
         Runner summary (runner/<id>.json) cited by
         one of them; every report stamped. --override records the owner's words in the ledger and sets it anyway.
  python -I engine/run.py dispatch <run-dir> --wp WP-04 --role implementer|iac-implementer|e2e-implementer|tester|validator
                                   [--target <agent the validator checks>] [--worktree <lane>] [--note "<text>"]
      -> writes dispatch/<id>.md (the agent, the package, its context pack, scope, done check, the report to
         write and the dispatch id to put in it) and logs it; prints the one line to dispatch with: "Read <file>
         and follow it." A note adds context, never another role's work: a clause that seems to hand that work
         over prints a FyzxsFlow reminder and is logged with the dispatch (the done gate is the enforcement).
  python -I engine/run.py ship-check <run-dir>
      -> ready=yes|no: the last ci run, the last http proof run (when proofs were written), the last extreme run,
         the end-to-end modes (when the opt-in e2e step is on and .fyzxsflow/e2e.md says ready; before that a
         passing "not ready" row the PR description must mention), the extreme and pre-pr gate stages, Validator verdicts, open major findings, the acceptance-criteria
         evidence, open owner decisions, and a clean product tree. A Runner result counts only if the product
         files haven't changed since the commit it tested. A failure counts only when the owner accepted it (a
         fixed owner-decision finding with target ship:<check>). A mode configured "network": "airplane" counts
         only if its summary says it ran with the airplane check. The run says "Ready to push" only on ready=yes.

Runs live in .fyzxsflow/runs/active/<id>/ while work is in flight, and move to runs/completed/<id>/ (a PR was
delivered) or runs/abandoned/<id>/ (stopped, with the reason in the ledger) when closed. Only active runs are
resumed.

Runs are kept in git by default, so humans can review the brief, plan, reports and findings, and edit them
between stages: the next stage reads the edited files. .fyzxsflow/profile.md `Runs: local` turns commits
off. Raw step logs (runner/<invocation>/, gates/<invocation>/) are never committed; their JSON summaries are.

`edits --record` treats changes since the last checkpoint as owner edits: it writes a ledger line, a
`human-edit` finding per file (the Curator diffs them against the checkpoint to learn what the agent got
wrong), and checkpoints the edits. Files the engine writes (ledger, *.jsonl, runner/gates summaries) and review
files are never owner edits. It refuses (exit 3) while any agent report is unstamped: that output hasn't been
handed off, so it can't be told apart from an owner's change. Call it when the owner replies or a run resumes.

The run folder layout is described in .fyzxsflow/package/context/run-folder.md.
"""

import argparse
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from layout import HOME, PACKAGE  # noqa: E402

STATUSES = ("started", "done", "failed", "gated", "resumed", "skipped", "decided")
RUN_GITIGNORE = ("# Raw logs stay local; their summaries (runner/*.json, gates/*.json) and every other\n"
                 "# artifact are kept so the run can be reviewed and edited.\n"
                 "runner/*/\ngates/*/\n")
REVIEW_REQUESTS = """# Review requests for this run

<!-- Ask for reviews beyond each agent's level, for this run only. Edit this file any time; the next stage
     picks it up. One per line:
       - review: package=WP-03         - review: segment=db-migration     - review: agent=implementer
       - review: stage=deliver          - review: path=**/Auth/**          - review: all
       - autopilot                      (skip agent-level reviews this run; config review.always still applies)
       - pause: each                    (in Build, pause at every hand-off instead of reviewing on each group's PR)
     Replying to any review with -less-review or -more-review changes that agent's level for future runs. -->
"""
RUNS_MODE = re.compile(r"^\s*-?\s*Runs:\s*`?(commit|local)`?", re.M | re.I)
LEDGER_HEADER = "# Ledger\n\n| time (UTC) | stage | status | note |\n|---|---|---|---|\n"


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:30].rstrip("-")) or "run"


def base_branch(root: pathlib.Path, given: str = "") -> str:
    """The branch the run starts from: --base-branch, the current branch, or (detached HEAD) the remote's default."""
    if given:
        return given
    current = git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if current and current != "HEAD":
        return current
    default = git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").stdout.strip()
    if default.startswith("origin/"):
        return default[len("origin/"):]
    raise SystemExit("HEAD is detached and the remote names no default branch: pass --base-branch <branch> (the "
                     "branch the run's PR goes into)")


def base_behind(root: pathlib.Path, base: str):
    """(commits origin's copy of the base branch has that HEAD doesn't, note). Fetches that one branch first; with no
    remote, no such branch there, or no connection, it can't tell: 0 and a note, never a refusal."""
    if git(root, "remote", "get-url", "origin").returncode != 0:
        return 0, ""
    try:
        fetched = subprocess.run(["git", "fetch", "-q", "origin", f"+refs/heads/{base}:refs/remotes/origin/{base}"],
                                 cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                 timeout=120, stdin=subprocess.DEVNULL, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except subprocess.TimeoutExpired:
        return 0, f"couldn't fetch origin/{base} (timed out): the base was not checked"
    if fetched.returncode != 0:
        return 0, f"couldn't fetch origin/{base}: the base was not checked"
    count = git(root, "rev-list", "--count", f"HEAD..refs/remotes/origin/{base}").stdout.strip()
    return int(count or 0), ""


def run_worktree(root: pathlib.Path, run_id: str, name: str, given: str = ""):
    """A new worktree beside the repo for this run, on its own branch from HEAD; the current checkout is untouched.
    Returns (the worktree's root, frontmatter lines, ledger note) or exits 2."""
    if git(root, "rev-parse", "--git-dir").returncode != 0:
        raise SystemExit("--worktree needs a git repository")
    head = git(root, "rev-parse", "HEAD")
    if head.returncode != 0:
        raise SystemExit("the repository has no commits yet: commit something before starting a run")
    top = pathlib.Path(git(root, "rev-parse", "--show-toplevel").stdout.strip()).resolve()
    base, current = head.stdout.strip(), base_branch(root, given)
    branch = name or f"{HOME[1:]}/{run_id}"
    path = top.parent / f"{top.name}.runs" / run_id
    made = git(root, "worktree", "add", "-q", "-b", branch, str(path), "HEAD")
    if made.returncode != 0:
        raise SystemExit(f"could not create the run's worktree: {made.stderr.strip()}")
    return path, [f"branch: {branch}", f"base: {base}", f"base_branch: {current}", f"worktree: {path}"], \
        f"branch={branch} from {current}@{base[:9]} in worktree {path}"


def working_branch(root: pathlib.Path, run_id: str, name: str, stay: bool, given: str = ""):
    """Create and switch to the run's branch from HEAD. Returns (frontmatter lines, ledger note) or exits 2."""
    if git(root, "rev-parse", "--git-dir").returncode != 0:
        return [], "not a git repository: no working branch"
    head = git(root, "rev-parse", "HEAD")
    if head.returncode != 0:
        raise SystemExit("the repository has no commits yet: commit something before starting a run")
    if stay and git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "HEAD":
        raise SystemExit("--stay needs a branch: HEAD is detached")
    base, current = head.stdout.strip(), base_branch(root, given)
    if stay:
        return [f"branch: {current}", f"base: {base}", f"base_branch: {current}"], f"branch={current} (stayed)"
    branch = name or f"{HOME[1:]}/{run_id}"
    made = git(root, "switch", "-c", branch)
    if made.returncode != 0:
        raise SystemExit(f"could not create branch {branch}: {made.stderr.strip()}")
    return [f"branch: {branch}", f"base: {base}", f"base_branch: {current}"], f"branch={branch} from {current}@{base[:9]}"


def cmd_new(args) -> int:
    root = pathlib.Path(args.root).resolve()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_id = f"{stamp}-{slug(args.ref)}"
    base_note = ""
    if git(root, "rev-parse", "-q", "--verify", "HEAD").returncode == 0:
        base = base_branch(root, args.base_branch)
        behind, base_note = base_behind(root, base)
        if behind:
            base_note = f"HEAD is {behind} commit(s) behind origin/{base}"
            if not args.stay and not args.allow_stale_base:
                print(f"refused: {base_note}. A run planned on an old base is planned again later. Update {base} "
                      f"first (git pull --ff-only), or, when the owner wants this base, pass "
                      f"--allow-stale-base \"<their words>\".", file=sys.stderr)
                return 3
            if args.allow_stale_base:
                base_note += f" (allowed: {args.allow_stale_base})"
        if base_note:
            print(f"note: {base_note}")
    if args.worktree:
        root, meta, branch_note = run_worktree(root, run_id, args.branch, args.base_branch)
    run = root / HOME / "runs" / "active" / run_id
    if run.exists():
        print(f"{run} already exists", file=sys.stderr)
        return 2
    if not args.worktree:
        meta, branch_note = working_branch(root, run_id, args.branch, args.stay, args.base_branch)
    for sub in ("work-packages", "reports", "runner"):
        (run / sub).mkdir(parents=True, exist_ok=False)
    front = "\n".join([f"source: {args.source}", f"run: {run_id}", *meta])
    (run / "input.md").write_text(f"---\n{front}\n---\n\n{args.ref}\n", encoding="utf-8", newline="\n")
    (run / "findings.jsonl").write_text("", encoding="utf-8")
    (run / ".gitignore").write_text(RUN_GITIGNORE, encoding="utf-8", newline="\n")
    (run / "review-requests.md").write_text(REVIEW_REQUESTS, encoding="utf-8", newline="\n")
    (run / "ledger.md").write_text(LEDGER_HEADER, encoding="utf-8", newline="\n")
    append(run, "run", "started", f"source={args.source}; {branch_note}" + (f"; {base_note}" if base_note else ""))
    print(run)
    return 0


def append(run: pathlib.Path, stage: str, status: str, note: str) -> None:
    note = note.replace("|", "/").replace("\n", " ").strip()
    with open(run / "ledger.md", "a", encoding="utf-8", newline="\n") as f:
        f.write(f"| {now()} | {stage} | {status} | {note} |\n")


def cmd_log(args) -> int:
    run = pathlib.Path(args.run)
    if not (run / "ledger.md").exists():
        print(f"no ledger in {run}", file=sys.stderr)
        return 2
    if args.status not in STATUSES:
        print(f"status must be one of {', '.join(STATUSES)}", file=sys.stderr)
        return 2
    append(run, args.stage, args.status, args.note)
    return 0


def cmd_status(args) -> int:
    run = pathlib.Path(args.run)
    rows = [l for l in (run / "ledger.md").read_text(encoding="utf-8").splitlines() if l.startswith("| 20")]
    for line in rows[-args.lines:]:
        print(line)
    return 0


PACKAGE_STATUSES = ("planned", "building", "done", "deferred")
FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)


def read_packages(run: pathlib.Path) -> list:
    """Work packages in plan order: id, file stem, segment, title (the heading after the id), status."""
    out = []
    for f in sorted((run / "work-packages").glob("WP-*.md")):
        text = f.read_text(encoding="utf-8")
        fm = FRONTMATTER.match(text)
        meta = dict(re.findall(r"^(\w[\w-]*):\s*(.*?)\s*$", fm.group(1), re.M)) if fm else {}
        pid = meta.get("id") or re.match(r"(WP-\d+)", f.stem).group(1)
        heading = re.search(r"^#\s+(.+)$", text, re.M)
        title = heading.group(1).strip() if heading else f.stem
        title = re.sub(r"^" + re.escape(pid) + r"\s*[—–-]\s*", "", title)
        status = meta.get("status", "planned")
        out.append({"id": pid, "stem": f.stem, "segment": meta.get("segment", ""), "title": title,
                    "status": status if status in PACKAGE_STATUSES else "planned"})
    return out


MAKERS = ("implementer", "iac-implementer", "e2e-implementer")
PASSING = ("pass", "corrected")


def package_done_problems(run: pathlib.Path, wp: str) -> list:
    """What a package still lacks before it may be `done`: the Build Coordinator's Execute steps, as files."""
    reports = run / "reports"

    def meta(name):
        f = reports / name
        return report_meta(f.read_text(encoding="utf-8")) if f.exists() else None

    problems = []
    maker = next((m for m in MAKERS if (reports / f"{wp}.{m}.md").exists()), None)
    if not maker and (reports / f"{wp}.tester.md").exists():
        maker = "tester"  # a tests-only package: the tester is its maker
    if not maker:
        return [f"no maker report (reports/{wp}.implementer.md, .iac-implementer.md, .e2e-implementer.md, or "
                f".tester.md for a tests-only package)"]
    chain = [maker] + (["tester"] if maker == "implementer" else [])
    cited = []
    for agent in chain:
        m = meta(f"{wp}.{agent}.md")
        if m is None:
            problems.append(f"no {agent} report (reports/{wp}.{agent}.md): the {agent} is its own dispatch")
            continue
        if "model" not in m:
            problems.append(f"reports/{wp}.{agent}.md is not stamped (run.py stamp)")
        v = meta(f"{wp}.validator.{agent}.md")
        if v is None:
            problems.append(f"no Validator report on the {agent} (reports/{wp}.validator.{agent}.md)")
        elif ((v.get("result") or "").split() or [""])[0] not in PASSING:
            problems.append(f"the Validator on the {agent} says {v.get('result')} (needs pass or corrected)")
        cited += re.findall(r"runner/([\w.-]+\.json)", (reports / f"{wp}.{agent}.md").read_text(encoding="utf-8"))
    if maker == "implementer":  # a tests-only package's tester is its maker: never compare it with itself
        a, b = meta(f"{wp}.{maker}.md") or {}, meta(f"{wp}.tester.md") or {}
        if a.get("dispatch") and a.get("dispatch") == b.get("dispatch"):
            problems.append(f"the {maker} and the tester share dispatch {a.get('dispatch')}: the tester is a separate "
                            f"dispatch (run.py dispatch --role tester)")
    passed = []
    for name in dict.fromkeys(cited):
        f = run / "runner" / name
        try:
            if json.loads(f.read_text(encoding="utf-8")).get("result") == "pass":
                passed.append(name)
        except (OSError, ValueError):
            pass
    if not passed:
        problems.append("no passing Runner summary (runner/<id>.json) cited by the maker or tester report: the done "
                        "check runs through runner.py")
    return problems


def section(text: str, heading: str) -> str:
    m = re.search(r"^##\s+" + heading + r"[^\n]*\n(.*?)(?=^##\s|\Z)", text, re.M | re.S)
    return re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S).strip() if m else ""


ROLE_WORDS = {"implementer": ("tester",), "iac-implementer": ("tester",), "e2e-implementer": ("tester",),
              "tester": ("implementer",), "validator": ()}
# A note may mention the other role ("the tester runs separately"); a reminder (never a refusal: the done gate
# is what enforces separate dispatches) is printed and logged only when a clause hands that role's work to this
# agent: take the role on ("act as the tester", "skip the tester"), or do its work ("also implement
# the Tester criteria", "write the tests the tester would"), not negated ("don't write the tester's tests").
_WORK = r"(?:criteria|criterion|work|tests?|steps?|role|part|checks?|cases?|duties|job|tasks?|acceptance)"
_DO = (r"\b(?:implement|write|writing|do|doing|cover|handle|run|complete|finish|own|include|add|fold|satisfy|meet|"
       r"address|fulfil+|take|pick up)\b")
_NOT = re.compile(r"\b(?:don'?t|do not|never|not|no need to|leave|leaving|left|without having to)\b", re.I)


def reassigns(note: str, role: str) -> str:
    """The clause of `note` that gives `role`'s work to the dispatched agent, or ''."""
    r = rf"{role}s?"
    take_on = re.compile(rf"\b(?:(?:act|acting|serve|serving|double|doubling|also) as|play(?:ing)?|(?:also )?be|"
                         rf"become|you(?:'re| are)(?: also)?|take (?:on|over)|stand(?:ing)? in for|"
                         rf"cover(?:ing)? for|instead of|in place of|skip(?:ping)?|without|no(?: separate)?)"
                         rf"\s+(?:the\s+|a\s+|an\s+)?{r}\b(?!['’])", re.I)
    their_work = re.compile(rf"\b{role}(?:'s|s'|s)?\s+{_WORK}\b|\b{_WORK}\s+(?:that\s+|which\s+)?(?:the\s+|a\s+)?{r}"
                            rf"\s+(?:would|will|should|usually|normally|would normally)\b", re.I)
    for clause in re.split(r"[.;:!?\n]+|,\s*(?:but|and then|then)\b", note):
        if take_on.search(clause):
            return clause.strip()
        work = their_work.search(clause)
        if not work:
            continue
        verb = None
        for verb in re.finditer(_DO, clause[:work.start()], re.I):
            pass
        if verb and not _NOT.search(clause[:verb.start()]):
            return clause.strip()
    return ""


MAX_REWORK = 2  # rework rounds per package and role before the owner decides
DISPATCH_TIME = re.compile(r"-(\d{8})-(\d{6})-\d+$")


def capped(run: pathlib.Path, args) -> bool:
    """Whether this maker or tester dispatch would be past the rework cap."""
    if args.role == "validator":
        return False
    return len([f for f in (run / "dispatch").glob(f"{args.wp}-{args.role}-*.md")
                if DISPATCH_TIME.search(f.stem)]) > MAX_REWORK


def names_package(reason: str, wp: str) -> bool:
    return bool(re.search(rf"(?<![\w-]){re.escape(wp)}(?![\d])", reason or ""))


def checkout_root(run: pathlib.Path, worktree):
    root = pathlib.Path(worktree) if worktree else run
    top = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return pathlib.Path(top.stdout.strip()) if top.returncode == 0 else None


def checkout_head(run: pathlib.Path, worktree) -> str:
    root = checkout_root(run, worktree)
    if root is None:
        return ""
    head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True)
    return head.stdout.strip() if head.returncode == 0 else ""


def run_record_only_since(run: pathlib.Path, worktree, head: str):
    """True when no file outside the run record (.fyzxsflow/) changed in the checkout since commit `head`,
    committed or not; False when one did; None when git can't tell (then nothing is refused)."""
    root = checkout_root(run, worktree)
    if root is None or not head:
        return None
    diff = subprocess.run(["git", "-C", str(root), "diff", "--name-only", head, "--"], capture_output=True, text=True)
    new = subprocess.run(["git", "-C", str(root), "ls-files", "--others", "--exclude-standard"],
                         capture_output=True, text=True)
    if diff.returncode or new.returncode:
        return None
    paths = diff.stdout.splitlines() + new.stdout.splitlines()
    return not [p for p in paths if p.strip() and not p.strip().startswith(f"{HOME}/")]


def revalidation_refusal(run: pathlib.Path, args) -> list:
    """A Validator again on a step whose last Validator passed it, when only the run record changed since: a
    corrected report, a citation, a note. The Build Coordinator reads that diff itself."""
    earlier = sorted(f for f in (run / "dispatch").glob(f"{args.wp}-validator-{args.target}-*.md")
                     if DISPATCH_TIME.search(f.stem))
    if not earlier:
        return []
    report = run / "reports" / f"{args.wp}.validator.{args.target}.md"
    verdict = report_meta(report.read_text(encoding="utf-8")).get("result", "") if report.exists() else ""
    if (verdict.split() or [""])[0] not in PASSING:
        return []  # a fail (or no verdict yet) is re-checked whatever changed
    head = re.search(r"^- \*\*Checked at:\*\* `([0-9a-f]{7,40})`", earlier[-1].read_text(encoding="utf-8"), re.M)
    if not head or not run_record_only_since(run, args.worktree, head.group(1)):
        return []  # a dispatch from before 0.7.3 records no commit: never refused
    return [f"only the run record ({HOME}/) changed since the last Validator on the {args.target} "
            f"({earlier[-1].stem}, {verdict}): a report, a citation or a note needs no re-validation. The Build "
            "Coordinator reads that diff itself and goes on. A Validator runs again when product or test files changed"]


def dispatch_refusal(run: pathlib.Path, args) -> list:
    """Why this dispatch shouldn't start: a step already reworked MAX_REWORK times, a Validator again when only the
    run record changed, or a Validator on a report a script can see is malformed. --reason overrides each, and is
    logged; past the cap only a reason that names the package does."""
    if args.role != "validator":
        if capped(run, args):
            n = len([f for f in (run / "dispatch").glob(f"{args.wp}-{args.role}-*.md") if DISPATCH_TIME.search(f.stem)])
            return [f"{args.wp} has had its {args.role} dispatched {n} times ({n - 1} rework rounds; the cap is "
                    f"{MAX_REWORK}). Stop the package and gate to the owner with what is still open. Only the owner's "
                    f"words naming {args.wp} lift the cap; a general instruction (\"use your recommendations\", "
                    "\"keep going\") does not"]
        return []
    again = revalidation_refusal(run, args)
    if again:
        return again
    report = run / "reports" / f"{args.wp}.{args.target}.md"
    if not report.exists() or report_meta(report.read_text(encoding="utf-8")).get("author") == "owner":
        return []
    import checks  # noqa: E402  (same engine folder)
    problems = checks.form_problems(report, args.target)
    return problems and [f"reports/{report.name} isn't ready for a Validator. Send it back to the {args.target} "
                         f"(continue the same agent when it has just returned), never fix it yourself:", *problems]


def cmd_dispatch(args) -> int:
    """One file per dispatch, written by the engine from the package, so a dispatch prompt never re-states (or
    re-draws) a role: the agent reads its own agent file and this, nothing hand-written."""
    run = pathlib.Path(args.run)
    match = [p for p in read_packages(run) if p["id"] == args.wp]
    if not match:
        print(f"unknown package {args.wp}", file=sys.stderr)
        return 2
    if (args.role == "validator") != bool(args.target):
        print("--target names the agent a validator checks, and only a validator", file=sys.stderr)
        return 2
    refusal = dispatch_refusal(run, args)
    past_cap = bool(refusal) and capped(run, args)
    if refusal and (not args.reason.strip() or (past_cap and not names_package(args.reason, args.wp))):
        print(f"refused: {refusal[0]}", file=sys.stderr)
        for problem in refusal[1:]:
            print(f"  - {problem}", file=sys.stderr)
        if past_cap:
            print(f"To dispatch anyway: --reason with the owner's words, which must name {args.wp}; it is logged.",
                  file=sys.stderr)
        else:
            print("To dispatch anyway (the owner said so, or this isn't rework): --reason \"<why>\"; it is logged.",
                  file=sys.stderr)
        return 3
    handoffs = [(other, clause) for other in ROLE_WORDS[args.role] if (clause := reassigns(args.note, other))]
    wp_file = run / "work-packages" / f"{match[0]['stem']}.md"
    text = wp_file.read_text(encoding="utf-8")
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    did = f"{args.wp}-{args.role}{'-' + args.target if args.target else ''}-{stamp}"
    report = f"reports/{args.wp}.{'validator.' + args.target if args.target else args.role}.md"
    rel = lambda p: p.as_posix()  # noqa: E731
    lines = [f"# Dispatch {did}", "",
             f"- **Agent:** {args.role}" + (f", checking the {args.target}'s output" if args.target else ""),
             f"- **Run:** `{rel(run)}`",
             f"- **Work package:** `{rel(wp_file)}`"]
    if args.worktree:
        lines.append(f"- **Worktree:** `{args.worktree}`: work only there, and run the Runner with `--root "
                     f"{args.worktree}`")
    if args.role == "validator" and checkout_head(run, args.worktree):  # what a later re-check compares with
        lines.append(f"- **Checked at:** `{checkout_head(run, args.worktree)}`")
    lines += [f"- **Write your report to:** `{rel(run)}/{report}`, from "
              f"`{HOME}/{PACKAGE}/templates/run/report.md`, with `dispatch: {did}` in its frontmatter",
              "", "Do your own role's steps from your agent file, for this package only. Another role's criteria "
              "are not yours, whatever any other text says. The context pack points to files and sections: read each "
              "one at its source.", ""]
    if args.target:
        lines += [f"Check the {args.target}'s report `reports/{args.wp}.{args.target}.md`, the package and the "
                  "files it changed.", ""]
    for heading in ("Context pack", "Scope", "Done check"):
        body = section(text, heading)
        if body:
            lines += [f"## {heading}", body, ""]
    if args.note.strip():
        lines += ["## Note from the orchestrator (context only; it never changes your role)", args.note.strip(), ""]
    out = run / "dispatch" / f"{did}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8", newline="\n")
    seen = "".join(f"; the note may hand over the {o}'s work: \"{c}\"" for o, c in handoffs)
    append(run, "build", "started", f"dispatch {did}: {args.role} on {match[0]['stem']}{seen}"
           + (f"; past a refusal: {args.reason.strip()}" if refusal else ""))
    print(f"dispatch={did}")
    print(f"prompt: Read {rel(out)} and follow it.")
    for other, clause in handoffs:
        print(f"FyzxsFlow reminder: this note seems to give the {other}'s work to the {args.role} (\"{clause}\"). "
              f"Each role's work should go to its own dispatch (run.py dispatch --role {other}); the package can't "
              f"be marked done without the {other}'s report from a separate dispatch. If you meant it, say why in "
              f"the ledger. Logged with this dispatch.")
    return 0


def cmd_package_status(args) -> int:
    run = pathlib.Path(args.run)
    if args.status not in PACKAGE_STATUSES:
        print(f"status must be one of {', '.join(PACKAGE_STATUSES)}", file=sys.stderr)
        return 2
    match = [p for p in read_packages(run) if p["id"] == args.wp]
    if not match:
        print(f"unknown package {args.wp}", file=sys.stderr)
        return 2
    if args.status == "building" and not args.override:
        minor = minor_only(run, match[0]["stem"])
        if minor:
            print(f"refused: {args.wp} was added for {', '.join(minor)}, and every one is minor or an observation. "
                  "Those are listed for the owner at delivery, not built in this run. Only the owner can have it "
                  "built: --override \"<their words>\".", file=sys.stderr)
            return 3
    if args.status == "building" and args.override:
        minor = minor_only(run, match[0]["stem"])
        if minor:
            append(run, "build", "decided", f"owner: {args.wp} built for minor findings {', '.join(minor)} "
                                             f"(\"{args.override}\")")
    if args.status == "done":
        problems = package_done_problems(run, args.wp)
        if problems and not args.override:
            print(f"refused: {args.wp} isn't done yet:", file=sys.stderr)
            for problem in problems:
                print(f"  - {problem}", file=sys.stderr)
            print("Run the missing steps (build-coordinator.agent.md, Execute mode). Only the owner can accept it as "
                  "it is: --override \"<their words>\".", file=sys.stderr)
            return 3
        if problems:
            append(run, "build", "decided", f"owner: {args.wp} done without {'; '.join(problems)} "
                                             f"(\"{args.override}\")")
    f = run / "work-packages" / f"{match[0]['stem']}.md"
    text = f.read_bytes().decode("utf-8")
    fm = re.match(r"\A---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    if not fm:
        print(f"{f.name} has no frontmatter", file=sys.stderr)
        return 2
    body = fm.group(1)
    new, n = re.subn(r"^(status:[ \t]*)[^\r\n]*", lambda m: m.group(1) + args.status, body, count=1, flags=re.M)
    if not n:
        eol = "\r\n" if "\r\n" in text else "\n"
        new = re.sub(r"^(id:[^\r\n]*)", lambda m: m.group(1) + eol + f"status: {args.status}", body, count=1, flags=re.M)
        if new == body:
            new = body + eol + f"status: {args.status}"
    if new != body:
        f.write_bytes((text[:fm.start(1)] + new + text[fm.end(1):]).encode("utf-8"))
    print(f"{args.wp}: {args.status}")
    return 0


def minor_only(run: pathlib.Path, stem: str) -> list:
    """The finding ids a package names in its `findings:` frontmatter (a package added for findings), when every one
    is minor or an observation; else []."""
    text = (run / "work-packages" / f"{stem}.md").read_text(encoding="utf-8")
    fm = FRONTMATTER.match(text)
    line = re.search(r"^findings:[ \t]*(.*)$", fm.group(1), re.M) if fm else None
    ids = re.findall(r"\bF-\d+\b", line.group(1)) if line else []
    if not ids:
        return []
    severity = {}
    path = run / "findings.jsonl"
    for raw in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        try:
            f = json.loads(raw)
        except ValueError:
            continue
        severity[f.get("id")] = str(f.get("severity", "")).lower()
    if all(severity.get(i) in ("minor", "observation") for i in ids):
        return ids
    return []


def cmd_packages(args) -> int:
    run = pathlib.Path(args.run)
    packages = read_packages(run)
    if not packages:
        print(f"no work packages in {run / 'work-packages'}", file=sys.stderr)
        return 2
    if not args.current:
        for i, p in enumerate(packages, start=1):
            print(f"{i}/{len(packages)} {p['id']:6} {p['status']:8} {p['title']}")
        return 0
    ids = [p["id"] for p in packages]
    if args.current not in ids:
        print(f"unknown package {args.current}; packages: {', '.join(ids)}", file=sys.stderr)
        return 2
    i = ids.index(args.current)
    cur = packages[i]
    done = [p["id"] for p in packages if p["status"] == "done"]
    later = [p for p in packages[i + 1:] if p["status"] not in ("done", "deferred")]
    if args.agent:
        print(f"review_file=reviews/{cur['stem']}.{args.agent}.md")
    print(f"where=Package {i + 1} of {len(packages)} ({cur['id']}): {cur['title']}")
    print(f"done={', '.join(done) or 'none yet'}")
    print("next_package=" + (f"{later[0]['id']}: {later[0]['title']}" if later else "none (last package)"))
    return 0


MODEL_KEYS = ("tier", "model", "model_reported", "escalated")


def set_frontmatter(text: str, values: dict) -> str:
    """Set keys in a report's frontmatter, replacing existing lines and appending missing ones."""
    m = FRONTMATTER.match(text)
    lines = m.group(1).splitlines() if m else []
    body = text[m.end():] if m else text
    for key, value in values.items():
        new = f"{key}: {value}"
        for i, line in enumerate(lines):
            if re.match(r"^" + re.escape(key) + r":", line):
                lines[i] = new
                break
        else:
            lines.append(new)
    return "---\n" + "\n".join(lines) + "\n---\n" + ("" if m else "\n") + body


def report_meta(text: str) -> dict:
    m = FRONTMATTER.match(text)
    if not m:
        return {}
    return {k: re.sub(r"\s+#.*$", "", v).strip() for k, v in re.findall(r"^(\w[\w-]*):\s*(.*?)\s*$", m.group(1), re.M)}


def cmd_stamp(args) -> int:
    """Record which tier and model the Orchestrator dispatched an agent on, in its report's frontmatter."""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import models  # same folder: engine/ in the source repo, .fyzxsflow/package/engine/ when installed
    report = pathlib.Path(args.report)
    if not report.exists():
        print(f"no report {report}", file=sys.stderr)
        return 2
    root = repo_root(report.parent)
    agent_file = root / HOME / PACKAGE / "agents" / f"{args.agent}.agent.md"
    declared = models.tier_of(agent_file.read_text(encoding="utf-8")) if agent_file.exists() else "standard"
    if args.down:
        low = models.shadow(declared, models.model_map(root, args.host))
        used, model = low if low else (declared, "")
    else:
        used, model, _ = models.resolve(declared, models.model_map(root, args.host), args.up)
    if args.model:  # an owner override for this run
        model = args.model
    text = report.read_text(encoding="utf-8")
    values = {"tier": used, "model": f"{args.host}:{model or 'inherit'}",
              "escalated": f"from {declared}" if used != declared and not args.down else "no"}
    if report_meta(text).get("author") == "owner":
        # The owner wrote this step themselves (preceptee mode): no agent, tier or model did the work.
        values = {"tier": "none", "model": "owner", "escalated": "no", "model_reported": "owner"}
    if args.down:
        values["escalated"] = f"no (shadow, one below {declared})"
    if args.model:
        values["model"] += " (owner override)"
    if "model_reported" not in report_meta(text) and "model_reported" not in values:
        # The agent should say which model it ran as, but needn't: with no model configured the host picks one,
        # and an agent may not know. Recorded as unknown, never a reason to send the work back.
        values["model_reported"] = "unknown"
        print(f"note: {report.name} doesn't say which model did the work; model_reported: unknown")
    report.write_text(set_frontmatter(text, values), encoding="utf-8", newline="\n")
    print(f"stamped {report.name}: tier={values['tier']} model={values['model']} escalated={values['escalated']}")
    for problem in criteria_row_problems(report.read_text(encoding="utf-8")):
        print(f"warning: {report.name}: {problem}")
    run = run_of(report)
    import checks  # noqa: E402  (same engine folder)
    cite_root = repo_root(run) if run is not None and HOME in run.resolve().parts else pathlib.Path.cwd()
    for problem in checks.citation_problems(report, cite_root):
        print(f"warning: {report.name}: citation {problem}")
    for problem in checks.report_problems(report, args.agent):
        print(f"warning: {report.name}: {problem}")
    if run is not None and not args.no_checkpoint:
        # The agent's output is committed the moment it returns, so nothing it wrote can later be taken for an owner edit.
        print(f"checkpoint: {checkpoint(run, f'{args.agent} output')}")
    return 0


def run_of(path: pathlib.Path):
    for parent in path.resolve().parents:
        if (parent / "ledger.md").exists():
            return parent
    return None


CRITERIA_HEADER = re.compile(r"^\|\s*Criterion\s*\|", re.I)
CRITERION_ID = re.compile(r"^(AC-\d+|WP-\d+\.\d+)$")


def criteria_row_problems(text: str) -> list:
    """Rows of a report's criteria table whose first cell is not a bare AC-n / WP-nn.n id (ac_trace can't read them)."""
    problems, in_table = [], False
    for n, line in enumerate(text.splitlines(), start=1):
        if CRITERIA_HEADER.match(line):
            in_table = True
            continue
        if in_table:
            if not line.startswith("|"):
                in_table = False
                continue
            first = line.strip().strip("|").split("|")[0].strip().strip("*`")
            if set(first) <= set("-: "):
                continue  # the separator row
            if not CRITERION_ID.match(first):
                problems.append(f"line {n}: criteria row starts with '{first[:40]}', not a bare AC-n or WP-nn.n id")
    return problems


def cmd_models(args) -> int:
    """Every report in the run with the model it was done on: the table a human reads to tune tiers."""
    run = pathlib.Path(args.run)
    rows = []
    for f in sorted((run / "reports").rglob("*.md")):
        meta = report_meta(f.read_text(encoding="utf-8"))
        rows.append((f.relative_to(run / "reports").as_posix(), meta.get("agent", "?"), meta.get("tier", "?"),
                     meta.get("model", "not stamped"), meta.get("model_reported", "?"), meta.get("escalated", "?"),
                     meta.get("result", "?")))
    if not rows:
        print(f"no reports in {run / 'reports'}", file=sys.stderr)
        return 2
    print("| report | agent | tier | model (dispatched) | model (reported) | escalated | result |")
    print("|---|---|---|---|---|---|---|")
    for r in rows:
        print("| " + " | ".join(r) + " |")
    return 0


def repo_root(run: pathlib.Path) -> pathlib.Path:
    """The folder that contains .fyzxsflow/, wherever the run sits (runs/active|completed|abandoned/<id>)."""
    for parent in run.resolve().parents:
        if parent.name == HOME:
            return parent.parent
    raise SystemExit(f"{run} is not inside a .fyzxsflow/ folder")


def close_lanes(run: pathlib.Path):
    """Removes the run's merged lanes (worktree and branch); a lane whose work isn't merged is kept and named."""
    import lanes as lanesmod
    try:
        if not lanesmod.load(lanesmod.repo_root(run), run):
            return
        lanesmod.cmd_close(argparse.Namespace(run=str(run), group=None, force=False))
    except (SystemExit, OSError, ValueError) as e:
        print(f"lanes not closed: {e}", file=sys.stderr)


def write_backlog(root: pathlib.Path) -> str:
    """Rewrite .fyzxsflow/backlog.md (findings.py backlog): the open non-major findings of every run, for the owner
    to read when they choose. Never blocks anything."""
    import findings as findingsmod  # noqa: E402  (same folder)
    text, count = findingsmod.backlog_text(root)
    (root / HOME / "backlog.md").write_text(text, encoding="utf-8", newline="\n")
    return f"backlog: {count} open finding(s) left for the owner in {HOME}/backlog.md"


def cmd_close(args) -> int:
    run = pathlib.Path(args.run).resolve()
    if run.parent.name != "active":
        print(f"only active runs can be closed; {run} is in '{run.parent.name}'", file=sys.stderr)
        return 2
    root = repo_root(run)
    dest = run.parent.parent / args.outcome / run.name
    if dest.exists():
        print(f"{dest} already exists", file=sys.stderr)
        return 2
    note = f"{args.outcome}: {args.note}" if args.note else args.outcome
    if args.outcome == "completed":
        import review as reviewmod
        pauses = reviewmod.open_pauses(run)
        if pauses and not args.override:
            print(f"refused: {len(pauses)} review(s) still wait for the owner: "
                  + "; ".join(f"{p.get('agent')} on {p.get('target') or p.get('stage') or '?'}" for p in pauses)
                  + ". Ask the owner about each and record the reply (review.py decide), then close again; or, when "
                  "the owner says to close anyway: --override \"<their words>\"", file=sys.stderr)
            return 3
        if pauses:
            append(run, "run", "decided", f"closed with {len(pauses)} open review(s) by the owner's word "
                                          f"(\"{args.override}\")")
    if git(root, "rev-parse", "--git-dir").returncode == 0:
        close_lanes(run)
    if runs_mode(root) == "local" or git(root, "rev-parse", "--git-dir").returncode != 0:
        append(run, "run", "done" if args.outcome == "completed" else "failed", note)
        dest.parent.mkdir(parents=True, exist_ok=True)
        run.rename(dest)
        print(dest)
        print(write_backlog(root))
        return 0
    checkpoint(run, "before close")  # anything pending is recorded at its active path first
    dest.parent.mkdir(parents=True, exist_ok=True)
    src_rel, dest_rel = (p.relative_to(root).as_posix() for p in (run, dest))
    mv = git(root, "mv", src_rel, dest_rel)
    if mv.returncode != 0:  # never committed (e.g. checkpoint had nothing to add): move on disk
        run.rename(dest)
    append(dest, "run", "done" if args.outcome == "completed" else "failed", note)
    git(root, "add", "--", dest_rel)
    print(write_backlog(root))
    backlog = f"{HOME}/backlog.md"
    git(root, "add", "--", backlog)
    commit = git(root, "commit", "-q", "-m", f"fyzxsflow({run.name}): {args.outcome}", "--", src_rel, dest_rel, backlog)
    if commit.returncode != 0:
        raise SystemExit(f"git commit failed: {commit.stderr.strip() or commit.stdout.strip()}")
    print(dest)
    return 0


def latest(folder: pathlib.Path, prefix: str):
    files = sorted(folder.glob(f"{prefix}-*.json")) if folder.is_dir() else []
    files = [f for f in files if f.name[len(prefix) + 1:len(prefix) + 2].isdigit()]
    return files[-1] if files else None


PRODUCT = (".", f":(exclude){HOME}", ":(exclude).claude", ":(exclude).github")
BLOCKING_KINDS = ("instance", "flag", "replan", "scope-request")


def staleness(root: pathlib.Path, data: dict):
    """Why a Runner summary no longer covers the product, or None while it does."""
    if data.get("dirty"):
        return "it ran with uncommitted product changes"
    commit = data.get("commit")
    if not commit or git(root, "rev-parse", "--git-dir").returncode != 0:
        return None
    if git(root, "diff", "--quiet", commit, "HEAD", "--", *PRODUCT).returncode != 0:
        return f"product files changed since the commit it tested ({commit[:9]})"
    return None


E2E_STATUS = re.compile(r"^Status:\s*`?(not-set-up|setup-needed|blocked|ready)`?", re.M | re.I)
E2E_MODES = ("e2e-airplane", "e2e-connected")


def e2e_status(root: pathlib.Path) -> str:
    """The project's end-to-end readiness from .fyzxsflow/e2e.md; no file or no Status line means not-set-up."""
    path = root / HOME / "e2e.md"
    m = E2E_STATUS.search(path.read_text(encoding="utf-8")) if path.exists() else None
    return m.group(1).lower() if m else "not-set-up"


def runner_row(root: pathlib.Path, run: pathlib.Path, mode: str, rows: list, required: bool = True,
               airplane: bool = False):
    f = latest(run / "runner", mode)
    if f is None:
        if required:
            rows.append((mode, "missing", False, f"no {mode} run in runner/"))
        return
    data = json.loads(f.read_text(encoding="utf-8"))
    failed = [s["name"] for s in data.get("steps", []) if not s.get("passed", s.get("exit") == 0)]
    detail = f"{f.name}" + (f"; failed: {', '.join(failed)}" if failed else "")
    detail += f"; skipped: {', '.join(data['skipped'])}" if data.get("skipped") else ""
    stale = staleness(root, data) if data.get("result") == "pass" else None
    if data.get("network"):
        detail += f"; network: {data['network']}"
    if stale:
        rows.append((mode, "stale", False, f"{detail}; {stale}: run it again"))
    elif airplane and data.get("result") == "pass" and data.get("network") != "airplane":
        rows.append((mode, "unchecked", False, f"{detail}; the mode is airplane but this run had no airplane check: "
                                               "run it again"))
    else:
        rows.append((mode, data.get("result", "?"), data.get("result") == "pass", detail))


def run_source(run: pathlib.Path) -> str:
    path = run / "input.md"
    return report_meta(path.read_text(encoding="utf-8")).get("source", "") if path.exists() else ""


def cmd_ship_check(args) -> int:
    """Whether the run may say "Ready to push": every sign-off check passed, or the owner accepted its failure."""
    run = pathlib.Path(args.run)
    root = repo_root(run)
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import findings as fmod  # noqa: E402
    import steps as smod  # noqa: E402
    found = fmod.load(run)
    accepted = {f["target"][len("ship:"):]: f["id"] for f in found
                if f.get("kind") == "owner-decision" and f.get("fixed") and str(f.get("target", "")).startswith("ship:")}
    st = smod.state(root, run)
    config_path = root / HOME / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
    rows = []  # (check, status, ok, detail)
    modes = config.get("modes") or {}

    def airplane(mode):
        return (modes.get(mode) or {}).get("network") == "airplane"

    runner_row(root, run, "ci", rows, airplane=airplane("ci"))
    if st["http-proofs"][0] and not (modes.get("http") or {}).get("not_applicable"):
        # Required once proof files were written; otherwise only checked if one ran.
        runner_row(root, run, "http", rows, required=(run / "reports" / "prove.http-generator.md").exists(),
                   airplane=airplane("http"))

    if not st["e2e"][0]:
        rows.append(("e2e", "off", True, "opt-in step not switched on" if st["e2e"][1] == "default"
                     else f"step switched off ({st['e2e'][1]})"))
    else:
        status = e2e_status(root)
        configured = [m for m in E2E_MODES if m in modes and not modes[m].get("not_applicable")]
        if status != "ready":
            # The owner's rule: warn until the project's end-to-end setup is ready, block from then on.
            rows.append(("e2e", "not ready", True, f".fyzxsflow/e2e.md status {status}: this change is not proven "
                                                   "end to end; the PR description must say so"))
        elif not configured:
            rows.append(("e2e", "no modes", False, ".fyzxsflow/e2e.md says ready but config.json has no e2e-airplane "
                                                   "or e2e-connected mode"))
        else:
            for m in configured:
                runner_row(root, run, m, rows, airplane=airplane(m) or m == "e2e-airplane")

    extreme_mode = modes.get("extreme") or {}
    if not st["extreme"][0]:
        rows.append(("extreme", "off", True, f"step switched off ({st['extreme'][1]})"))
    elif extreme_mode.get("not_applicable"):
        rows.append(("extreme", "n/a", True, extreme_mode["not_applicable"]))
    else:
        runner_row(root, run, "extreme", rows)

    for stage in ("extreme", "pre-pr"):
        check = f"gates:{stage}"
        if not st["gates"][0]:
            rows.append((check, "off", True, f"step switched off ({st['gates'][1]})"))
            continue
        f = latest(run / "gates", stage)
        if f is None:
            rows.append((check, "missing", False, f"gates.py --stage {stage} was not run"))
            continue
        data = json.loads(f.read_text(encoding="utf-8"))
        result = data.get("result", "?")
        detail = f.name
        if result == "empty" and data.get("declared_for_stage"):
            detail += f"; declared but not selected: {', '.join(data['declared_for_stage'])}"
            rows.append((check, "empty", False, detail))
        else:
            failed = [g["gate"] for g in data.get("gates", []) if not g.get("passed")]
            rows.append((check, result, result in ("pass", "empty"), detail + (f"; failed: {', '.join(failed)}" if failed else "")))

    if st.get("precept", (False,))[0]:
        # Preceptee mode: the preceptee explained every changed file, and no seeded flaw reached the repo.
        # The record is the preceptee's, outside the repo: these rows show only pass/fail and file names.
        import preceptee  # noqa: E402
        ok, detail = preceptee.explained(run)
        rows.append(("precept:explain", "pass" if ok else "missing", ok, detail))
        leaks = preceptee.seed_leaks(run)
        rows.append(("precept:seeds", "leaked" if leaks else "clean", not leaks,
                     f"{len(leaks)} seeded line(s) in the repo: run preceptee.py seed-check" if leaks else ""))

    if git(root, "rev-parse", "--git-dir").returncode == 0:
        import lanes as lmod  # noqa: E402
        lanes_data = lmod.load(root, run)
        if lanes_data:
            # PR groups: every group's PR (or local merge) must have reached the run branch before the roll-up ships.
            pending = [f"{g} ({lane['state']})" for g, lane in lanes_data.items()
                       if lane["state"] not in lmod.DONE_STATES + ("abandoned",)]
            rows.append(("group-prs", "open" if pending else "completed", not pending,
                         ("not yet completed into the run branch: " + ", ".join(pending)) if pending
                         else f"{len(lanes_data)} group(s) completed"))

    trace = subprocess.run([sys.executable, "-I", str(pathlib.Path(__file__).resolve().parent / "ac_trace.py"),
                            "--run", str(run), "--require-evidence"], capture_output=True, text=True)
    last = (trace.stdout.strip().splitlines() or ["(no output)"])[-1]
    rows.append(("criteria", "pass" if trace.returncode == 0 else "fail", trace.returncode == 0, last))

    failed_validations = [r.name for r in sorted((run / "reports").glob("*.validator.*.md"))
                          if report_meta(r.read_text(encoding="utf-8")).get("result", "").lower() == "fail"]
    rows.append(("validators", "fail" if failed_validations else "pass", not failed_validations,
                 ", ".join(failed_validations)))

    open_majors = [f["id"] for f in found if f.get("severity") == "major" and not f.get("fixed")
                   and f.get("kind") in BLOCKING_KINDS and not str(f.get("target", "")).startswith("ship:")]
    rows.append(("majors", "open" if open_majors else "none open", not open_majors, ", ".join(open_majors)))

    if git(root, "rev-parse", "--git-dir").returncode == 0:
        dirty = git(root, "status", "--porcelain", "--untracked-files=all", "--", *PRODUCT).stdout.split("\n")
        dirty = [l[3:] for l in dirty if l.strip()]
        rows.append(("tree", "dirty" if dirty else "clean", not dirty,
                     ("uncommitted: " + ", ".join(dirty[:5]) + (" ..." if len(dirty) > 5 else "")) if dirty else ""))

    if run_source(run) == "greenfield":
        import docs_check  # noqa: E402
        left = docs_check.planned(root)
        rows.append(("greenfield", "planned" if left else "confirmed", not left,
                     ("still planned (run the Repo Cartographer's confirm mode): " + ", ".join(left[:5])
                      + (" ..." if len(left) > 5 else "")) if left else "docs and config confirmed against the code"))

    if run_source(run).startswith("openspec"):
        # OpenSpec runs: every scenario traced to a criterion, every task to a package, built tasks ticked, and
        # the change archived (or the archive switched off or left to the owner, as openspec_intake.py recorded).
        spec = subprocess.run([sys.executable, "-I", str(pathlib.Path(__file__).resolve().parent / "openspec_intake.py"),
                               "check", "--run", str(run), "--stage", "deliver"], capture_output=True, text=True)
        out = spec.stdout.strip().splitlines() or ["(no output)"]
        first_fail = next((l[5:] for l in out if l.startswith("FAIL ")), out[-1])
        rows.append(("openspec", "pass" if spec.returncode == 0 else "fail", spec.returncode == 0,
                     out[-1] if spec.returncode == 0 else first_fail))

    open_decisions = [f["id"] for f in found if f.get("kind") == "owner-decision" and not f.get("fixed")]
    rows.append(("owner-decisions", "none open" if not open_decisions else "open", not open_decisions,
                 ", ".join(open_decisions)))

    ready = True
    for check, status, ok, detail in rows:
        note = ""
        if not ok and check in accepted:
            ok, note = True, f" (accepted by the owner: {accepted[check]})"
        ready = ready and ok
        print(f"{check:16} {status:9} {'ok ' if ok else 'NO '} {detail}{note}")
    print(f"ready={'yes' if ready else 'no'}")
    if not ready:
        print("A failed or missing check needs fixing, or the owner's acceptance recorded as a fixed owner-decision "
              "finding with target ship:<check> (e.g. ship:extreme) quoting their words.")
    return 0 if ready else 1


def checkouts(root: pathlib.Path) -> list:
    """This checkout first, then the repo's other worktrees that hold runs (not parallel-build lanes)."""
    out = [root]
    listing = git(root, "worktree", "list", "--porcelain")
    if listing.returncode == 0:
        for line in listing.stdout.splitlines():
            if line.startswith("worktree "):
                p = pathlib.Path(line[len("worktree "):]).resolve()
                if p != root and "fyzxsflow-lanes" not in p.parts:
                    out.append(p)
    return out


def cmd_list(args) -> int:
    root = pathlib.Path(args.root).resolve()
    runs = root / HOME / "runs"
    seen, active = set(), []
    for checkout in checkouts(root):
        folder = checkout / HOME / "runs" / "active"
        for f in sorted(p for p in folder.glob("*") if p.is_dir()) if folder.is_dir() else []:
            if f.name in seen:
                continue
            seen.add(f.name)
            active.append((f, checkout))
    print(f"active: {len(active)}")
    for f, checkout in active:
        rows = [l for l in (f / "ledger.md").read_text(encoding="utf-8").splitlines() if l.startswith("| 20")] \
            if (f / "ledger.md").exists() else []
        where = "" if checkout == root else f"  (worktree {checkout})"
        print(f"  {f.name}  {rows[-1] if rows else ''}{where}")
    for state in ("completed", "abandoned"):
        folders = [p for p in (runs / state).glob("*") if p.is_dir()] if (runs / state).is_dir() else []
        print(f"{state}: {len(folders)}")
    return 0


def runs_mode(root: pathlib.Path) -> str:
    profile = root / HOME / "profile.md"
    if profile.exists():
        m = RUNS_MODE.search(profile.read_text(encoding="utf-8"))
        if m:
            return m.group(1).lower()
    return "commit"


def git(root: pathlib.Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


def changed_files(root: pathlib.Path, run: pathlib.Path) -> list:
    rel = run.resolve().relative_to(root).as_posix()
    out = git(root, "status", "--porcelain", "--untracked-files=all", "--", rel)
    if out.returncode != 0:
        raise SystemExit(f"git status failed: {out.stderr.strip()}")
    files = []
    for line in out.stdout.splitlines():
        path = line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        files.append(path)
    return files


def checkpoint(run: pathlib.Path, stage: str) -> str:
    root = repo_root(run)
    if runs_mode(root) == "local":
        return "runs are local (profile Runs: local); nothing committed"
    if git(root, "rev-parse", "--git-dir").returncode != 0:
        return "not a git repository; nothing committed"
    rel = run.resolve().relative_to(root).as_posix()
    if not changed_files(root, run):
        return "nothing new to checkpoint"
    add = git(root, "add", "--", rel)
    if add.returncode != 0:
        raise SystemExit(f"git add failed: {add.stderr.strip()}")
    # A pathspec commit records only the run folder, whatever else is staged in the repo.
    commit = git(root, "commit", "-q", "-m", f"fyzxsflow({run.name}): {stage}", "--", rel)
    if commit.returncode != 0:
        raise SystemExit(f"git commit failed: {commit.stderr.strip() or commit.stdout.strip()}")
    return git(root, "rev-parse", "--short", "HEAD").stdout.strip()


def cmd_checkpoint(args) -> int:
    run = pathlib.Path(args.run)
    if not (run / "ledger.md").exists():
        print(f"no ledger in {run}", file=sys.stderr)
        return 2
    print(checkpoint(run, args.stage))
    return 0


ENGINE_WRITTEN = re.compile(r"(^|/)(ledger\.md|[^/]+\.jsonl|runner/[^/]+\.json|gates/[^/]+\.json|reviews/[^/]+)$")


def unstamped_report(root: pathlib.Path, rel: str) -> bool:
    """An agent report that run.py stamp hasn't seen yet: agent output still in flight, never an owner edit."""
    if "/reports/" not in f"/{rel}" or not rel.endswith(".md"):
        return False
    path = root / rel
    return path.exists() and "model" not in report_meta(path.read_text(encoding="utf-8"))


def cmd_edits(args) -> int:
    run = pathlib.Path(args.run)
    root = repo_root(run)
    files = changed_files(root, run)
    if not files:
        print("no edits since the last checkpoint")
        return 0
    # Engine-written files (ledger, findings, runner and gate summaries) and review files (their ## Human Feedback
    # is read by review.py decide) are never owner edits of agent output.
    engine = [f for f in files if ENGINE_WRITTEN.search(f)]
    pending = [f for f in files if f not in engine and unstamped_report(root, f)]
    owner = [f for f in files if f not in engine and f not in pending]
    for f in owner:
        print(f)
    for f in pending:
        print(f"{f}  (agent report not stamped yet)")
    if not args.record:
        return 0
    if pending:
        print("refused: these reports are agent output that hasn't been handed off. Run "
              "`run.py stamp <report> --agent <agent>` for each (it commits the agent's output), then record edits "
              "again; nothing an agent wrote may be recorded as an owner edit.", file=sys.stderr)
        return 3
    if owner:
        append(run, "owner-edit", "resumed", "edited since last checkpoint: " + ", ".join(owner))
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        import findings  # noqa: E402
        for f in owner:
            findings.cmd_add(argparse.Namespace(
                run=str(run), source="human", target=f, kind="human-edit", severity="observation",
                summary=f"the owner edited {f} after the last checkpoint", evidence=[f], rule=None, fixed=False))
    print(checkpoint(run, "owner edits" if owner else "engine output"))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    cl = sub.add_parser("close")
    cl.add_argument("run"); cl.add_argument("--outcome", required=True, choices=["completed", "abandoned"])
    cl.add_argument("--note", default="", help="e.g. the PR link, or why the run was abandoned")
    cl.add_argument("--override", help="the owner's words closing a completed run while reviews are still open")
    ls = sub.add_parser("list")
    ls.add_argument("--root", default=".")
    c = sub.add_parser("checkpoint")
    c.add_argument("run"); c.add_argument("stage")
    e = sub.add_parser("edits")
    e.add_argument("run"); e.add_argument("--record", action="store_true")
    n = sub.add_parser("new")
    n.add_argument("--source", required=True, help="prompt | ado:<id> | openspec:<change-id>")
    n.add_argument("--ref", required=True, help="the prompt text or work item reference")
    n.add_argument("--root", default=".", help="repo root (default: current directory)")
    nb = n.add_mutually_exclusive_group()
    nb.add_argument("--branch", default="", help="working branch name (default fyzxsflow/<run-id>)")
    nb.add_argument("--stay", action="store_true", help="work on the current branch (only when the owner asks)")
    nb.add_argument("--worktree", action="store_true",
                    help="give the run its own worktree beside the repo, so several runs can be in flight at once")
    n.add_argument("--allow-stale-base", default="", metavar="WHY",
                   help="start although origin has newer commits on the base branch (the owner's words)")
    n.add_argument("--base-branch", default="", help="the branch the run's PR goes into (default: the current branch; "
                   "from a detached HEAD, the remote's default branch)")
    l = sub.add_parser("log")
    l.add_argument("run"); l.add_argument("stage"); l.add_argument("status"); l.add_argument("note")
    s = sub.add_parser("status")
    s.add_argument("run"); s.add_argument("--lines", type=int, default=8)
    pk = sub.add_parser("packages")
    pk.add_argument("run"); pk.add_argument("--current", help="package id, e.g. WP-04")
    pk.add_argument("--agent", help="with --current: also print the review file name for this agent")
    ps = sub.add_parser("package-status")
    ps.add_argument("run"); ps.add_argument("--wp", required=True); ps.add_argument("--status", required=True)
    ps.add_argument("--override", help="the owner's words: accept a package as done without every step, or build "
                                       "one added only for minor findings")
    dp = sub.add_parser("dispatch")
    dp.add_argument("run"); dp.add_argument("--wp", required=True)
    dp.add_argument("--role", required=True, choices=[*MAKERS, "tester", "validator"])
    dp.add_argument("--target", help="validator only: the agent whose output it checks")
    dp.add_argument("--worktree", help="the lane the agent works in")
    dp.add_argument("--note", default="", help="extra context; never another role's work")
    dp.add_argument("--reason", default="", help="dispatch past a refusal (the rework cap: the owner's words naming "
                                                  "the package; a malformed report; a re-validation); logged")
    st = sub.add_parser("stamp")
    st.add_argument("report"); st.add_argument("--agent", required=True)
    st.add_argument("--host", default="claude", choices=["claude", "copilot"])
    st.add_argument("--up", type=int, default=0, help="the escalation the agent was dispatched with")
    st.add_argument("--down", action="store_true", help="a model-compare shadow output")
    st.add_argument("--model", help="an owner override for this run: the model actually used")
    st.add_argument("--lenient", action="store_true", help=argparse.SUPPRESS)  # before 0.6.10; no effect now
    st.add_argument("--no-checkpoint", action="store_true",
                    help="don't commit the run folder (e.g. stamping a shadow output mid-dispatch)")
    md = sub.add_parser("models")
    md.add_argument("run")
    sc = sub.add_parser("ship-check")
    sc.add_argument("run")
    args = p.parse_args(argv)
    if getattr(args, "run", None):  # a bare run id resolves under .fyzxsflow/runs/
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        from layout import resolve_run
        args.run = str(resolve_run(args.run))
    return {"new": cmd_new, "log": cmd_log, "status": cmd_status, "packages": cmd_packages,
            "stamp": cmd_stamp, "package-status": cmd_package_status, "dispatch": cmd_dispatch, "models": cmd_models, "ship-check": cmd_ship_check,
            "checkpoint": cmd_checkpoint, "edits": cmd_edits, "close": cmd_close, "list": cmd_list}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
