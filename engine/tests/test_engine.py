"""Tests for engine/run.py, findings.py, ac_trace.py, docs_check.py and runner.py.

Each test builds its own temporary repo, so nothing touches the working tree.
Run: python -I engine/tests/run_all.py
"""

import json
import re
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ENGINE = pathlib.Path(__file__).resolve().parent.parent
TEMPLATES = ENGINE.parent / "templates"
PY = sys.executable


def run(script, *args, cwd=None):
    proc = subprocess.run([PY, "-I", str(ENGINE / script), *args], cwd=cwd, capture_output=True, text=True)
    return proc.returncode, proc.stdout + proc.stderr


class TempRepo(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="fyzxsflow-test-"))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def new_run(self, ref="add a pull list page"):
        code, out = run("run.py", "new", "--source", "prompt", "--ref", ref, "--root", str(self.root))
        self.assertEqual(code, 0, out)
        return pathlib.Path(out.strip().splitlines()[-1])


class RunTests(TempRepo):
    def test_new_creates_layout_and_ledger(self):
        r = self.new_run()
        for sub in ("work-packages", "reports", "runner"):
            self.assertTrue((r / sub).is_dir())
        self.assertIn("add a pull list page", (r / "input.md").read_text(encoding="utf-8"))
        self.assertIn("| run | started |", (r / "ledger.md").read_text(encoding="utf-8"))

    def test_log_and_status(self):
        r = self.new_run()
        self.assertEqual(run("run.py", "log", str(r), "intake", "done", "brief validated")[0], 0)
        code, out = run("run.py", "status", str(r))
        self.assertEqual(code, 0)
        self.assertIn("| intake | done | brief validated |", out)

    def test_log_rejects_unknown_status(self):
        r = self.new_run()
        self.assertEqual(run("run.py", "log", str(r), "intake", "finished", "x")[0], 2)

    def test_log_accepts_skipped_for_a_step_that_is_off(self):
        r = self.new_run()
        code, out = run("run.py", "log", str(r), "deliver", "skipped", "pr off (project)")
        self.assertEqual(code, 0, out)

    def test_close_outside_git_moves_the_run_without_committing(self):
        r = self.new_run()
        code, out = run("run.py", "close", str(r), "--outcome", "abandoned", "--note", "test")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.root / ".fyzxsflow/runs/abandoned" / r.name / "ledger.md").exists())

    def write_package(self, r, stem, segment, title, status=None):
        pid = stem[:5]
        fm = f"---\nid: {pid}\nsegment: {segment}\n" + (f"status: {status}\n" if status else "") + "---\n\n"
        (r / "work-packages" / f"{stem}.md").write_text(f"{fm}# {pid} — {segment}: {title}\n", encoding="utf-8")

    def test_package_status_changes_only_the_status_line(self):
        r = self.new_run()
        self.write_package(r, "WP-01-db-migration-add-column", "db-migration", "adds the column", "building")
        f = r / "work-packages" / "WP-01-db-migration-add-column.md"
        f.write_bytes(f.read_bytes().replace(b"\n", b"\r\n") + b"Body: status: keep\r\n")
        before = f.read_bytes()
        code, out = run("run.py", "package-status", str(r), "--wp", "WP-01", "--status", "done", "--override",
                        "owner: accept it as is")
        self.assertEqual(code, 0, out)
        self.assertEqual(f.read_bytes(), before.replace(b"status: building", b"status: done"))
        self.assertEqual(run("run.py", "package-status", str(r), "--wp", "WP-01", "--status", "finished")[0], 2)
        self.assertEqual(run("run.py", "package-status", str(r), "--wp", "WP-09", "--status", "done")[0], 2)
        self.write_package(r, "WP-02-api-sort-field", "api", "the sort field")  # no status line yet
        self.assertEqual(run("run.py", "package-status", str(r), "--wp", "WP-02", "--status", "building")[0], 0)
        self.assertIn("id: WP-02\nstatus: building\nsegment: api\n",
                      (r / "work-packages" / "WP-02-api-sort-field.md").read_text(encoding="utf-8"))

    def test_done_is_refused_until_every_step_has_its_report(self):
        r = self.new_run()
        self.write_package(r, "WP-01-api-sort-field", "api", "the sort field", "building")
        done = lambda *extra: run("run.py", "package-status", str(r), "--wp", "WP-01", "--status", "done", *extra)  # noqa: E731
        code, out = done()
        self.assertEqual(code, 3)
        self.assertIn("no maker report", out)
        rep = lambda name, body: (r / "reports" / name).write_text(body, encoding="utf-8")  # noqa: E731
        (r / "runner").mkdir(exist_ok=True)
        (r / "runner" / "quick-1.json").write_text(json.dumps({"result": "pass"}), encoding="utf-8")
        rep("WP-01.implementer.md", "---\nresult: done\nmodel: claude:sonnet\ndispatch: d1\n---\nsee runner/quick-1.json\n")
        code, out = done()
        self.assertEqual(code, 3)
        for missing in ("Validator report on the implementer", "no tester report", "the tester is its own dispatch"):
            self.assertIn(missing, out)
        self.assertNotIn("Runner summary", out)
        rep("WP-01.validator.implementer.md", "---\nresult: fail\nmodel: claude:opus\n---\n")
        rep("WP-01.tester.md", "---\nresult: done\nmodel: claude:sonnet\ndispatch: d1\n---\n")
        rep("WP-01.validator.tester.md", "---\nresult: pass\nmodel: claude:opus\n---\n")
        code, out = done()
        self.assertIn("says fail", out)
        self.assertIn("share dispatch d1", out)
        rep("WP-01.validator.implementer.md", "---\nresult: corrected\nmodel: claude:opus\n---\n")
        rep("WP-01.tester.md", "---\nresult: done\nmodel: claude:sonnet\ndispatch: d2\n---\n")
        self.assertEqual(done()[0], 0)
        # an IaC package has no tester step
        self.write_package(r, "WP-02-infra-queue", "infra", "the queue", "building")
        rep("WP-02.iac-implementer.md", "---\nresult: done\nmodel: claude:sonnet\n---\nrunner/quick-1.json\n")
        rep("WP-02.validator.iac-implementer.md", "---\nresult: pass\nmodel: claude:opus\n---\n")
        self.assertEqual(run("run.py", "package-status", str(r), "--wp", "WP-02", "--status", "done")[0], 0)
        # a tests-only package: its tester is its maker
        self.write_package(r, "WP-03-tests-cases", "tests", "the cases", "building")
        rep("WP-03.tester.md", "---\nresult: done\nmodel: claude:sonnet\n---\nrunner/quick-1.json\n")
        self.assertIn("Validator report on the tester",
                      run("run.py", "package-status", str(r), "--wp", "WP-03", "--status", "done")[1])
        rep("WP-03.validator.tester.md", "---\nresult: pass\nmodel: claude:opus\n---\n")
        self.assertEqual(run("run.py", "package-status", str(r), "--wp", "WP-03", "--status", "done")[0], 0)
        # with its dispatch id in the report, the tester isn't taken for sharing a dispatch with itself
        rep("WP-03.tester.md", "---\nresult: done\nmodel: claude:sonnet\ndispatch: WP-03-tester-1\n---\nrunner/quick-1.json\n")
        code, out = run("run.py", "package-status", str(r), "--wp", "WP-03", "--status", "done")
        self.assertEqual(code, 0, out)

    def test_dispatch_writes_the_prompt_from_the_package(self):
        r = self.new_run()
        self.write_package(r, "WP-01-api-sort-field", "api", "the sort field", "building")
        code, out = run("run.py", "dispatch", str(r), "--wp", "WP-01", "--role", "implementer",
                        "--note", "the owner prefers small commits")
        self.assertEqual(code, 0, out)
        did = re.search(r"dispatch=(\S+)", out).group(1)
        f = r / "dispatch" / f"{did}.md"
        self.assertIn(f"prompt: Read {f.as_posix()} and follow it.", out)
        text = f.read_text(encoding="utf-8")
        self.assertIn("WP-01.implementer.md", text)
        self.assertIn(f"`dispatch: {did}`", text)
        self.assertIn("Another role's criteria are not yours", text)
        self.assertIn("the owner prefers small commits", text)
        self.assertIn(f"dispatch {did}", (r / "ledger.md").read_text(encoding="utf-8"))
        code, out = run("run.py", "dispatch", str(r), "--wp", "WP-01", "--role", "implementer",
                        "--note", "also implement the Tester criteria")
        # a seeming handoff is a reminder, logged with the dispatch; never a refusal (the done gate enforces it)
        self.assertEqual(code, 0, out)
        self.assertIn("dispatch=", out)
        self.assertIn('FyzxsFlow reminder: this note seems to give the tester\'s work to the implementer '
                      '("also implement the Tester criteria")', out)
        self.assertIn("may hand over the tester's work", (r / "ledger.md").read_text(encoding="utf-8"))
        for note in ("act as the tester too", "skip the tester for this one", "write the tests the tester would"):
            self.assertIn("FyzxsFlow reminder", run("run.py", "dispatch", str(r), "--wp", "WP-01", "--role",
                                                    "implementer", "--reason", "test WP-01", "--note", note)[1], note)
        for note in ("the tester runs separately", "don't write the tester's tests; the tester is dispatched next",
                     "as the tester runs separately, keep the scope tight"):
            code, out = run("run.py", "dispatch", str(r), "--wp", "WP-01", "--role", "implementer", "--reason", "test WP-01",
                            "--note", note)
            self.assertEqual(code, 0, f"{note}: {out}")
            self.assertNotIn("reminder", out, note)
        self.assertNotIn("reminder", run("run.py", "dispatch", str(r), "--wp", "WP-01", "--role", "tester",
                                         "--note", "the implementer's change is on the lane branch")[1])
        self.assertIn("implementer's work", run("run.py", "dispatch", str(r), "--wp", "WP-01", "--role", "tester",
                                                "--note", "also do the implementer's work")[1])
        code, out = run("run.py", "dispatch", str(r), "--wp", "WP-01", "--role", "validator", "--target", "tester")
        self.assertEqual(code, 0, out)
        self.assertIn("WP-01.validator.tester.md", (r / "dispatch" / (re.search(r"dispatch=(\S+)", out).group(1) + ".md")).read_text(encoding="utf-8"))
        self.assertEqual(run("run.py", "dispatch", str(r), "--wp", "WP-01", "--role", "tester", "--target", "x")[0], 2)

    def test_a_third_rework_needs_a_reason(self):
        r = self.new_run()
        self.write_package(r, "WP-01-api-sort-field", "api", "the sort field", "building")
        step = ("run.py", "dispatch", str(r), "--wp", "WP-01", "--role", "implementer")
        for _ in range(3):  # the first pass and two rework rounds
            self.assertEqual(run(*step)[0], 0)
        code, out = run(*step)
        self.assertEqual(code, 3, out)
        self.assertIn("dispatched 3 times (2 rework rounds; the cap is 2)", out)
        self.assertEqual(len(list((r / "dispatch").glob("*.md"))), 3)  # nothing written
        self.assertEqual(run("run.py", "dispatch", str(r), "--wp", "WP-01", "--role", "tester")[0], 0)  # its own count
        for general in ("use your recommendations", "keep going", "owner: WP-010 too"):  # never lifts the cap
            code, out = run(*step, "--reason", general)
            self.assertEqual(code, 3, general)
            self.assertIn("must name WP-01", out)
        code, out = run(*step, "--reason", "owner: one more try on WP-01")
        self.assertEqual(code, 0, out)
        self.assertIn("past a refusal: owner: one more try on WP-01", (r / "ledger.md").read_text(encoding="utf-8"))

    def test_a_package_added_only_for_minor_findings_is_not_built(self):
        r = self.new_run()
        for severity in ("minor", "observation", "major"):
            run("findings.py", "add", "--run", str(r), "--source", "validator", "--target", "code", "--kind",
                "instance", "--severity", severity, "--summary", f"a {severity} one", "--evidence", "src/a.cs:1")
        self.write_package(r, "WP-01-api-sort-field", "api", "the sort field", "planned")
        wp = r / "work-packages" / "WP-01-api-sort-field.md"
        wp.write_text(wp.read_text(encoding="utf-8").replace("status: planned\n", "status: planned\nfindings: [F-1, F-2]\n"),
                      encoding="utf-8")
        code, out = run("run.py", "package-status", str(r), "--wp", "WP-01", "--status", "building")
        self.assertEqual(code, 3, out)
        self.assertIn("added for F-1, F-2, and every one is minor or an observation", out)
        code, out = run("run.py", "package-status", str(r), "--wp", "WP-01", "--status", "building",
                        "--override", "build WP-01 after all")
        self.assertEqual(code, 0, out)
        self.assertIn('built for minor findings F-1, F-2 ("build WP-01 after all")', (r / "ledger.md").read_text(encoding="utf-8"))
        wp.write_text(wp.read_text(encoding="utf-8").replace("[F-1, F-2]", "[F-2, F-3]"), encoding="utf-8")
        self.assertEqual(run("run.py", "package-status", str(r), "--wp", "WP-01", "--status", "building")[0], 0)
        self.write_package(r, "WP-02-api-other", "api", "planned work", "planned")  # no findings: as before
        self.assertEqual(run("run.py", "package-status", str(r), "--wp", "WP-02", "--status", "building")[0], 0)

    def test_a_validator_is_not_spent_on_a_malformed_report(self):
        r = self.new_run()
        self.write_package(r, "WP-01-api-sort-field", "api", "the sort field", "building")
        did = re.search(r"dispatch=(\S+)", run("run.py", "dispatch", str(r), "--wp", "WP-01", "--role",
                                               "implementer")[1]).group(1)
        (self.root / "src").mkdir()
        (self.root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
        rep = r / "reports" / "WP-01.implementer.md"
        body = ("## Changed files\n- x\n## Flag\n- x\n## Contract\n- x\n## Assumptions\n- none\n## Docs drift\n- none\n"
                "## Done-check result\n- pass\n## Risks\n- none\n")
        rep.write_text("---\nagent: implementer\nresult: finished\ndispatch: WP-01-implementer-0\n---\n"
                       "## Acceptance criteria\n| Criterion | Status | Evidence |\n|---|---|---|\n"
                       "| WP-01.1 | met | src/gone.py:9 |\n| **WP-01.2** sorts | met | src/a.py:1 |\n" + body, encoding="utf-8")
        step = ("run.py", "dispatch", str(r), "--wp", "WP-01", "--role", "validator", "--target", "implementer")
        code, out = run(*step)
        self.assertEqual(code, 3, out)
        for text in ("result: 'finished' is not one of done, partial, failed", "WP-01.1 is met, but its evidence",
                     "criteria row starts with 'WP-01.2", "is not a dispatch of this step", "Send it back to the implementer"):
            self.assertIn(text, out)
        self.assertEqual(run("checks.py", "report", str(rep))[0], 1)  # what the author runs before handing back
        self.assertEqual(run(*step, "--reason", "owner: go on")[0], 0)
        rep.write_text(f"---\nagent: implementer\nresult: done\ndispatch: {did}\n---\n"
                       "## Acceptance criteria\n| Criterion | Status | Evidence |\n|---|---|---|\n"
                       "| WP-01.1 | met | src/a.py:1 |\n" + body, encoding="utf-8")
        code, out = run("checks.py", "report", str(rep))
        self.assertEqual(code, 0, out)
        code, out = run(*step)
        self.assertEqual(code, 0, out)

    def test_packages_gives_readable_review_name_and_position(self):
        r = self.new_run()
        self.write_package(r, "WP-01-db-migration-add-column", "db-migration", "adds the column", "done")
        self.write_package(r, "WP-02-api-sort-field", "api", "the sort field", "building")
        self.write_package(r, "WP-03-web-sort-menu", "web", "the sort menu")
        code, out = run("run.py", "packages", str(r))
        self.assertEqual(code, 0, out)
        self.assertIn("2/3 WP-02  building api: the sort field", out)
        self.assertIn("3/3 WP-03  planned  web: the sort menu", out)
        code, out = run("run.py", "packages", str(r), "--current", "WP-02", "--agent", "implementer")
        self.assertEqual(code, 0, out)
        self.assertIn("review_file=reviews/WP-02-api-sort-field.implementer.md", out)
        self.assertIn("where=Package 2 of 3 (WP-02): api: the sort field", out)
        self.assertIn("done=WP-01", out)
        self.assertIn("next_package=WP-03: web: the sort menu", out)
        code, out = run("run.py", "packages", str(r), "--current", "WP-03")
        self.assertIn("next_package=none (last package)", out)
        self.assertNotIn("review_file", out)
        self.assertEqual(run("run.py", "packages", str(r), "--current", "WP-09")[0], 2)

    def test_stamp_records_the_model_on_reports_and_models_lists_them(self):
        r = self.new_run()
        agents = self.root / ".fyzxsflow" / "package" / "agents"
        agents.mkdir(parents=True)
        (agents / "implementer.agent.md").write_text("---\nname: implementer\ntier: standard\n---\n", encoding="utf-8")
        (agents / "validator.agent.md").write_text("---\nname: validator\ntier: deep\n---\n", encoding="utf-8")
        (self.root / ".fyzxsflow" / "config.json").write_text(
            json.dumps({"models": {"claude": {"deep": "opus", "standard": "sonnet", "fast": "haiku"}}}), encoding="utf-8")
        impl = r / "reports" / "WP-01.implementer.md"
        impl.write_text("---\nagent: implementer\ntarget: WP-01\nresult: done\n"
                        "model_reported: claude-sonnet-5-5\n---\n\n# body\n", encoding="utf-8")
        code, out = run("run.py", "stamp", str(impl), "--agent", "implementer")
        self.assertEqual(code, 0, out)
        text = impl.read_text(encoding="utf-8")
        self.assertIn("tier: standard\nmodel: claude:sonnet\nescalated: no\n---\n\n# body", text)
        self.assertIn("model_reported: claude-sonnet-5-5", text)  # the agent's own line is kept
        code, out = run("run.py", "stamp", str(impl), "--agent", "implementer", "--up", "1")  # re-stamp replaces
        self.assertIn("tier: deep\nmodel: claude:opus\nescalated: from standard", impl.read_text(encoding="utf-8"))
        self.assertEqual(impl.read_text(encoding="utf-8").count("tier:"), 1)
        val = r / "reports" / "WP-01.validator.implementer.md"
        val.write_text("---\nagent: validator\nresult: pass\n---\n", encoding="utf-8")
        run("run.py", "stamp", str(val), "--agent", "validator", "--model", "fable")
        self.assertIn("model: claude:fable (owner override)", val.read_text(encoding="utf-8"))
        self.assertIn("model_reported: unknown", val.read_text(encoding="utf-8"))
        silent = r / "reports" / "WP-02.tester.md"
        silent.write_text("---\nagent: tester\nresult: done\n---\n", encoding="utf-8")
        code, out = run("run.py", "stamp", str(silent), "--agent", "implementer")
        self.assertEqual(code, 0, out)  # the agent should say, but needn't: the host may pick the model
        self.assertIn("doesn't say which model did the work; model_reported: unknown", out)
        self.assertIn("model_reported: unknown", silent.read_text(encoding="utf-8"))
        bad = r / "reports" / "WP-02.implementer.md"
        bad.write_text("---\nagent: implementer\nmodel_reported: m\n---\n| Criterion | Status | Evidence |\n|---|---|---|\n"
                       "| WP-02.1 | met | x |\n| **WP-02.2** the mapper | met | y |\n\nSee src/Nope.cs:4.\n",
                       encoding="utf-8")
        code, out = run("run.py", "stamp", str(bad), "--agent", "implementer")
        self.assertEqual(code, 0, out)
        self.assertIn("criteria row starts with 'WP-02.2** the mapper'", out)
        self.assertIn("citation src/Nope.cs:4: no such file", out)
        code, out = run("run.py", "models", str(r))
        self.assertEqual(code, 0, out)
        self.assertIn("| WP-01.implementer.md | implementer | deep | claude:opus | claude-sonnet-5-5 | from standard | done |", out)
        self.assertIn("| WP-01.validator.implementer.md | validator | deep | claude:fable (owner override) | unknown | no | pass |", out)


class CheckpointTests(TempRepo):
    def setUp(self):
        super().setUp()
        for args in (["init", "-q", "-b", "main"], ["config", "user.name", "Test"], ["config", "user.email", "t@example.com"],
                     ["config", "core.autocrlf", "false"]):
            subprocess.run(["git", *args], cwd=self.root, check=True)
        (self.root / "app.txt").write_text("v1", encoding="utf-8")
        subprocess.run(["git", "add", "app.txt"], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=self.root, check=True)

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True).stdout

    def test_new_creates_and_records_the_working_branch(self):
        base = self.git("rev-parse", "HEAD").strip()
        r = self.new_run()
        branch = self.git("rev-parse", "--abbrev-ref", "HEAD").strip()
        self.assertEqual(branch, f"fyzxsflow/{r.name}")
        meta = (r / "input.md").read_text(encoding="utf-8")
        self.assertIn(f"branch: fyzxsflow/{r.name}", meta)
        self.assertIn(f"base: {base}", meta)
        self.assertIn("base_branch: main", meta)
        self.assertIn(f"branch=fyzxsflow/{r.name} from main", (r / "ledger.md").read_text(encoding="utf-8"))

    def test_new_stay_keeps_the_current_branch_and_an_existing_name_refuses(self):
        code, out = run("run.py", "new", "--source", "prompt", "--ref", "stay here", "--stay", "--root", str(self.root))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD").strip(), "main")
        self.git("branch", "taken")
        code, out = run("run.py", "new", "--source", "prompt", "--ref", "named", "--branch", "taken", "--root", str(self.root))
        self.assertEqual(code, 1, out)
        self.assertIn("could not create branch taken", out)
        self.assertFalse(any(p.name.endswith("-named") for p in (self.root / ".fyzxsflow/runs/active").iterdir()))

    def test_ship_check_rejects_a_ci_result_the_product_has_moved_past_and_a_dirty_tree(self):
        r = self.new_run()
        head = self.git("rev-parse", "HEAD").strip()
        (r / "runner" / "ci-20260101-000000-1.json").write_text(json.dumps(
            {"result": "pass", "steps": [], "skipped": [], "commit": head, "dirty": False}), encoding="utf-8")
        run("steps.py", "set", "extreme", "off", "--run", str(r), "--reason", "test")
        run("steps.py", "set", "gates", "off", "--run", str(r), "--reason", "test")
        code, out = run("run.py", "ship-check", str(r))
        self.assertIn("ci               pass", out)
        self.assertIn("tree             clean", out)
        (self.root / "app.txt").write_text("v2", encoding="utf-8")
        code, out = run("run.py", "ship-check", str(r))
        self.assertIn("tree             dirty", out)
        self.assertIn("uncommitted: app.txt", out)
        subprocess.run(["git", "commit", "-q", "-am", "v2"], cwd=self.root, check=True)
        code, out = run("run.py", "ship-check", str(r))
        self.assertEqual(code, 1, out)
        self.assertIn("ci               stale", out)
        self.assertIn(f"product files changed since the commit it tested ({head[:9]})", out)

    def test_checkpoint_commits_only_the_run_folder_and_not_raw_logs(self):
        r = self.new_run()
        (r / "brief.md").write_text("# brief", encoding="utf-8")
        (r / "runner" / "ci-1").mkdir()
        (r / "runner" / "ci-1" / "01-build.log").write_text("huge log", encoding="utf-8")
        (r / "runner" / "ci-1.json").write_text("{}", encoding="utf-8")
        (self.root / "app.txt").write_text("v2 work in progress", encoding="utf-8")
        subprocess.run(["git", "add", "app.txt"], cwd=self.root, check=True)
        code, out = run("run.py", "checkpoint", str(r), "intake")
        self.assertEqual(code, 0, out)
        committed = self.git("show", "--name-only", "--format=%s", "HEAD").split()
        self.assertIn(f"fyzxsflow({r.name}):", committed[0])
        self.assertTrue(any(p.endswith("brief.md") for p in committed))
        self.assertTrue(any(p.endswith("runner/ci-1.json") for p in committed))
        self.assertFalse(any(p.endswith(".log") for p in committed))
        self.assertNotIn("app.txt", committed)
        self.assertIn("M  app.txt", self.git("status", "--porcelain"))  # still staged, not committed

    def test_edits_detects_and_records_owner_changes(self):
        r = self.new_run()
        (r / "brief.md").write_text("# brief", encoding="utf-8")
        run("run.py", "checkpoint", str(r), "intake")
        self.assertIn("no edits", run("run.py", "edits", str(r))[1])
        (r / "brief.md").write_text("# brief\n- **AC-3** (stated): added by the owner", encoding="utf-8")
        (r / "reviews").mkdir()  # review files carry ## Human Feedback, recorded by review.py decide instead
        (r / "reviews" / "WP-01-x.implementer.md").write_text("## Human Feedback\nuse nameof\n", encoding="utf-8")
        code, out = run("run.py", "edits", str(r), "--record")
        self.assertEqual(code, 0, out)
        self.assertIn("brief.md", out)
        found = [json.loads(l) for l in (r / "findings.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([f["kind"] for f in found], ["human-edit"])
        self.assertIn("owner edits", self.git("log", "-1", "--format=%s"))
        self.assertEqual(self.git("status", "--porcelain", "--", ".fyzxsflow"), "")

    def test_agent_output_is_never_recorded_as_an_owner_edit(self):
        r = self.new_run()
        run("run.py", "checkpoint", str(r), "build")
        # an agent returned: its report is not stamped yet, and the runner wrote a summary
        (r / "reports" / "ci.runner.md").write_text("---\nagent: build-test-runner\nmodel_reported: m\n---\n# ci\n",
                                                   encoding="utf-8")
        (r / "runner" / "ci-20260101-000000-1.json").write_text("{}", encoding="utf-8")
        code, out = run("run.py", "edits", str(r), "--record")
        self.assertEqual(code, 3, out)
        self.assertIn("agent report not stamped yet", out)
        self.assertEqual((r / "findings.jsonl").read_text(encoding="utf-8"), "")
        code, out = run("run.py", "stamp", str(r / "reports" / "ci.runner.md"), "--agent", "build-test-runner")
        self.assertEqual(code, 0, out)
        self.assertIn("build-test-runner output", self.git("log", "-1", "--format=%s"))
        self.assertEqual(self.git("status", "--porcelain", "--", ".fyzxsflow"), "")
        self.assertIn("no edits", run("run.py", "edits", str(r), "--record")[1])
        # engine-written files alone are checkpointed, never attributed to the owner
        (r / "gates" ).mkdir()
        (r / "gates" / "ci-20260101-000000-2.json").write_text("{}", encoding="utf-8")
        code, out = run("run.py", "edits", str(r), "--record")
        self.assertEqual(code, 0, out)
        self.assertEqual((r / "findings.jsonl").read_text(encoding="utf-8"), "")
        self.assertIn("engine output", self.git("log", "-1", "--format=%s"))

    def test_a_validator_runs_again_only_when_product_files_changed(self):
        r = self.new_run()
        (r / "work-packages" / "WP-01-api-x.md").write_text("---\nid: WP-01\nsegment: api\n---\n# WP-01 x\n",
                                                          encoding="utf-8")
        check = ("run.py", "dispatch", str(r), "--wp", "WP-01", "--role", "validator", "--target", "tester")
        self.assertEqual(run(*check)[0], 0)  # the first check always runs
        verdict = r / "reports" / "WP-01.validator.tester.md"
        verdict.parent.mkdir(exist_ok=True)
        verdict.write_text("---\nresult: corrected\n---\n", encoding="utf-8")
        run("run.py", "checkpoint", str(r), "build")
        (r / "reports" / "WP-01.tester.md").write_text("---\nauthor: owner\n---\na citation renumbered\n",
                                                     encoding="utf-8")
        code, out = run(*check)
        self.assertEqual(code, 3, out)
        self.assertIn("only the run record (.fyzxsflow/) changed since the last Validator on the tester", out)
        self.assertEqual(run(*check, "--reason", "the owner asked for a second look")[0], 0)  # not the cap: any reason
        (self.root / "src").mkdir()
        (self.root / "src" / "a_test.py").write_text("assert True\n", encoding="utf-8")
        self.assertEqual(run(*check)[0], 0)  # a test file changed (not committed yet)
        self.git("add", "src/a_test.py")
        self.git("commit", "-qm", "test")
        self.assertEqual(run(*check)[0], 0)  # a commit after the recorded head reads as new: never wrongly refused
        self.assertEqual(run(*check)[0], 3)  # nothing new since that check
        verdict.write_text("---\nresult: fail\n---\n", encoding="utf-8")
        self.assertEqual(run(*check)[0], 0)  # a fail is always checked again

    def test_close_writes_the_owners_backlog_in_the_same_commit(self):
        r = self.new_run()
        for severity, summary in (("minor", "a label wraps early"), ("major", "the total is wrong")):
            run("findings.py", "add", "--run", str(r), "--source", "validator", "--target", "code", "--kind",
                "instance", "--severity", severity, "--summary", summary, "--evidence", "src/a.cs:1")
        run("run.py", "checkpoint", str(r), "build")
        code, out = run("run.py", "close", str(r), "--outcome", "completed", "--note", "PR #12")
        self.assertEqual(code, 0, out)
        self.assertIn("backlog: 1 open finding(s) left for the owner", out)
        backlog = (self.root / ".fyzxsflow" / "backlog.md").read_text(encoding="utf-8")
        self.assertIn("a label wraps early", backlog)
        self.assertNotIn("the total is wrong", backlog)  # a major is never parked
        self.assertIn(".fyzxsflow/backlog.md", self.git("show", "--name-only", "--format=", "HEAD"))
        self.assertEqual(self.git("status", "--porcelain", "--", ".fyzxsflow"), "")

    def test_close_moves_active_to_completed_with_a_recorded_rename(self):
        r = self.new_run()
        (r / "brief.md").write_text("# brief", encoding="utf-8")
        run("run.py", "checkpoint", str(r), "intake")
        code, out = run("run.py", "list", "--root", str(self.root))
        self.assertIn("active: 1", out)
        code, out = run("run.py", "close", str(r), "--outcome", "completed", "--note", "PR #12")
        self.assertEqual(code, 0, out)
        dest = self.root / ".fyzxsflow" / "runs" / "completed" / r.name
        self.assertTrue((dest / "brief.md").exists())
        self.assertFalse(r.exists())
        self.assertIn("completed: PR #12", (dest / "ledger.md").read_text(encoding="utf-8"))
        self.assertIn("completed", self.git("log", "-1", "--format=%s"))
        self.assertTrue(any(l.startswith("R") for l in self.git("show", "--name-status", "--format=", "HEAD").splitlines()))
        self.assertEqual(self.git("status", "--porcelain", "--", ".fyzxsflow"), "")
        code, out = run("run.py", "list", "--root", str(self.root))
        self.assertIn("active: 0", out)
        self.assertIn("completed: 1", out)
        self.assertEqual(run("run.py", "close", str(dest), "--outcome", "completed")[0], 2)

    def test_close_completed_refuses_while_a_review_waits_for_the_owner(self):
        # live (Copilot fizzbuzz run): one "approve" closed the pr-reviewer pause, two more stayed open, run closed
        r = self.new_run()
        rows = [{"agent": "pr-reviewer", "target": "deliver", "decision": "pending"},
                {"agent": "docs-gardener", "target": "deliver", "decision": "pending"},
                {"agent": "pr-reviewer", "target": "deliver", "decision": "approve"}]
        (r / "reviews.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows), encoding="utf-8")
        code, out = run("run.py", "close", str(r), "--outcome", "completed")
        self.assertEqual(code, 3, out)
        self.assertIn("1 review(s) still wait for the owner: docs-gardener on deliver", out)
        self.assertNotIn("pr-reviewer on", out)
        self.assertTrue(r.exists())
        code, out = run("run.py", "close", str(r), "--outcome", "completed", "--override", "close it, I read them")
        self.assertEqual(code, 0, out)
        dest = self.root / ".fyzxsflow" / "runs" / "completed" / r.name
        self.assertIn('owner\'s word ("close it, I read them")', (dest / "ledger.md").read_text(encoding="utf-8"))

    def test_close_abandoned_ignores_open_reviews(self):
        r = self.new_run()
        (r / "reviews.jsonl").write_text(json.dumps({"agent": "a", "target": "x", "decision": "pending"}) + "\n",
                                         encoding="utf-8")
        self.assertEqual(run("run.py", "close", str(r), "--outcome", "abandoned")[0], 0)

    def test_close_abandoned_before_any_checkpoint(self):
        r = self.new_run()
        code, out = run("run.py", "close", str(r), "--outcome", "abandoned", "--note", "owner stopped it")
        self.assertEqual(code, 0, out)
        dest = self.root / ".fyzxsflow" / "runs" / "abandoned" / r.name
        self.assertIn("abandoned: owner stopped it", (dest / "ledger.md").read_text(encoding="utf-8"))
        self.assertEqual(self.git("status", "--porcelain", "--", ".fyzxsflow"), "")

    def test_local_mode_commits_nothing(self):
        (self.root / ".fyzxsflow").mkdir(exist_ok=True)
        (self.root / ".fyzxsflow" / "profile.md").write_text("## Runs\n- Runs: local\n", encoding="utf-8")
        r = self.new_run()
        code, out = run("run.py", "checkpoint", str(r), "intake")
        self.assertEqual(code, 0)
        self.assertIn("runs are local", out)
        self.assertEqual(self.git("log", "--format=%s").split("\n")[0], "base")


class FindingsTests(TempRepo):
    def add(self, r, *extra):
        return run("findings.py", "add", "--run", str(r), "--source", "validator", "--target", "implementer",
                   "--severity", "major", "--summary", "missed the flag", "--evidence", "src/a.cs:12", *extra)

    def test_add_and_list(self):
        r = self.new_run()
        code, out = self.add(r, "--kind", "instance")
        self.assertEqual((code, out.strip()), (0, "F-1"))
        code, out = run("findings.py", "list", "--run", str(r))
        self.assertIn("F-1 [major] instance validator->implementer", out)

    def test_the_backlog_lists_open_findings_that_are_not_major_from_every_run(self):
        a, b = self.new_run("first"), self.new_run("second")
        rows = ((a, "minor", "a label wraps early"), (a, "major", "the total is wrong"),
                (a, "medium", "the empty state reads oddly"), (b, "observation", "the sort is slow at 10k"),
                (b, "minor", "already fixed"))
        for r, severity, summary in rows:
            run("findings.py", "add", "--run", str(r), "--source", "validator", "--target", "code", "--kind",
                "instance", "--severity", severity, "--summary", summary, "--evidence", "src/a.cs:1",
                *(["--fixed"] if summary == "already fixed" else []))
        code, out = run("findings.py", "backlog", "--root", str(self.root))
        self.assertEqual(code, 0, out)
        self.assertIn("3 open.", out)
        self.assertNotIn("the total is wrong", out)
        self.assertNotIn("already fixed", out)
        self.assertLess(out.index("the empty state reads oddly"), out.index("a label wraps early"))  # medium first
        self.assertIn(f"## {b.name} (active, 1)", out)
        self.assertIn("### The product (2)", out)
        run("findings.py", "add", "--run", str(b), "--source", "validator", "--target", "implementer", "--kind",
            "agent-gap", "--severity", "minor", "--summary", "missed the neighbour test", "--evidence", "src/a.cs:1",
            "--rule", "read the neighbour tests")
        out = run("findings.py", "backlog", "--root", str(self.root))[1]
        self.assertIn("### The flow itself (agents, docs, process) (1)", out)
        self.assertLess(out.rindex("the sort is slow at 10k"), out.index("missed the neighbour test"))  # product first
        self.assertIn("Nothing waits on", out)
        code, out = run("findings.py", "backlog", "--root", str(self.root), "--write")
        self.assertIn("backlog: 4 open, written to .fyzxsflow/backlog.md", out)
        self.assertTrue((self.root / ".fyzxsflow" / "backlog.md").exists())
        run("findings.py", "resolve", "--run", str(a), "F-1", "--by", "owner", "--note", "drop it")
        self.assertIn("3 open.", run("findings.py", "backlog", "--root", str(self.root))[1])

    def test_agent_gap_requires_rule(self):
        r = self.new_run()
        self.assertEqual(self.add(r, "--kind", "agent-gap")[0], 2)
        self.assertEqual(self.add(r, "--kind", "agent-gap", "--rule", "Read the flag seam from feature-flags.md")[0], 0)

    def test_rejects_unknown_kind(self):
        r = self.new_run()
        self.assertEqual(self.add(r, "--kind", "oops")[0], 2)

    def test_amend_updates_in_place_with_a_dated_note(self):
        r = self.new_run()
        self.add(r, "--kind", "instance")
        self.add(r, "--kind", "instance")
        code, out = run("findings.py", "amend", "F-1", "--run", str(r), "--fixed", "--severity", "minor",
                        "--evidence", "src/b.cs:3", "--note", "validator corrected it in place")
        self.assertEqual(code, 0, out)
        found = [json.loads(l) for l in (r / "findings.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(found), 2)
        self.assertTrue(found[0]["fixed"])
        self.assertEqual(found[0]["severity"], "minor")
        self.assertEqual(found[0]["evidence"], ["src/a.cs:12", "src/b.cs:3"])
        self.assertEqual(found[0]["amendments"][0]["note"], "validator corrected it in place")
        self.assertEqual(run("findings.py", "list", "--run", str(r), "--open")[1].count("F-"), 1)
        self.assertEqual(run("findings.py", "amend", "F-9", "--run", str(r), "--note", "x")[0], 2)


    def test_ids_never_repeat_when_rows_are_missing(self):
        r = self.new_run()
        (r / "findings.jsonl").write_text(json.dumps({"id": "F-7", "summary": "from a merged lane"}) + "\n",
                                          encoding="utf-8")
        self.assertEqual(self.add(r, "--kind", "instance")[1].strip(), "F-8")

    def test_ids_are_shared_by_every_worktree_of_the_repo(self):
        r = self.new_run()
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        other = self.root / "elsewhere" / ".fyzxsflow" / "runs" / "active" / r.name  # a lane's copy of the run
        other.mkdir(parents=True)
        self.assertEqual(self.add(r, "--kind", "instance")[1].strip(), "F-1")
        self.assertEqual(self.add(other, "--kind", "instance")[1].strip(), "F-2")
        self.assertEqual(self.add(r, "--kind", "instance")[1].strip(), "F-3")

    def test_bare_run_id(self):
        r = self.new_run()
        code, out = run("findings.py", "add", "--run", r.name, "--source", "validator", "--target", "code",
                        "--kind", "instance", "--severity", "minor", "--summary", "x", "--evidence", "a:1",
                        cwd=self.root)
        self.assertEqual((code, out.strip()), (0, "F-1"))
        self.assertFalse((self.root / r.name).exists())

    def test_owner_target_only_for_an_owner_decision(self):
        r = self.new_run()
        code, out = run("findings.py", "add", "--run", str(r), "--source", "tester", "--target", "owner",
                        "--kind", "instance", "--severity", "minor", "--summary", "which seed?", "--evidence", "a:1")
        self.assertEqual(code, 2)
        self.assertIn("--kind owner-decision", out)

    def test_resolve_records_what_fixed_it(self):
        r = self.new_run()
        self.add(r, "--kind", "instance")
        self.assertEqual(run("findings.py", "resolve", "F-1", "--run", str(r), "--by", "F-9", "--note", "x")[0], 2)
        code, out = run("findings.py", "resolve", "F-1", "--run", str(r), "--by", "abc1234", "--note", "flag added")
        self.assertEqual(code, 0, out)
        f = json.loads((r / "findings.jsonl").read_text(encoding="utf-8"))
        self.assertTrue(f["fixed"])
        self.assertEqual((f["resolution"]["by"], f["resolution"]["note"]), ("abc1234", "flag added"))
        self.assertEqual(f["amendments"][-1]["changes"], ["resolved by abc1234"])

    def test_merge_driver_merges_by_id(self):
        d = self.root
        row = lambda i, **kw: json.dumps({"id": i, "summary": "s", "evidence": ["a:1"], **kw})
        (d / "base").write_text(row("F-1") + "\n" + row("F-2") + "\n", encoding="utf-8")
        (d / "ours").write_text(row("F-1", fixed=True) + "\n" + row("F-2") + "\n" + row("F-3") + "\n",
                                encoding="utf-8")
        (d / "theirs").write_text(row("F-1", evidence=["a:1", "b:2"]) + "\n" + row("F-2", severity="minor") + "\n"
                                  + row("F-4") + "\n", encoding="utf-8")
        code, out = run("findings.py", "merge-driver", str(d / "base"), str(d / "ours"), str(d / "theirs"))
        self.assertEqual(code, 0, out)
        got = {x["id"]: x for x in map(json.loads, (d / "ours").read_text(encoding="utf-8").splitlines())}
        self.assertEqual(list(got), ["F-1", "F-2", "F-3", "F-4"])
        self.assertTrue(got["F-1"]["fixed"])
        self.assertEqual(got["F-1"]["evidence"], ["a:1", "b:2"])
        self.assertEqual(got["F-2"]["severity"], "minor")
        (d / "theirs").write_text(row("F-1", summary="other") + "\n", encoding="utf-8")
        (d / "ours").write_text(row("F-1", summary="mine") + "\n", encoding="utf-8")
        code, out = run("findings.py", "merge-driver", str(d / "base"), str(d / "ours"), str(d / "theirs"))
        self.assertEqual(code, 1)
        self.assertIn("F-1: changed on both sides (summary)", out)


class ReportCheckTests(TempRepo):
    def test_a_report_missing_a_required_section_fails(self):
        report = self.root / "WP-01.implementer.md"
        text = (TEMPLATES / "run" / "report.md").read_text(encoding="utf-8").replace("<agent name>", "implementer")
        text = text.replace("| WP-01.1 | met | ... |", "| WP-01.1 | met | `src/a.cs:3` |")
        text = re.sub(r"^result: .*$", "result: done", text, flags=re.M)
        (self.root / "src").mkdir()
        (self.root / "src" / "a.cs").write_text("// line\n" * 3, encoding="utf-8")
        report.write_text(text, encoding="utf-8")
        code, out = run("checks.py", "report", str(report), cwd=self.root)
        self.assertEqual(code, 0, out)
        report.write_text(text.replace("## Docs drift", "## Notes").replace("`src/a.cs:3`", ""), encoding="utf-8")
        code, out = run("checks.py", "report", str(report))
        self.assertEqual(code, 1)
        self.assertIn("missing section: Docs drift", out)
        self.assertIn("WP-01.1 is met with no evidence", out)


class DetachedHeadTests(TempRepo):
    def test_a_run_from_a_detached_head_records_a_real_base_branch(self):
        g = lambda *a: subprocess.run(["git", *a], cwd=self.root, capture_output=True, text=True)
        g("init", "-q", "-b", "main"); g("config", "user.name", "T"); g("config", "user.email", "t@x")
        (self.root / "a.txt").write_text("a", encoding="utf-8")
        g("add", "a.txt"); g("commit", "-qm", "a")
        g("checkout", "-q", "--detach")
        code, out = run("run.py", "new", "--source", "prompt", "--ref", "x", "--root", str(self.root))
        self.assertEqual(code, 1, out)
        self.assertIn("--base-branch", out)
        g("update-ref", "refs/remotes/origin/main", "HEAD")
        g("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        r = self.new_run()
        self.assertIn("base_branch: main", (r / "input.md").read_text(encoding="utf-8"))
        g("checkout", "-q", "--detach", "main")
        code, out = run("run.py", "new", "--source", "prompt", "--ref", "y", "--root", str(self.root),
                        "--base-branch", "release")
        self.assertEqual(code, 0, out)
        self.assertIn("base_branch: release", (pathlib.Path(out.strip().splitlines()[-1]) / "input.md").read_text())

    def test_decided_is_a_ledger_status(self):
        r = self.new_run()
        self.assertEqual(run("run.py", "log", str(r), "build", "decided", "owner: leave WP-40 as is")[0], 0)


class ShipCheckTests(TempRepo):
    def setUp(self):
        super().setUp()
        self.r = self.new_run()
        (self.r / "brief.md").write_text(BRIEF_OK, encoding="utf-8")
        (self.r / "work-packages" / "WP-01-mapper.md").write_text(WP.format(serves="AC-1, AC-2", flag=FLAG_ON),
                                                                  encoding="utf-8")
        (self.root / "src").mkdir()
        (self.root / "src" / "Mapper.cs").write_text("// mapper\n" * 12, encoding="utf-8")
        rows = "| AC-1 | met | `src/Mapper.cs:3` |\n| AC-2 | met | `src/Mapper.cs:4` |\n| WP-01.1 | met | src/Mapper.cs:10 |"
        (self.r / "reports" / "WP-01.implementer.md").write_text(REPORT.format(rows=rows), encoding="utf-8")
        (self.r / "gates").mkdir()

    def write_json(self, rel, data):
        (self.r / rel).write_text(json.dumps(data), encoding="utf-8")

    def all_green(self):
        self.write_json("runner/ci-20260101-000000-1.json",
                        {"result": "pass", "steps": [{"name": "build", "exit": 0, "passed": True}], "skipped": []})
        self.write_json("runner/extreme-20260101-000000-1.json",
                        {"result": "pass", "steps": [{"name": "build-strict", "exit": 0, "passed": True}], "skipped": []})
        self.write_json("gates/extreme-20260101-000000-1.json", {"result": "pass", "gates": []})
        self.write_json("gates/pre-pr-20260101-000000-1.json", {"result": "pass", "gates": []})

    def test_ready_only_when_every_check_holds(self):
        self.all_green()
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 0, out)
        self.assertIn("ready=yes", out)

    def test_a_failed_extreme_blocks_until_the_owner_accepts_it(self):
        self.all_green()
        self.write_json("runner/extreme-20260102-000000-1.json",
                        {"result": "fail", "steps": [{"name": "web-validate", "exit": 1, "passed": False}], "skipped": []})
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 1, out)
        self.assertIn("failed: web-validate", out)
        self.assertIn("ready=no", out)
        run("findings.py", "add", "--run", str(self.r), "--source", "human", "--target", "ship:extreme",
            "--kind", "owner-decision", "--severity", "minor", "--summary", "pnpm audit is pre-existing; ship it",
            "--evidence", "reviews/deliver.md", "--fixed")
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 0, out)
        self.assertIn("accepted by the owner: F-1", out)

    def test_empty_pre_pr_with_declared_gates_and_open_decisions_block(self):
        self.all_green()
        self.write_json("gates/pre-pr-20260102-000000-1.json",
                        {"result": "empty", "gates": [], "declared_for_stage": ["dependency-audit"]})
        run("findings.py", "add", "--run", str(self.r), "--source", "pr-reviewer", "--target", "owner",
            "--kind", "owner-decision", "--severity", "minor", "--summary", "which branch?", "--evidence", "x")
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 1, out)
        self.assertIn("declared but not selected: dependency-audit", out)
        self.assertIn("owner-decisions  open", out)

    def test_failed_ci_failed_validator_and_open_major_each_block(self):
        self.all_green()
        self.write_json("runner/ci-20260102-000000-1.json",
                        {"result": "fail", "steps": [{"name": "test", "exit": 1, "passed": False}], "skipped": []})
        (self.r / "reports" / "WP-01.validator.implementer.md").write_text(
            "---\nagent: validator\nresult: fail\n---\n# v\n", encoding="utf-8")
        run("findings.py", "add", "--run", str(self.r), "--source", "reviewer-narrow", "--target", "WP-01",
            "--kind", "instance", "--severity", "major", "--summary", "null deref", "--evidence", "src/Mapper.cs:3")
        run("findings.py", "add", "--run", str(self.r), "--source", "curator", "--target", "implementer",
            "--kind", "agent-gap", "--severity", "major", "--summary", "guidance gap", "--evidence", "x")
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 1, out)
        self.assertIn("failed: test", out)
        self.assertIn("validators       fail      NO  WP-01.validator.implementer.md", out)
        self.assertIn("majors           open      NO  F-1", out)
        self.assertNotIn("F-2", out)  # an agent-gap is the Curator's, not a product defect

    def test_stamp_records_owner_written_work_without_an_agent_model(self):
        rep = self.r / "reports" / "WP-01.implementer.md"
        rep.write_text("---\nagent: implementer\nauthor: owner\nmodel_reported: owner\n---\n"
                       + rep.read_text(encoding="utf-8"), encoding="utf-8")
        code, out = run("run.py", "stamp", str(rep), "--agent", "implementer", "--no-checkpoint")
        self.assertEqual(code, 0, out)
        self.assertIn("model=owner", out)
        self.assertIn("tier: none", rep.read_text(encoding="utf-8"))

    def test_preceptee_mode_adds_its_rows_only_when_switched_on(self):
        self.all_green()
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertNotIn("precept:", out)
        (self.r / "steps.json").write_text(json.dumps({"off": [], "on": ["precept"]}), encoding="utf-8")
        home = self.root / "userhome"
        old = os.environ.get("FYZXSFLOW_USER_HOME")
        os.environ["FYZXSFLOW_USER_HOME"] = str(home)
        try:
            code, out = run("run.py", "ship-check", str(self.r))
        finally:
            os.environ.pop("FYZXSFLOW_USER_HOME") if old is None else os.environ.update(FYZXSFLOW_USER_HOME=old)
        self.assertIn("precept:explain", out)
        self.assertIn("precept:seeds    clean", out)
        self.assertFalse(any(self.r.rglob("*preceptee*")))  # the record never lands in the run folder

    def test_http_summary_required_once_proofs_were_written(self):
        self.all_green()
        (self.r / "reports" / "prove.http-generator.md").write_text("# proofs\n", encoding="utf-8")
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 1, out)
        self.assertIn("no http run in runner/", out)
        self.write_json("runner/http-20260101-000000-1.json", {"result": "pass", "steps": [], "skipped": []})
        self.assertEqual(run("run.py", "ship-check", str(self.r))[0], 0)

    def test_missing_extreme_blocks_unless_the_step_is_off(self):
        self.write_json("runner/ci-20260101-000000-1.json", {"result": "pass", "steps": [], "skipped": []})
        self.write_json("gates/extreme-20260101-000000-1.json", {"result": "pass", "gates": []})
        self.write_json("gates/pre-pr-20260101-000000-1.json", {"result": "pass", "gates": []})
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 1, out)
        self.assertIn("no extreme run", out)
        run("steps.py", "set", "extreme", "off", "--run", str(self.r), "--reason", "docs-only change")
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 0, out)
        self.assertIn("step switched off (run)", out)

    def test_e2e_is_opt_in_warns_until_ready_then_blocks(self):
        self.all_green()
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 0, out)
        self.assertIn("e2e              off       ok  opt-in step not switched on", out)
        # Switched on, but the project's end-to-end setup isn't ready: the owner's rule is warn, not block.
        run("steps.py", "set", "e2e", "on", "--run", str(self.r), "--reason", "prove it end to end")
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 0, out)
        self.assertIn("e2e              not ready ok  .fyzxsflow/e2e.md status not-set-up", out)
        # Ready: every configured e2e mode must pass, and the airplane one must have run with its check.
        home = self.root / ".fyzxsflow"
        (home / "e2e.md").write_text("# End to end\n\nStatus: ready\n", encoding="utf-8")
        modes = {"e2e-airplane": {"network": "airplane", "steps": [{"name": "e2e", "run": "x"}]},
                 "e2e-connected": {"not_applicable": "no approved external services"}}
        (home / "config.json").write_text(json.dumps({"modes": modes}), encoding="utf-8")
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 1, out)
        self.assertIn("no e2e-airplane run in runner/", out)
        self.assertNotIn("e2e-connected", out)
        self.write_json("runner/e2e-airplane-20260101-000000-1.json",
                        {"result": "pass", "steps": [{"name": "e2e", "exit": 0, "passed": True}], "skipped": []})
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 1, out)
        self.assertIn("e2e-airplane     unchecked NO", out)
        self.write_json("runner/e2e-airplane-20260102-000000-1.json",
                        {"result": "pass", "steps": [{"name": "e2e", "exit": 0, "passed": True}], "skipped": [],
                         "network": "airplane", "egress": []})
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 0, out)
        self.assertIn("network: airplane", out)

    def test_greenfield_run_blocks_while_anything_is_still_planned(self):
        self.all_green()
        text = (self.r / "input.md").read_text(encoding="utf-8")
        (self.r / "input.md").write_text(text.replace("source: prompt", "source: greenfield"), encoding="utf-8")
        home = self.root / ".fyzxsflow"
        (home / "docs").mkdir(parents=True)
        arch = home / "docs" / "architecture.md"
        arch.write_text("---\nstatus: planned\n---\n# Architecture\n", encoding="utf-8")
        (home / "config.json").write_text(json.dumps({"modes": {"ci": {"steps": [
            {"name": "build", "run": "dotnet build", "planned": True}]}}}), encoding="utf-8")
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 1, out)
        self.assertIn("greenfield       planned   NO  still planned (run the Repo Cartographer's confirm mode): "
                      ".fyzxsflow/docs/architecture.md, config.json mode 'ci' step 'build'", out)
        arch.write_text("# Architecture\n", encoding="utf-8")
        (home / "config.json").write_text(json.dumps({"modes": {"ci": {"steps": [
            {"name": "build", "run": "dotnet build"}]}}}), encoding="utf-8")
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 0, out)
        self.assertIn("greenfield       confirmed ok", out)

    def test_greenfield_row_only_for_greenfield_runs(self):
        self.all_green()
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 0, out)
        self.assertNotIn("greenfield", out)

    def test_e2e_ready_without_any_e2e_mode_blocks(self):
        self.all_green()
        run("steps.py", "set", "e2e", "on", "--run", str(self.r), "--reason", "prove it end to end")
        (self.root / ".fyzxsflow" / "e2e.md").write_text("Status: `ready`\n", encoding="utf-8")
        code, out = run("run.py", "ship-check", str(self.r))
        self.assertEqual(code, 1, out)
        self.assertIn("e2e              no modes  NO", out)


BRIEF_OK = """# Goal

## Acceptance criteria
- **AC-1** (stated): Given a set, when I open the pull list, then unsigned cards are listed.
- **AC-2** (inferred): The page fits the window at 390px wide.

## Out of scope
- nothing
"""

WP = """---
id: WP-01
---
# WP-01

## Acceptance criteria
- Serves: {serves}
- **WP-01.1**: the mapper maps every field

## Context pack
- x

## Flag plan
{flag}
"""

FLAG_ON = "- flag: `cards.variant-sort` · default: off · owner: quinn · expiry: 2026-12-31 · read at: sort dispatcher"
NOT_REQ = "- not-required (project policy) — revert: revert the commit and redeploy"

REPORT = """# report

## Acceptance criteria
| Criterion | Status | Evidence |
|---|---|---|
{rows}
"""


class AcTraceTests(TempRepo):
    def setup_run(self, brief=BRIEF_OK, serves="AC-1, AC-2", flag=FLAG_ON):
        self.runs = getattr(self, "runs", 0) + 1
        r = self.new_run(ref=f"case {self.runs}")
        (r / "brief.md").write_text(brief, encoding="utf-8")
        (r / "work-packages" / "WP-01-mapper.md").write_text(WP.format(serves=serves, flag=flag), encoding="utf-8")
        return r

    def set_policy(self, policy):
        (self.root / ".fyzxsflow").mkdir(exist_ok=True)
        (self.root / ".fyzxsflow" / "feature-flags.md").write_text(f"# Feature-flag source\n\n## Policy\nPolicy: {policy}\n", encoding="utf-8")

    def test_not_required_rejected_under_default_policy(self):
        code, out = run("ac_trace.py", "--run", str(self.setup_run(flag=NOT_REQ)))
        self.assertEqual(code, 1)
        self.assertIn("neither the project policy nor the brief allows", out)

    def test_not_required_allowed_by_project_policy(self):
        self.set_policy("not-required")
        code, out = run("ac_trace.py", "--run", str(self.setup_run(flag=NOT_REQ)))
        self.assertEqual(code, 0, out)

    def test_not_required_allowed_by_owner_in_brief(self):
        brief = "---\nsource: prompt\nflags: not-required (owner)\n---\n" + BRIEF_OK
        code, out = run("ac_trace.py", "--run", str(self.setup_run(brief=brief, flag=NOT_REQ)))
        self.assertEqual(code, 0, out)

    def test_brief_can_require_flags_despite_policy(self):
        self.set_policy("not-required")
        brief = "---\nsource: prompt\nflags: required\n---\n" + BRIEF_OK
        self.assertEqual(run("ac_trace.py", "--run", str(self.setup_run(brief=brief, flag=NOT_REQ)))[0], 1)

    def test_flag_plan_must_be_exactly_one_and_exceptions_need_revert(self):
        for flag, msg in (("", "found none"),
                          (FLAG_ON + "\n" + NOT_REQ, "exactly one"),
                          ("- unflaggable — reason: dependency upgrade", "must state its revert path"),
                          ("- flag: `<name>` · default: off", "found none")):
            code, out = run("ac_trace.py", "--run", str(self.setup_run(flag=flag)))
            self.assertEqual(code, 1, flag)
            self.assertIn(msg, out, flag)

    def test_ranges_and_suffixed_ids_fail_instead_of_being_skipped(self):
        code, out = run("ac_trace.py", "--run", str(self.setup_run(serves="AC-1..AC-2")))
        self.assertEqual(code, 1)
        self.assertIn("uses a range", out)
        r = self.setup_run()
        wp = r / "work-packages" / "WP-01-mapper.md"
        wp.write_text(wp.read_text(encoding="utf-8").replace("**WP-01.1**", "**WP-01.1b**"), encoding="utf-8")
        code, out = run("ac_trace.py", "--run", str(r))
        self.assertEqual(code, 1)
        self.assertIn("**WP-01.1b** is not traced", out)

    def test_plan_passes(self):
        code, out = run("ac_trace.py", "--run", str(self.setup_run()))
        self.assertEqual(code, 0, out)

    def test_brief_without_criteria_fails(self):
        r = self.setup_run(brief="# Goal\n\n## Acceptance criteria\n<!-- - **AC-1** (stated): template -->\n")
        code, out = run("ac_trace.py", "--run", str(r))
        self.assertEqual(code, 1)
        self.assertIn("defines no acceptance criteria", out)

    def test_untagged_criterion_fails(self):
        r = self.setup_run(brief=BRIEF_OK.replace("**AC-2** (inferred)", "**AC-2**"))
        code, out = run("ac_trace.py", "--run", str(r))
        self.assertEqual(code, 1)
        self.assertIn("AC-2 is not tagged", out)

    def test_an_amended_tag_counts(self):
        r = self.setup_run(brief=BRIEF_OK.replace("**AC-2** (inferred)", "**AC-2** (stated, amended (owner, 2026-11-14))"))
        code, out = run("ac_trace.py", "--run", str(r))
        self.assertEqual(code, 0, out)

    def test_a_criterion_only_a_deferred_package_serves_is_deferred_not_unserved(self):
        r = self.setup_run(serves="AC-1")
        (r / "work-packages" / "WP-02-held.md").write_text(
            WP.format(serves="AC-2", flag=FLAG_ON).replace("id: WP-01\n", "id: WP-02\nstatus: deferred\n")
            .replace("WP-01", "WP-02"), encoding="utf-8")
        code, out = run("ac_trace.py", "--run", str(r))
        self.assertEqual(code, 0, out)
        self.assertIn("AC-2: WP-02-held.md (deferred)  -> deferred", out)
        code, out = run("ac_trace.py", "--run", str(r), "--require-evidence")
        self.assertNotIn("AC-2 has no report", out)
        self.assertNotIn("WP-02.1", out)

    def test_unserved_and_unknown_criteria_fail(self):
        r = self.setup_run(serves="AC-1, AC-9")
        code, out = run("ac_trace.py", "--run", str(r))
        self.assertEqual(code, 1)
        self.assertIn("AC-2 is not served", out)
        self.assertIn("serves AC-9, which brief.md does not define", out)

    def test_evidence_required_for_every_criterion(self):
        r = self.setup_run()
        (self.root / "src").mkdir()
        (self.root / "src" / "Mapper.cs").write_text("// line\n" * 10, encoding="utf-8")
        (self.root / "src" / "PullListTests.cs").write_text("void PullList_ListsUnsigned() {}\n", encoding="utf-8")
        rows = "| AC-1 | met | test PullList_ListsUnsigned |\n| AC-2 | met | |\n| WP-01.1 | met | src/Mapper.cs:10 |"
        (r / "reports" / "WP-01.implementer.md").write_text(REPORT.format(rows=rows), encoding="utf-8")
        code, out = run("ac_trace.py", "--run", str(r), "--require-evidence")
        self.assertEqual(code, 1)
        self.assertIn("AC-2 has no report marking it met with evidence that resolves", out)
        (r / "runner" / "ci-1.json").write_text(json.dumps({"result": "pass"}), encoding="utf-8")
        rows = rows.replace("| AC-2 | met | |", "| AC-2 | met | runner/ci-1.json |")
        (r / "reports" / "WP-01.implementer.md").write_text(REPORT.format(rows=rows), encoding="utf-8")
        code, out = run("ac_trace.py", "--run", str(r), "--require-evidence")
        self.assertEqual(code, 0, out)

    def test_evidence_that_does_not_resolve_fails(self):
        r = self.setup_run()
        (self.root / "src").mkdir()
        (self.root / "src" / "Mapper.cs").write_text("// line\n" * 3, encoding="utf-8")
        (r / "runner" / "ci-1.json").write_text(json.dumps({"result": "fail"}), encoding="utf-8")
        rows = ("| AC-1 | met | trust me |\n| AC-2 | met | runner/ci-1.json |\n"
                "| WP-01.1 | met | src/Mapper.cs:10 |")
        (r / "reports" / "WP-01.implementer.md").write_text(REPORT.format(rows=rows), encoding="utf-8")
        code, out = run("ac_trace.py", "--run", str(r), "--require-evidence")
        self.assertEqual(code, 1)
        self.assertIn("AC-1 has no report marking it met with evidence that resolves", out)
        self.assertIn("names no path:line, path#Symbol, Runner summary, test or file", out)
        self.assertIn("runner/ci-1.json has result fail", out)
        self.assertNotIn("past the end", out)

    def test_a_moved_line_still_resolves_and_a_symbol_must_appear(self):
        r = self.setup_run()
        (self.root / "src").mkdir()
        (self.root / "src" / "Mapper.cs").write_text("class Mapper {\n  int Map() => 1;\n}\n", encoding="utf-8")
        rows = ("| AC-1 | met | src/Mapper.cs:40 (the line moved) |\n| AC-2 | met | `src/Mapper.cs#Map` |\n"
                "| WP-01.1 | met | src/Mapper.cs#Unmap |")
        (r / "reports" / "WP-01.implementer.md").write_text(REPORT.format(rows=rows), encoding="utf-8")
        code, out = run("ac_trace.py", "--run", str(r), "--require-evidence")
        self.assertNotIn("AC-1 has no report", out)
        self.assertNotIn("AC-2 has no report", out)
        self.assertIn("Unmap does not appear in src/Mapper.cs", out)

    def test_a_validator_not_met_overrides_the_authors_met(self):
        r = self.setup_run()
        (self.root / "src").mkdir()
        (self.root / "src" / "Mapper.cs").write_text("// line\n" * 10, encoding="utf-8")
        rows = "| AC-1 | met | src/Mapper.cs:1 |\n| AC-2 | met | src/Mapper.cs:2 |\n| WP-01.1 | met | src/Mapper.cs:3 |"
        (r / "reports" / "WP-01.implementer.md").write_text(REPORT.format(rows=rows), encoding="utf-8")
        self.assertEqual(run("ac_trace.py", "--run", str(r), "--require-evidence")[0], 0)
        (r / "reports" / "WP-01.validator.implementer.md").write_text(
            REPORT.format(rows="| AC-2 | not met | the sort ignores nulls |"), encoding="utf-8")
        code, out = run("ac_trace.py", "--run", str(r), "--require-evidence")
        self.assertEqual(code, 1)
        self.assertIn("AC-2 is marked not met by WP-01.validator.implementer.md", out)

    def test_a_validators_partial_waits_for_a_validators_met(self):
        r = self.setup_run()
        (self.root / "src").mkdir()
        (self.root / "src" / "Mapper.cs").write_text("// line\n" * 10, encoding="utf-8")
        rows = "| AC-1 | met | src/Mapper.cs:1 |\n| AC-2 | met | src/Mapper.cs:2 |\n| WP-01.1 | met | src/Mapper.cs:3 |"
        for name, text in (("implementer", rows), ("validator.implementer", "| AC-2 | partial | its test comes next |"),
                           ("tester", "| AC-2 | met | src/Mapper.cs:4 |")):
            (r / "reports" / f"WP-01.{name}.md").write_text(REPORT.format(rows=text), encoding="utf-8")
        code, out = run("ac_trace.py", "--run", str(r), "--require-evidence")
        self.assertEqual(code, 1, out)  # the authors' own met never clears it
        self.assertIn("AC-2 is marked partial by WP-01.validator.implementer.md", out)
        (r / "reports" / "WP-01.validator.tester.md").write_text(
            REPORT.format(rows="| AC-2 | met | src/Mapper.cs:4 |"), encoding="utf-8")
        code, out = run("ac_trace.py", "--run", str(r), "--require-evidence")
        self.assertEqual(code, 0, out)


class DocsCheckTests(TempRepo):
    def setUp(self):
        super().setUp()
        (self.root / "src" / "Mappers").mkdir(parents=True)
        (self.root / "src" / "Mappers" / "CardMapper.cs").write_text("class CardMapper {}", encoding="utf-8")
        (self.root / ".fyzxsflow" / "docs" / "segments").mkdir(parents=True)
        self.modes = {m: {"steps": [{"name": "x", "run": "echo"}]} for m in ("quick", "ci", "extreme")}
        self.write_cfg()

    def write_cfg(self):
        (self.root / ".fyzxsflow" / "config.json").write_text(
            json.dumps({"docs": {"pack_budget_kb": 1}, "modes": self.modes}), encoding="utf-8")

    def write_profile(self, database="yes (Postgres)", api="no"):
        (self.root / ".fyzxsflow" / "profile.md").write_text(
            f"## Surfaces\n| Surface | Present | Docs |\n|---|---|---|\n| API | {api} | |\n| Database | {database} | |\n",
            encoding="utf-8")

    def test_capabilities_required_by_surfaces(self):
        self.write_segment("ok")
        self.write_profile()
        code, out = run("docs_check.py", "--root", str(self.root))
        self.assertEqual(code, 1)
        for mode in ("db-migrate", "db-verify", "db-reset", "seed"):
            self.assertIn(f"no '{mode}' mode", out)
        self.modes.update({"db-migrate": {"steps": [{"name": "m", "run": "echo"}]},
                           "db-verify": {"steps": [{"name": "v", "run": "echo"}]},
                           "db-reset": {"steps": [{"name": "r", "run": "echo"}]},
                           "seed": {"not_applicable": "proofs use fixtures only"}})
        self.write_cfg()
        code, out = run("docs_check.py", "--root", str(self.root))
        self.assertIn("'db-reset' must be marked", out)
        self.modes["db-reset"]["destructive"] = True
        self.write_cfg()
        self.assertEqual(run("docs_check.py", "--root", str(self.root))[0], 0)

    def test_unlabelled_destructive_step_warns_and_unresolved_fails_strict(self):
        self.write_segment("ok")
        self.modes["extreme"]["steps"].append({"name": "db-from-empty", "run": "reset-database.ps1"})
        self.modes["extreme"]["steps"].append({"name": "seed-after-reset", "run": "dotnet run --project Ingest"})
        self.modes["ci"]["steps"].append({"name": "lint", "run": "UNRESOLVED: lint command"})
        self.write_cfg()
        code, out = run("docs_check.py", "--root", str(self.root))
        self.assertEqual(code, 0, out)
        self.assertIn("step 'db-from-empty' looks destructive", out)
        self.assertNotIn("step 'seed-after-reset' looks destructive", out)  # the name says reset; the command doesn't
        self.assertIn("step 'lint' is UNRESOLVED", out)
        self.assertEqual(run("docs_check.py", "--root", str(self.root), "--strict")[0], 1)

    def write_segment(self, body, paths="src/Mappers/**", pack=None):
        fm = f'---\npaths:\n  - "{paths}"\n'
        if pack:
            fm += "pack:\n" + "".join(f"  - {p}\n" for p in pack)
        fm += "---\n"
        (self.root / ".fyzxsflow" / "docs" / "segments" / "mapper.md").write_text(fm + body, encoding="utf-8")

    def test_passes_when_paths_exist(self):
        self.write_segment("Example: `src/Mappers/CardMapper.cs:1`. Run `--quick --scope x`.")
        code, out = run("docs_check.py", "--root", str(self.root))
        self.assertEqual(code, 0, out)

    def test_missing_cited_path_fails(self):
        self.write_segment("Example: `src/Mappers/GoneMapper.cs`.")
        code, out = run("docs_check.py", "--root", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("GoneMapper.cs", out)

    def test_dead_glob_fails(self):
        self.write_segment("ok", paths="src/GraphQL/**")
        code, out = run("docs_check.py", "--root", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("matches no tracked file", out)

    def test_pack_over_budget_fails(self):
        (self.root / "big.md").write_text("x" * 2048, encoding="utf-8")
        self.write_segment("ok", pack=["big.md"])
        code, out = run("docs_check.py", "--root", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("over the 1 KB budget", out)

    def test_pack_size_is_unlimited_unless_the_project_sets_a_budget(self):
        (self.root / "big.md").write_text("x" * 200_000, encoding="utf-8")
        self.write_segment("ok", pack=["big.md"])
        (self.root / ".fyzxsflow" / "config.json").write_text(
            json.dumps({"docs": {"host_pointers": ["claude"]}, "modes": self.modes}), encoding="utf-8")
        code, out = run("docs_check.py", "--root", str(self.root))
        self.assertEqual(code, 0, out)
        self.assertNotIn("budget", out)
        self.write_segment("ok", pack=["missing.md"])  # a pack file that doesn't exist still fails
        self.assertIn("pack file `missing.md` does not exist", run("docs_check.py", "--root", str(self.root))[1])

    def test_unresolved_in_a_comment_is_not_unresolved(self):
        self.write_segment("<!-- leave UNRESOLVED when unknown -->\nProvider: LaunchDarkly")
        self.assertEqual(run("docs_check.py", "--root", str(self.root), "--strict")[0], 0)

    def test_unresolved_warns_unless_strict(self):
        self.write_segment("Provider: UNRESOLVED")
        self.assertEqual(run("docs_check.py", "--root", str(self.root))[0], 0)
        self.assertEqual(run("docs_check.py", "--root", str(self.root), "--strict")[0], 1)

    def test_planned_doc_and_config_warn_until_confirmed_and_fail_strict(self):
        # Greenfield: the docs describe code that doesn't exist yet.
        seg = self.root / ".fyzxsflow" / "docs" / "segments" / "mapper.md"
        seg.write_text('---\nstatus: planned\npaths:\n  - "src/Api/**"\n---\n# Segment: API\n'
                       "Canonical example once written: `src/Api/HealthController.cs`.\n", encoding="utf-8")
        self.modes["ci"]["steps"][0]["planned"] = True
        self.write_cfg()
        code, out = run("docs_check.py", "--root", str(self.root))
        self.assertEqual(code, 0, out)
        self.assertIn("WARN .fyzxsflow/docs/segments/mapper.md: status planned, not yet confirmed against the code", out)
        self.assertIn("WARN .fyzxsflow/docs/segments/mapper.md: glob `src/Api/**` matches no tracked file yet", out)
        self.assertIn("WARN .fyzxsflow/docs/segments/mapper.md: cites `src/Api/HealthController.cs`, which does not "
                      "exist yet", out)
        self.assertIn("WARN config.json: mode 'ci' step 'x' is planned, not yet proven", out)
        code, out = run("docs_check.py", "--root", str(self.root), "--strict")
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL .fyzxsflow/docs/segments/mapper.md: status planned", out)
        self.assertIn("FAIL config.json: mode 'ci' step 'x' is planned", out)

    def test_a_confirmed_doc_gets_no_planned_leniency(self):
        seg = self.root / ".fyzxsflow" / "docs" / "segments" / "mapper.md"
        seg.write_text('---\nstatus: confirmed\npaths:\n  - "src/Api/**"\n---\n# Segment: API\n', encoding="utf-8")
        code, out = run("docs_check.py", "--root", str(self.root))
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL .fyzxsflow/docs/segments/mapper.md: glob `src/Api/**` matches no tracked file", out)

    def test_e2e_modes_warn_when_absent_and_must_declare_their_network(self):
        self.write_segment("ok")
        code, out = run("docs_check.py", "--root", str(self.root), "--strict")
        self.assertEqual(code, 0, out)  # absent e2e modes are a warning even with --strict: e2e is opt-in
        self.assertIn("WARN config.json: no 'e2e-airplane' mode", out)
        self.modes["e2e-airplane"] = {"steps": [{"name": "e2e", "run": "npx playwright test"}]}
        self.modes["e2e-connected"] = {"not_applicable": "no approved external services"}
        self.write_cfg()
        code, out = run("docs_check.py", "--root", str(self.root))
        self.assertEqual(code, 1, out)
        self.assertIn("mode 'e2e-airplane' must declare \"network\": \"airplane\"", out)
        self.modes["e2e-airplane"]["network"] = "airplane"
        self.write_cfg()
        self.assertEqual(run("docs_check.py", "--root", str(self.root))[0], 0)

    def test_e2e_ready_needs_a_defined_e2e_mode(self):
        self.write_segment("ok")
        self.modes["e2e-airplane"] = {"not_applicable": "not set up yet"}
        self.write_cfg()
        (self.root / ".fyzxsflow" / "e2e.md").write_text("Status: ready\n", encoding="utf-8")
        code, out = run("docs_check.py", "--root", str(self.root))
        self.assertEqual(code, 1, out)
        self.assertIn("e2e.md says Status: ready", out)


class RunnerTests(TempRepo):
    def write_config(self, steps, **mode):
        cfg = {"modes": {"quick": dict(steps=steps, **mode)}}
        (self.root / ".fyzxsflow").mkdir(exist_ok=True)
        (self.root / ".fyzxsflow" / "config.json").write_text(json.dumps(cfg), encoding="utf-8")

    def step(self, name, code, text="hello"):
        return {"name": name, "run": f'"{PY}" -I -c "print(\'{text} {{scope}}\'); raise SystemExit({code})"'}

    def test_all_pass(self):
        self.write_config([self.step("build", 0), self.step("test", 0)])
        r = self.new_run()
        code, out = run("runner.py", "quick", "--run", str(r), "--scope", "Lib.Cards", "--root", str(self.root))
        self.assertEqual(code, 0, out)
        self.assertIn("result=pass", out)
        summary_file = next((r / "runner").glob("*.json"))
        self.assertNotIn(b"\r\n", summary_file.read_bytes())  # LF on every platform
        summary = json.loads(summary_file.read_text(encoding="utf-8"))
        self.assertEqual([s["exit"] for s in summary["steps"]], [0, 0])
        log = pathlib.Path(summary["steps"][0]["log"]).read_text(encoding="utf-8")
        self.assertIn("hello Lib.Cards", log)

    def test_failure_stops_and_reports_skipped(self):
        self.write_config([self.step("build", 3), self.step("test", 0)])
        r = self.new_run()
        code, out = run("runner.py", "quick", "--run", str(r), "--root", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("build exit=3", out)
        self.assertIn("test skipped", out)

    def test_judges_by_exit_code_not_text(self):
        self.write_config([self.step("test", 1, text="All tests passed")])
        r = self.new_run()
        code, out = run("runner.py", "quick", "--run", str(r), "--root", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("result=fail", out)

    def test_destructive_steps_refused_before_anything_runs(self):
        marker = (self.root / "ran.txt").as_posix()
        touch = f'"{PY}" -I -c "open(\'{marker}\', \'w\').write(\'x\')"'
        self.write_config([{"name": "migrate", "run": touch}, dict(self.step("reset", 0), destructive=True)])
        code, out = run("runner.py", "quick", "--root", str(self.root))
        self.assertEqual(code, 3, out)
        self.assertIn("destructive steps (reset)", out)
        self.assertFalse((self.root / "ran.txt").exists())  # the safe step did not run either
        code, out = run("runner.py", "quick", "--root", str(self.root), "--allow-destructive")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.root / "ran.txt").exists())

    def test_owner_allowed_destructive_mode_and_not_applicable(self):
        self.write_config([dict(self.step("reset", 0), destructive=True)], allow_destructive=True)
        self.assertEqual(run("runner.py", "quick", "--root", str(self.root))[0], 0)
        self.write_config([self.step("x", 1)], not_applicable="no database in this repo")
        code, out = run("runner.py", "quick", "--root", str(self.root))
        self.assertEqual(code, 0)
        self.assertIn("does not apply to this repo", out)

    def test_unknown_mode_is_config_error(self):
        self.write_config([self.step("build", 0)])
        self.assertEqual(run("runner.py", "extreme", "--root", str(self.root))[0], 2)

    def test_output_checks_fail_a_step_that_exits_zero(self):
        lossy = dict(self.step("ingest", 0, text="done: 120 ok, 4202 failed"), fail_if_output=r"\b[1-9][0-9]* failed")
        self.write_config([lossy, self.step("after", 0)])
        r = self.new_run()
        code, out = run("runner.py", "quick", "--run", str(r), "--root", str(self.root))
        self.assertEqual(code, 1, out)
        self.assertIn("ingest exit=0", out)
        self.assertIn("FAILED CHECK: output matched fail_if_output", out)
        self.assertIn("after skipped", out)
        clean = dict(self.step("ingest", 0, text="done: 120 ok, 0 failed"), fail_if_output=r"\b[1-9][0-9]* failed",
                     expect_output=r"[0-9]+ ok")
        self.write_config([clean])
        self.assertEqual(run("runner.py", "quick", "--root", str(self.root))[0], 0)
        self.write_config([dict(self.step("ingest", 0, text="nothing"), expect_output=r"[0-9]+ ok")])
        code, out = run("runner.py", "quick", "--root", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("no output line matched expect_output", out)

    def test_timeout_stops_the_whole_process_tree(self):
        pidfile = self.root / "grandchild.pid"
        script = self.root / "spawn.py"
        script.write_text(
            "import subprocess, sys\n"
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
            f"open(r'{pidfile}', 'w').write(str(p.pid))\n"
            "p.wait()\n", encoding="utf-8")
        self.write_config([{"name": "hang", "run": f'"{PY}" -I "{script}"', "timeout_s": 3}])
        code, out = run("runner.py", "quick", "--root", str(self.root))
        self.assertEqual(code, 1, out)
        self.assertIn("hang exit=124", out)
        sys.path.insert(0, str(ENGINE))
        from runner import pid_alive
        pid = int(pidfile.read_text(encoding="utf-8"))
        for _ in range(20):  # the OS may take a moment to reap it
            if not pid_alive(pid):
                break
            import time
            time.sleep(0.25)
        self.assertFalse(pid_alive(pid), "the grandchild outlived the timed-out step")

    def test_a_held_lock_refuses_and_a_stale_one_is_taken_over(self):
        import os
        self.write_config([self.step("migrate", 0)], lock="local-db")
        locks = self.root / ".fyzxsflow" / "runs" / "_adhoc" / "locks"
        locks.mkdir(parents=True)
        (locks / "local-db.json").write_text(json.dumps({"pid": os.getpid(), "mode": "seed", "since": "now"}),
                                             encoding="utf-8")
        code, out = run("runner.py", "quick", "--root", str(self.root))
        self.assertEqual(code, 4, out)
        self.assertIn("lock 'local-db' is held by mode 'seed'", out)
        dead = subprocess.run([PY, "-c", "import os; print(os.getpid())"], capture_output=True, text=True).stdout
        (locks / "local-db.json").write_text(json.dumps({"pid": int(dead), "mode": "seed"}), encoding="utf-8")
        code, out = run("runner.py", "quick", "--root", str(self.root))
        self.assertEqual(code, 0, out)
        self.assertFalse((locks / "local-db.json").exists())  # released after the run

    def test_summary_records_the_tested_commit_and_dirty_state(self):
        for a in (["init", "-q", "-b", "main"], ["config", "user.name", "T"], ["config", "user.email", "t@x"]):
            subprocess.run(["git", *a], cwd=self.root, check=True)
        self.write_config([self.step("build", 0)])
        (self.root / "app.txt").write_text("v1", encoding="utf-8")
        subprocess.run(["git", "add", "app.txt"], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=self.root, check=True)
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.root, capture_output=True, text=True).stdout.strip()
        r = self.new_run()  # the run folder itself is not product code
        run("runner.py", "quick", "--run", str(r), "--root", str(self.root))
        first = json.loads(sorted((r / "runner").glob("*.json"))[-1].read_text(encoding="utf-8"))
        self.assertEqual((first["commit"], first["dirty"]), (head, False))
        (self.root / "app.txt").write_text("v2", encoding="utf-8")
        run("runner.py", "quick", "--run", str(r), "--root", str(self.root))
        second = json.loads(sorted((r / "runner").glob("*.json"))[-1].read_text(encoding="utf-8"))
        self.assertTrue(second["dirty"])

    def test_a_path_scope_resolves_a_bare_name_or_fails_before_building(self):
        self.write_config([self.step("build", 0)], scope_kind="path")
        r = self.new_run()
        (self.root / "src" / "Orders.Api").mkdir(parents=True)
        (self.root / "src" / "Orders.Api" / "Orders.Api.csproj").write_text("<Project/>", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "src"], cwd=self.root, check=True)
        code, out = run("runner.py", "quick", "--run", str(r), "--scope", "Orders.Api", "--root", str(self.root))
        self.assertEqual(code, 0, out)
        self.assertIn("scope Orders.Api -> src/Orders.Api/Orders.Api.csproj", out)
        code, out = run("runner.py", "quick", "--run", str(r), "--scope", "Nope", "--root", str(self.root))
        self.assertEqual(code, 2)
        self.assertIn("pass a path", out)

    def test_bare_run_id_resolves_under_active(self):
        self.write_config([self.step("build", 0)])
        r = self.new_run()
        code, out = run("runner.py", "quick", "--run", r.name, "--root", str(self.root))
        self.assertEqual(code, 0, out)
        self.assertTrue(list((r / "runner").glob("quick-*.json")))
        code, out = run("runner.py", "quick", "--run", "no-such-run", "--root", str(self.root))
        self.assertNotEqual(code, 0)
        self.assertIn("not a run id under", out)


if __name__ == "__main__":
    unittest.main()
