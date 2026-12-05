"""Tests for engine/openspec_intake.py: OpenSpec changes as run input (parse, check, tick, archive)."""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

ENGINE = pathlib.Path(__file__).resolve().parent.parent
PY = sys.executable

CURRENT_SPEC = """\
# Auth Session Specification

## Purpose
Sessions for signed-in users.

## Requirements
### Requirement: Session start
The system SHALL start a session on sign-in.

#### Scenario: Sign in starts a session
- GIVEN a registered user
- WHEN they sign in
- THEN a session is created

### Requirement: Session length
The system SHALL keep a session for 8 hours.

#### Scenario: Eight hours
- WHEN 8 hours pass
- THEN the session ends

### Requirement: Remember me
The system SHALL offer remember me.

#### Scenario: Remembered
- WHEN the user ticks remember me
- THEN the session lasts 30 days
"""

DELTA = """\
# Delta for Auth Session

## ADDED Requirements
### Requirement: Idle timeout
The system SHALL end a session after 30 minutes without activity.

#### Scenario: Idle session expires
- **GIVEN** a signed-in user
- **WHEN** 30 minutes pass without a request
- **THEN** the next request is sent to sign-in

#### Scenario: Activity keeps it alive
- GIVEN a signed-in user
- WHEN they make a request every 10 minutes
- THEN the session stays open

### Requirement: Timeout audit
The system SHALL log every idle timeout.

## MODIFIED Requirements
### Requirement: Session length
The system SHALL keep a session for 12 hours.

#### Scenario: Twelve hours
- WHEN 12 hours pass
- THEN the session ends

## REMOVED Requirements
### Requirement: Remember me
**Reason**: replaced by idle timeout
**Migration**: none

```markdown
### Requirement: Not a real one
#### Scenario: inside a fence
```
"""

TASKS = """\
# Tasks

## 1. API
- [ ] 1.1 Track last activity
- [ ] 1.2 Expire idle sessions
- [x] 1.3 Audit log table

## 2. UI
- [ ] 2.1 Redirect to sign-in
"""


class OpenSpecIntakeTests(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="fyzxsflow-openspec-"))
        for args in (["init", "-q", "-b", "main"], ["config", "user.name", "T"], ["config", "user.email", "t@x"],
                     ["config", "core.autocrlf", "false"]):
            subprocess.run(["git", *args], cwd=self.root, check=True)
        (self.root / ".fyzxsflow").mkdir()
        (self.root / ".fyzxsflow" / "config.json").write_text("{}", encoding="utf-8")
        self.spec = self.root / "openspec" / "specs" / "auth-session" / "spec.md"
        self.change = self.root / "openspec" / "changes" / "add-idle-timeout"
        self.write(self.spec, CURRENT_SPEC)
        self.write(self.change / "proposal.md", "# Proposal: Idle timeout\n\n## Intent\nEnd idle sessions.\n\n"
                                                "## Scope\nAuth only.\n")
        self.write(self.change / "design.md", "# Design\n\n## Technical Approach\nMiddleware.\n\n"
                                              "## Architecture Decisions\n### Decision: Server-side clock\nWhy.\n")
        self.write(self.change / "tasks.md", TASKS)
        self.delta = self.change / "specs" / "auth-session" / "spec.md"
        self.write(self.delta, DELTA)
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=self.root, check=True)
        out = subprocess.run([PY, "-I", str(ENGINE / "run.py"), "new", "--source", "openspec:add-idle-timeout",
                              "--ref", "add-idle-timeout", "--root", str(self.root)],
                             capture_output=True, text=True, check=True).stdout
        self.run_dir = pathlib.Path(out.strip().splitlines()[-1])
        self.bin = pathlib.Path(tempfile.mkdtemp(prefix="fyzxsflow-openspec-bin-"))
        self.env = {**os.environ, "PATH": str(self.bin)}  # no openspec CLI unless a test adds the fake one

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.rmtree(self.bin, ignore_errors=True)

    # ------------------------------------------------------------ helpers

    @staticmethod
    def write(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def os_(self, *args):
        proc = subprocess.run([PY, "-I", str(ENGINE / "openspec_intake.py"), *args], capture_output=True, text=True,
                              cwd=self.root, env=self.env)
        return proc.returncode, (proc.stdout + proc.stderr).strip()

    def parse(self, change="add-idle-timeout"):
        return self.os_("parse", "--run", str(self.run_dir), "--change", change)

    def data(self):
        return json.loads((self.run_dir / "openspec.json").read_text(encoding="utf-8"))

    def brief_from_draft(self, drop=None, edit=None):
        lines = [l for l in (self.run_dir / "openspec-criteria.md").read_text(encoding="utf-8").splitlines()
                 if l.startswith("- **AC-")]
        if drop:
            lines = [l for l in lines if drop not in l]
        if edit:
            lines = [edit(l) for l in lines]
        self.write(self.run_dir / "brief.md", "---\nsource: openspec:add-idle-timeout\n---\n\n# Goal\n\n"
                                              "## Acceptance criteria\n" + "\n".join(lines) + "\n")

    def package(self, n, tasks, status="planned"):
        self.write(self.run_dir / "work-packages" / f"WP-0{n}-auth-x.md",
                   f"---\nid: WP-0{n}\nstatus: {status}\n---\n\n# WP-0{n}\n\n## Acceptance criteria\n"
                   f"- Serves: AC-1\n- OpenSpec tasks: {tasks}\n")

    def plan_report(self, not_built):
        self.write(self.run_dir / "reports" / "build-coordinator.plan.md",
                   "# Plan\n\n## OpenSpec tasks not built\n" + "".join(f"- {t}: {r}\n" for t, r in not_built) +
                   "\n## Decisions\n- 9.9: not a task line\n")

    def fake_cli(self, invalid=False):
        script = self.bin / "fake_openspec.py"
        script.write_text(textwrap.dedent(f"""\
            import pathlib, shutil, sys
            args = sys.argv[1:]
            if args[0] == "validate":
                print("change invalid: Scenario missing THEN" if {invalid!r} else "valid")
                sys.exit(1 if {invalid!r} else 0)
            if args[0] == "archive":
                changes = pathlib.Path("openspec/changes")
                (changes / "archive").mkdir(exist_ok=True)
                shutil.move(str(changes / args[1]), str(changes / "archive" / ("2026-12-04-" + args[1])))
                print("archived " + args[1])
            """), encoding="utf-8")
        (self.bin / "openspec.cmd").write_text(f'@"{PY}" "%~dp0fake_openspec.py" %*\n', encoding="utf-8")
        sh = self.bin / "openspec"
        sh.write_text(f'#!/bin/sh\nexec "{PY}" "$(dirname "$0")/fake_openspec.py" "$@"\n', encoding="utf-8")
        sh.chmod(0o755)

    # ------------------------------------------------------------ parse

    def test_parse_maps_every_scenario_requirement_and_guard_in_order(self):
        code, out = self.parse()
        self.assertEqual(code, 0, out)
        self.assertIn("requirements=4 scenarios=3 guards=1 tasks=4 decisions=1 criteria=6 cli=skipped", out)
        crit = self.data()["criteria"]
        self.assertEqual([(c["kind"], c["tag"], c["key"]) for c in crit], [
            ("scenario", "stated", "auth-session/Idle timeout/Idle session expires"),
            ("scenario", "stated", "auth-session/Idle timeout/Activity keeps it alive"),
            ("requirement", "stated", "auth-session/Timeout audit"),
            ("scenario", "stated", "auth-session/Session length/Twelve hours"),
            ("removed", "stated", "auth-session/Remember me"),
            ("guard", "inferred", "spec:auth-session/Session start/Sign in starts a session"),
        ])
        self.assertEqual(crit[0]["text"], "Given a signed-in user, when 30 minutes pass without a request, "
                                          "then the next request is sent to sign-in.")
        self.assertEqual(crit[0]["cite"], "openspec/changes/add-idle-timeout/specs/auth-session/spec.md:7")
        self.assertEqual(crit[5]["text"], "Unchanged: Given a registered user, when they sign in, then a session "
                                          "is created.")
        draft = (self.run_dir / "openspec-criteria.md").read_text(encoding="utf-8")
        self.assertIn("- **AC-6** (inferred): Unchanged:", draft)
        self.assertIn("Server-side clock", draft)
        self.assertIn("already ticked: 1.3", draft)
        self.assertNotIn("Not a real one", draft)

    def test_a_file_inside_the_change_names_it(self):
        code, out = self.parse(str(self.change / "tasks.md"))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.data()["change"], "add-idle-timeout")

    def test_an_unknown_change_lists_the_active_ones(self):
        code, out = self.parse("nope")
        self.assertEqual(code, 1)
        self.assertIn("active: add-idle-timeout", out)

    def test_an_archived_change_is_refused(self):
        archive = self.root / "openspec" / "changes" / "archive"
        archive.mkdir()
        shutil.move(str(self.change), str(archive / "2026-11-01-add-idle-timeout"))
        code, out = self.parse()
        self.assertEqual(code, 1)
        self.assertIn("already archived", out)

    def test_a_change_with_no_deltas_is_invalid_unless_it_skips_specs(self):
        shutil.rmtree(self.change / "specs")
        code, out = self.parse()
        self.assertEqual(code, 1)
        self.assertIn("INVALID", out)
        self.write(self.change / ".openspec.yaml", "schema: spec-driven\nskip_specs: true\n")
        self.assertEqual(self.parse()[0], 0)

    def test_a_scenario_with_no_steps_is_invalid(self):
        self.write(self.delta, DELTA.replace("- GIVEN a signed-in user\n- WHEN they make a request every 10 minutes\n"
                                             "- THEN the session stays open\n", ""))
        code, out = self.parse()
        self.assertEqual(code, 1, out)
        self.assertIn("scenario 'Activity keeps it alive' has no steps", out)

    def test_the_cli_validator_runs_when_present_and_its_failure_stops_intake(self):
        self.fake_cli(invalid=True)
        code, out = self.parse()
        self.assertEqual(code, 1, out)
        self.assertIn("cli=fail", out)
        self.assertIn("Scenario missing THEN", out)
        self.fake_cli(invalid=False)
        code, out = self.parse()
        self.assertEqual(code, 0, out)
        self.assertIn("cli=pass", out)

    # ------------------------------------------------------------ check

    def test_a_brief_copied_from_the_draft_passes_intake(self):
        self.parse()
        self.brief_from_draft()
        code, out = self.os_("check", "--run", str(self.run_dir))
        self.assertEqual(code, 0, out)
        self.assertIn("PASS openspec intake: 6 source(s), 6 cited, 6 brief criteria", out)
        trace = subprocess.run([PY, "-I", str(ENGINE / "ac_trace.py"), "--run", str(self.run_dir)],
                               capture_output=True, text=True, cwd=self.root).stdout
        self.assertNotIn("untagged", trace.lower())
        self.assertIn("AC-6", trace)

    def test_a_scenario_with_no_criterion_fails(self):
        self.parse()
        self.brief_from_draft(drop="Activity keeps it alive")
        code, out = self.os_("check", "--run", str(self.run_dir))
        self.assertEqual(code, 1)
        self.assertIn("FAIL scenario auth-session/Idle timeout/Activity keeps it alive", out)

    def test_a_withdrawn_criterion_still_accounts_for_its_source(self):
        self.parse()
        self.brief_from_draft(edit=lambda l: ("<!-- withdrawn AC-6: guard — owner: not needed "
                                              + l[l.index("openspec:"):]) if "(inferred)" in l else l)
        code, out = self.os_("check", "--run", str(self.run_dir))
        self.assertEqual(code, 0, out)

    def test_a_delta_edited_after_the_brief_fails_until_the_criterion_is_amended(self):
        self.parse()
        self.brief_from_draft()
        self.write(self.delta, DELTA.replace("30 minutes pass", "20 minutes pass"))
        code, out = self.os_("check", "--run", str(self.run_dir))
        self.assertEqual(code, 1)
        self.assertIn("Idle session expires changed since its criterion was written", out)
        self.parse()
        self.brief_from_draft()
        self.assertEqual(self.os_("check", "--run", str(self.run_dir))[0], 0)

    def test_tags_must_match_the_source(self):
        self.parse()
        self.brief_from_draft(edit=lambda l: l.replace("(inferred)", "(stated)"))
        code, out = self.os_("check", "--run", str(self.run_dir))
        self.assertEqual(code, 1)
        self.assertIn("is a guard: its criterion is tagged (inferred), not (stated)", out)

    def test_a_citation_of_something_the_change_does_not_define_fails(self):
        self.parse()
        self.brief_from_draft()
        with open(self.run_dir / "brief.md", "a", encoding="utf-8") as f:
            f.write("- **AC-7** (stated): x <!-- openspec: auth-session/Ghost #00000000 -->\n")
        code, out = self.os_("check", "--run", str(self.run_dir))
        self.assertEqual(code, 1)
        self.assertIn("cites openspec: auth-session/Ghost", out)

    def test_plan_needs_every_task_mapped_or_not_built_with_a_reason(self):
        self.parse()
        self.brief_from_draft()
        self.package(1, "1.1, 1.2")
        code, out = self.os_("check", "--run", str(self.run_dir), "--stage", "plan")
        self.assertEqual(code, 1)
        self.assertIn("task 1.3", out)
        self.assertIn("task 2.1", out)
        self.package(2, "2.1, 3.9")
        self.plan_report([("1.3", "already in the code (ticked): src/audit.py:12")])
        code, out = self.os_("check", "--run", str(self.run_dir), "--stage", "plan")
        self.assertEqual(code, 1)
        self.assertIn("task 3.9 is mapped but tasks.md has no such task", out)
        self.package(2, "2.1")
        code, out = self.os_("check", "--run", str(self.run_dir), "--stage", "plan")
        self.assertEqual(code, 0, out)
        self.assertIn("4 task(s): 3 mapped, 1 not built", out)

    # ------------------------------------------------------------ deliver: tick and archive

    def test_tick_marks_only_the_tasks_of_done_packages(self):
        self.parse()
        self.package(1, "1.1, 1.2", status="done")
        self.package(2, "2.1", status="building")
        code, out = self.os_("tick", "--run", str(self.run_dir))
        self.assertEqual(code, 0, out)
        self.assertIn("ticked 2: 1.1, 1.2", out)
        self.assertEqual((self.change / "tasks.md").read_text(encoding="utf-8"),
                         TASKS.replace("- [ ] 1.1", "- [x] 1.1").replace("- [ ] 1.2", "- [x] 1.2"))
        self.assertIn("ticked 0", self.os_("tick", "--run", str(self.run_dir))[1])

    def test_deliver_needs_ticks_and_an_archive_record(self):
        self.parse()
        self.brief_from_draft()
        self.package(1, "1.1, 1.2, 1.3", status="done")
        self.package(2, "2.1", status="done")
        code, out = self.os_("check", "--run", str(self.run_dir), "--stage", "deliver")
        self.assertEqual(code, 1)
        self.assertIn("task 1.1 is built (WP-01-auth-x) but not ticked", out)
        self.assertIn("the change was not archived", out)
        self.os_("tick", "--run", str(self.run_dir))
        code, out = self.os_("archive", "--run", str(self.run_dir))
        self.assertEqual(code, 0, out)
        self.assertIn("archive=left-to-owner", out)
        code, out = self.os_("check", "--run", str(self.run_dir), "--stage", "deliver")
        self.assertEqual(code, 0, out)
        self.assertIn("archive left-to-owner", out)

    def test_archive_with_the_cli_moves_the_change_and_check_still_finds_it(self):
        self.parse()
        self.brief_from_draft()
        self.package(1, "1.1, 1.2, 1.3, 2.1", status="done")
        self.os_("tick", "--run", str(self.run_dir))
        self.fake_cli()
        code, out = self.os_("archive", "--run", str(self.run_dir))
        self.assertEqual(code, 0, out)
        self.assertIn("archive=archived openspec/changes/archive/2026-12-04-add-idle-timeout", out)
        self.assertFalse(self.change.exists())
        code, out = self.os_("check", "--run", str(self.run_dir), "--stage", "deliver")
        self.assertEqual(code, 0, out)

    def test_archive_switched_off_is_recorded_and_passes(self):
        self.parse()
        self.fake_cli()
        subprocess.run([PY, "-I", str(ENGINE / "steps.py"), "set", "openspec-archive", "off", "--run",
                        str(self.run_dir), "--reason", "owner archives by hand"], cwd=self.root, check=True,
                       capture_output=True)
        code, out = self.os_("archive", "--run", str(self.run_dir))
        self.assertEqual(code, 0, out)
        self.assertIn("archive=off", out)
        self.assertTrue(self.change.exists())

    def test_ship_check_has_an_openspec_row_for_openspec_runs(self):
        self.parse()
        proc = subprocess.run([PY, "-I", str(ENGINE / "run.py"), "ship-check", str(self.run_dir)],
                              capture_output=True, text=True, cwd=self.root)
        row = [l for l in proc.stdout.splitlines() if l.startswith("openspec ")]
        self.assertEqual(len(row), 1, proc.stdout)
        self.assertIn("NO", row[0])


if __name__ == "__main__":
    unittest.main()
