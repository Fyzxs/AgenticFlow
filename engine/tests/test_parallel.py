"""Tests for parallel work: engine/waves.py, engine/lanes.py, run.py new --worktree, and shared Runner locks."""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ENGINE = pathlib.Path(__file__).resolve().parent.parent
PY = sys.executable
sys.path.insert(0, str(ENGINE))
import runner  # noqa: E402

WP = """---
id: {id}
segment: {seg}
status: planned
depends_on: [{deps}]
blocks: []
---

# {id} — {seg}

## Acceptance criteria
- **{id}.1**: works

## Scope
{scope}

## Series reasons
{reasons}

## Done check
- Runner: `--{mode} --scope project`
"""


class ParallelBase(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="fyzxsflow-parallel-"))
        self.root = self.tmp / "repo"
        self.root.mkdir()
        for args in (["init", "-q", "-b", "main"], ["config", "user.name", "T"], ["config", "user.email", "t@x"]):
            self.git(*args)
        (self.root / "src").mkdir()
        for name in ("a.py", "b.py", "c.py", "d.py", "shared.py"):
            (self.root / "src" / name).write_text(f"# {name}\n", encoding="utf-8")
        cfg = {"build": {"max_parallel": 3},
               "modes": {"quick": {"steps": [{"name": "t", "run": "true"}]},
                         "db": {"lock": "local-db", "steps": [{"name": "t", "run": "true"}]}}}
        (self.root / ".fyzxsflow").mkdir()
        (self.root / ".fyzxsflow" / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        self.run = self.root / ".fyzxsflow" / "runs" / "active" / "20261112-000000-x"
        (self.run / "work-packages").mkdir(parents=True)
        (self.run / "input.md").write_text("---\nrun: x\n---\nx\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.root, capture_output=True, text=True)

    def py(self, script, *args, cwd=None):
        proc = subprocess.run([PY, "-I", str(ENGINE / script), *args], cwd=cwd or self.root, capture_output=True,
                              text=True)
        return proc.returncode, proc.stdout + proc.stderr

    def wp(self, wp_id, files, deps=(), reasons=None, mode="quick"):
        scope = "\n".join(f"- change: `{f}`" for f in files)
        reasons = reasons if reasons is not None else {d: "contract" for d in deps}
        (self.run / "work-packages" / f"{wp_id}-x.md").write_text(WP.format(
            id=wp_id, seg="s", deps=", ".join(deps), scope=scope, mode=mode,
            reasons="\n".join(f"- {d}: {r} — because" for d, r in reasons.items())), encoding="utf-8")

    def commit_all(self, msg="plan"):
        self.git("add", "-A")
        self.git("commit", "-qm", msg)

    def plan(self):
        self.wp("WP-01", ["src/a.py"])
        self.wp("WP-02", ["src/b.py"])
        self.wp("WP-03", ["src/c.py"])
        self.wp("WP-04", ["src/d.py"], deps=["WP-01", "WP-02"])


class WavesTests(ParallelBase):
    def waves(self):
        return self.py("waves.py", "check", "--run", str(self.run))

    def test_independent_packages_share_a_wave_and_a_dependent_one_follows(self):
        self.plan()
        code, out = self.waves()
        self.assertEqual(code, 0, out)
        self.assertIn("wave 1: WP-01, WP-02, WP-03 (parallel, 3 at a time) | wave 2: WP-04", out)

    def test_a_large_run_is_a_warning_not_a_failure(self):
        for i in range(1, 32):
            self.wp(f"WP-{i:02d}", [f"src/f{i}.py"])
        code, out = self.waves()
        self.assertEqual(code, 0, out)
        self.assertIn("warning: 31 packages in one run (more than 30)", out)
        self.assertIn("one run per feature group", out)

    def test_every_series_edge_needs_a_known_reason(self):
        self.plan()
        self.wp("WP-04", ["src/d.py"], deps=["WP-01", "WP-02"], reasons={"WP-01": "contract"})
        code, out = self.waves()
        self.assertEqual(code, 1)
        self.assertIn("WP-04: depends_on WP-02 with no reason", out)
        self.wp("WP-04", ["src/d.py"], deps=["WP-01"], reasons={"WP-01": "vibes"})
        self.assertIn("series reason 'vibes'", self.waves()[1])

    def test_two_packages_of_one_wave_may_not_change_the_same_file(self):
        self.wp("WP-01", ["src/a.py", "src/shared.py"])
        self.wp("WP-02", ["src/b.py", "src/shared.py"])
        code, out = self.waves()
        self.assertEqual(code, 1)
        self.assertIn("groups WP-01 and WP-02 may build at the same time but both change src/shared.py", out)
        self.wp("WP-02", ["src/b.py", "src/shared.py"], deps=["WP-01"], reasons={"WP-01": "same file"})
        self.assertEqual(self.waves()[0], 0)

    def test_cycles_and_unknown_dependencies_fail(self):
        self.wp("WP-01", ["src/a.py"], deps=["WP-02"])
        self.wp("WP-02", ["src/b.py"], deps=["WP-01"])
        self.wp("WP-03", ["src/c.py"], deps=["WP-09"])
        out = self.waves()[1]
        self.assertIn("dependency cycle among: WP-01, WP-02", out)
        self.assertIn("WP-03: depends_on WP-09, which is not a package", out)

    def test_a_shared_runner_lock_is_a_warning_not_a_failure(self):
        self.wp("WP-01", ["src/a.py"], mode="db")
        self.wp("WP-02", ["src/b.py"], mode="db")
        code, out = self.waves()
        self.assertEqual(code, 0, out)
        self.assertIn("warning: lock local-db: 2 groups' done-checks queue one at a time when their lanes overlap "
                      "(WP-01, WP-02)", out)

    def test_one_warning_per_lock_naming_every_group_and_pairs_on_request(self):
        for wp, f in (("WP-01", "src/a.py"), ("WP-02", "src/b.py"), ("WP-03", "src/c.py")):
            self.wp(wp, [f], mode="db")
        code, out = self.waves()
        self.assertEqual(code, 0, out)
        self.assertEqual([l for l in out.splitlines() if l.startswith("warning")],
                         ["warning: lock local-db: 3 groups' done-checks queue one at a time when their lanes "
                          "overlap (WP-01, WP-02, WP-03)"])
        self.assertNotIn("may build at the same time", out)
        verbose = self.py("waves.py", "check", "--run", str(self.run), "--verbose")[1]
        self.assertEqual(verbose.count("  lock local-db:"), 3)
        data = json.loads(self.py("waves.py", "check", "--run", str(self.run), "--json")[1])
        self.assertEqual(len(data["lock_pairs"]), 3)

    def test_a_dependency_chain_sharing_a_lock_is_no_warning(self):
        self.wp("WP-01", ["src/a.py"], mode="db")
        self.wp("WP-02", ["src/b.py"], deps=["WP-01"], mode="db")
        self.assertNotIn("warning", self.waves()[1])

    def test_a_pair_with_a_done_group_is_neither_a_lock_warning_nor_a_file_problem(self):
        self.wp("WP-01", ["src/a.py", "src/shared.py"], mode="db")
        self.wp("WP-02", ["src/b.py", "src/shared.py"], mode="db")
        self.done("WP-01")
        code, out = self.waves()
        self.assertEqual(code, 0, out)
        self.assertNotIn("warning", out)
        self.assertIn("info (done or deferred packages, left as they are): groups WP-01 and WP-02", out)

    def test_a_lock_is_seen_when_the_done_check_names_the_mode_in_prose(self):
        self.wp("WP-01", ["src/a.py"], mode="quick")
        self.wp("WP-02", ["src/b.py"], mode="quick")
        for wp in ("WP-01", "WP-02"):
            f = self.run / "work-packages" / f"{wp}-x.md"
            f.write_text(f.read_text(encoding="utf-8").replace("- Runner: `--quick --scope project`", "- `db` passes"),
                         encoding="utf-8")
        self.assertIn("warning: lock local-db: 2 groups' done-checks queue one at a time", self.waves()[1])

    def done(self, wp_id):
        f = next((self.run / "work-packages").glob(f"{wp_id}-*.md"))
        f.write_text(f.read_text(encoding="utf-8").replace("status: planned", "status: done"), encoding="utf-8")

    def test_problems_naming_only_done_packages_are_info(self):
        self.wp("WP-01", ["src/a.py"])
        self.wp("WP-02", ["src/b.py"], deps=["WP-01"], reasons={})
        self.done("WP-01")
        self.done("WP-02")
        self.wp("WP-03", ["src/c.py"], deps=["WP-02"])
        code, out = self.waves()
        self.assertEqual(code, 0, out)
        self.assertIn("info (done or deferred packages, left as they are): WP-02: depends_on WP-01 with no reason", out)

    def test_a_package_whose_dependencies_are_done_is_in_the_first_wave(self):
        self.wp("WP-01", ["src/a.py"])
        self.wp("WP-02", ["src/b.py"], deps=["WP-01"])
        self.wp("WP-03", ["src/c.py"], deps=["WP-02"])
        self.wp("WP-04", ["src/d.py"], deps=["WP-01"])
        self.done("WP-01")
        self.done("WP-02")
        code, out = self.waves()
        self.assertIn("done: WP-01, WP-02", out)
        self.assertIn("wave 1: WP-03, WP-04 (parallel, 2 at a time)", out)

    def test_related_packages_share_a_group_and_may_share_files(self):
        self.wp("WP-01", ["src/shared.py"])
        self.wp("WP-02", ["src/shared.py"], deps=["WP-01"])
        for wp in ("WP-01", "WP-02"):
            f = self.run / "work-packages" / f"{wp}-x.md"
            f.write_text(f.read_text(encoding="utf-8").replace("status: planned", "status: planned\npr_group: export"),
                         encoding="utf-8")
        code, out = self.waves()
        self.assertEqual(code, 0, out)
        self.assertIn("group export: WP-01, WP-02; after nothing", out)


FAKE_GH = """#!/bin/sh
echo "gh $*" >> "{log}"
case "$1 $2" in
  "pr create") n=$(( $(cat "{counter}" 2>/dev/null || echo 0) + 1 )); echo $n > "{counter}"
               echo "https://github.com/acme/shop/pull/$n" ;;
  "pr view") cat "{state}/$3" 2>/dev/null || echo '{{"state": "OPEN", "isDraft": true}}' ;;
esac
exit 0
"""


class GroupNameTests(ParallelBase):
    def test_a_named_group_keeps_its_case_like_the_default(self):
        self.plan()
        f = self.run / "work-packages" / "WP-03-x.md"
        f.write_text(f.read_text(encoding="utf-8").replace("status: planned", "status: planned\npr_group: WP-03"),
                     encoding="utf-8")
        code, out = self.py("waves.py", "check", "--run", str(self.run), "--json")
        self.assertIn("WP-03", json.loads(out)["groups"])


class LanesTests(ParallelBase):
    def lanes(self, *args):
        return self.py("lanes.py", *args, "--run", str(self.run))

    def build_in(self, path, rel, text):
        (pathlib.Path(path) / rel).write_text(text, encoding="utf-8")
        self.git("add", rel, cwd=path)
        self.git("commit", "-qm", f"work on {rel}", cwd=path)

    def opened(self, out):
        return {l.split()[1]: l.split()[2] for l in out.splitlines() if l.startswith("lane ")}

    def cap(self, n):
        cfg = json.loads((self.root / ".fyzxsflow" / "config.json").read_text())
        cfg["build"]["max_parallel"] = n
        (self.root / ".fyzxsflow" / "config.json").write_text(json.dumps(cfg), encoding="utf-8")

    def test_local_mode_starts_each_group_as_soon_as_its_dependencies_merge(self):
        self.plan()
        self.cap(2)
        self.git("switch", "-q", "-c", "fyzxsflow/run")
        self.commit_all()
        code, out = self.lanes("open")
        self.assertEqual(code, 0, out)
        lanes = self.opened(out)
        self.assertEqual(sorted(lanes), ["WP-01", "WP-02"])
        self.assertIn("queued WP-03", out)
        self.assertIn("waiting WP-04 on WP-01, WP-02", out)
        ship = self.py("run.py", "ship-check", str(self.run))[1]
        self.assertIn("group-prs        open      NO  not yet completed into the run branch: WP-01 (open)", ship)
        self.build_in(lanes["WP-01"], "src/a.py", "# a, built\n")
        self.build_in(lanes["WP-02"], "src/b.py", "# b, built\n")
        code, out = self.lanes("merge")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.split(), ["merged", "WP-01", "merged", "WP-02"])
        lanes = self.opened(self.lanes("open")[1])
        self.assertEqual(sorted(lanes), ["WP-03", "WP-04"])  # WP-04 doesn't wait for WP-03's wave
        self.build_in(lanes["WP-04"], "src/d.py", "# d\n")
        self.build_in(lanes["WP-03"], "src/c.py", "# c\n")
        self.assertEqual(self.lanes("merge")[0], 0)
        self.assertIn("build(20261112-000000-x): WP-04", self.git("log", "--format=%s").stdout)
        self.assertIn("group-prs        completed ok  4 group(s) completed",
                      self.py("run.py", "ship-check", str(self.run))[1])
        code, out = self.lanes("close")
        self.assertEqual(out.count("closed"), 4, out)
        self.assertEqual(len(self.git("worktree", "list").stdout.splitlines()), 1)

    def test_a_lane_records_what_it_may_change_and_the_hook_holds_makers_to_it(self):
        self.plan()
        self.git("switch", "-q", "-c", "fyzxsflow/run")
        self.commit_all()
        lanes = self.opened(self.lanes("open")[1])
        lane = pathlib.Path(lanes["WP-01"])
        self.assertEqual(self.git("status", "--porcelain", cwd=lane).stdout, "")  # the record isn't in the tree
        sys.path.insert(0, str(ENGINE))
        import lane_resolve
        info = lane_resolve.find(lane / "src" / "new.py")
        self.assertEqual((info["group"], info["packages"], info["owns"]), ("WP-01", ["WP-01"], ["src/a.py"]))
        self.assertIsNone(lane_resolve.find(self.root / "src" / "a.py"))  # the run's own checkout is no lane
        hook = ENGINE / "hooks" / "orchestrator_guard_claude.py"

        def write(path, who="implementer"):
            payload = {"tool_name": "Write", "tool_input": {"file_path": str(path)}, "cwd": str(lane),
                       "agent_id": "a1", "agent_type": who}
            return subprocess.run([sys.executable, "-I", "-B", str(hook)], input=json.dumps(payload),
                                  capture_output=True, text=True)
        self.assertEqual(write(lane / "src" / "a.py").returncode, 0)
        self.assertEqual(write(lane / ".fyzxsflow/runs/active/r/reports/WP-01.implementer.md").returncode, 0)
        blocked = write(lane / "src" / "b.py")
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("outside the scope of lane WP-01", blocked.stderr)
        self.assertIn("scope-request", blocked.stderr)
        self.assertEqual(write(lane / "src" / "b.py", who="docs-gardener").returncode, 0)  # not a maker
        code, out = self.lanes("grant", "--group", "WP-01", "--path", "src/b.py", "docs/")
        self.assertEqual(code, 0, out)
        self.assertEqual(write(lane / "src" / "b.py").returncode, 0)
        self.assertEqual(write(lane / "docs" / "spec.md").returncode, 0)
        shell = {"tool_name": "Bash", "cwd": str(lane), "agent_id": "a1", "agent_type": "tester"}
        for cmd, code in (("echo x > src/a.py", 2), ("Set-Content -Path src/a.py -Value x", 2),
                          ("dotnet test > /dev/null 2>&1", 0), ("echo x > scratch.txt", 2),
                          ("echo x > .fyzxsflow/runs/active/r/notes.txt", 0), ("echo x > src/b2.py", 2)):
            p = subprocess.run([sys.executable, "-I", "-B", str(hook)], capture_output=True, text=True,
                               input=json.dumps({**shell, "tool_input": {"command": cmd}}))
            self.assertEqual(p.returncode, code, f"{cmd}: {p.stderr}")

    def test_a_lane_owns_the_folders_its_scope_names(self):
        self.wp("WP-01", ["src/feature/", ".github/workflows/", "./docs/a.md"])
        self.commit_all()
        sys.path.insert(0, str(ENGINE))
        import lane_resolve
        import waves
        scope = waves.parse(self.run / "work-packages" / "WP-01-x.md")["scope"]
        info = {"root": str(self.root), "owns": scope}
        for path, owned in (("src/feature/deep/new.py", True), (".github/workflows/ci.yml", True), ("docs/a.md", True),
                            ("src/featured.py", False), ("github/workflows/ci.yml", False)):
            self.assertEqual(lane_resolve.owns(info, self.root / path), owned, path)
        self.wp("WP-02", ["src/feature"])  # the same folder, written without its slash, is still a clash
        code, out = self.py("waves.py", "check", "--run", str(self.run))
        self.assertIn("both change src/feature", out)

    def test_pr_mode_waits_for_the_owner_to_complete_a_group_pr(self):
        self.plan()
        bare = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        self.git("remote", "add", "origin", "https://github.com/acme/shop.git")
        self.git("remote", "set-url", "--push", "origin", str(bare))
        self.git("config", "remote.origin.url", str(bare))  # fetch from the bare too
        (self.root / ".fyzxsflow" / "profile.md").write_text("- PR host: github\n", encoding="utf-8")
        self.git("switch", "-q", "-c", "fyzxsflow/run")
        self.commit_all()
        bindir, log, states = self.tmp / "bin", self.tmp / "gh.log", self.tmp / "states"
        bindir.mkdir()
        states.mkdir()
        (bindir / "gh").write_text(FAKE_GH.format(log=log, counter=self.tmp / "n", state=states), encoding="utf-8")
        (bindir / "gh").chmod(0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = f"{bindir}{os.pathsep}{old}"
        try:
            lanes = self.opened(self.lanes("open")[1])
            self.assertIn("nothing committed", self.lanes("pr", "--group", "WP-01")[1])
            self.build_in(lanes["WP-01"], "src/a.py", "# a, built\n")
            code, out = self.lanes("pr", "--group", "WP-01")
            self.assertEqual(code, 0, out)
            self.assertIn("draft WP-01 https://github.com/acme/shop/pull/1", out)
            calls = log.read_text()
            self.assertIn("gh pr create --draft --base fyzxsflow/run --head fyzxsflow-lanes/20261112-000000-x/WP-01",
                          calls)
            self.assertIn("published WP-01", self.lanes("pr", "--group", "WP-01", "--publish")[1])
            self.assertIn("gh pr ready 1", log.read_text())
            self.assertIn("kept WP-01: its PR is still open", self.lanes("close")[1])
            self.assertIn("waiting WP-04 on WP-01, WP-02", self.lanes("status")[1])
            # the owner completes WP-01's PR on the host: its commit lands on the remote run branch
            subprocess.run(["git", "push", "-q", str(bare), "fyzxsflow-lanes/20261112-000000-x/WP-01:fyzxsflow/run"],
                           cwd=self.root, check=True)
            (states / "1").write_text('{"state": "MERGED", "isDraft": false}', encoding="utf-8")
            code, out = self.lanes("refresh")
            self.assertEqual(code, 0, out)
            self.assertIn("WP-01: published -> completed", out)
            self.assertIn("pulled", out)
            self.assertEqual((self.root / "src" / "a.py").read_text(), "# a, built\n")
            self.assertIn("waiting WP-04 on WP-02", out)
            self.assertIn("closed WP-01 (completed)", self.lanes("close")[1])
            self.assertNotIn("gh pr merge", log.read_text())  # the engine never completes a PR
        finally:
            os.environ["PATH"] = old

    def test_group_prs_on_azure_devops_go_through_az(self):
        self.plan()
        bare = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        self.git("remote", "add", "origin", str(bare))
        (self.root / ".fyzxsflow" / "profile.md").write_text("- PR host: azure\n", encoding="utf-8")
        self.git("switch", "-q", "-c", "fyzxsflow/run")
        self.commit_all()
        bindir, log = self.tmp / "bin", self.tmp / "az.log"
        bindir.mkdir()
        (bindir / "az").write_text(f"""#!/bin/sh
echo "az $*" >> "{log}"
[ "$3" = "create" ] && echo '{{"pullRequestId": 9, "url": "https://dev.azure.com/acme/_git/shop/pullrequest/9"}}'
[ "$3" = "show" ] && echo '{{"status": "completed", "isDraft": false}}'
exit 0
""", encoding="utf-8")
        (bindir / "az").chmod(0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = f"{bindir}{os.pathsep}{old}"
        try:
            lanes = self.opened(self.lanes("open")[1])
            self.build_in(lanes["WP-02"], "src/b.py", "# b\n")
            code, out = self.lanes("pr", "--group", "WP-02", "--publish")
            self.assertEqual(code, 0, out)
            calls = log.read_text()
            self.assertIn("az repos pr create --draft true --source-branch fyzxsflow-lanes/20261112-000000-x/WP-02 "
                          "--target-branch fyzxsflow/run", calls)
            self.assertIn("az repos pr update --id 9 --draft false", calls)
            self.assertNotIn("--auto-complete", calls)
            self.assertIn("WP-02: published -> completed", self.lanes("refresh")[1])
        finally:
            os.environ["PATH"] = old

    def test_a_conflict_the_plan_missed_restarts_the_group(self):
        self.plan()
        self.git("switch", "-q", "-c", "fyzxsflow/run")
        self.commit_all()
        lanes = self.opened(self.lanes("open")[1])
        self.build_in(lanes["WP-01"], "src/shared.py", "# from WP-01\n")
        self.build_in(lanes["WP-02"], "src/shared.py", "# from WP-02\n")
        self.build_in(lanes["WP-03"], "src/c.py", "# c\n")
        code, out = self.lanes("merge")
        self.assertEqual(code, 1, out)
        self.assertIn("conflict WP-02", out)
        self.assertEqual(self.git("status", "--porcelain").stdout.strip(), "")
        self.assertIn("lane WP-02", self.lanes("open")[1])  # starts again on the merged branch

    def test_closing_the_run_removes_merged_lanes_and_keeps_unmerged_ones(self):
        self.plan()
        self.git("switch", "-q", "-c", "fyzxsflow/run")
        self.commit_all()
        lanes = self.opened(self.lanes("open")[1])
        self.build_in(lanes["WP-01"], "src/a.py", "# a, built\n")
        self.assertEqual(self.lanes("merge", "--group", "WP-01")[0], 0)
        code, out = self.py("run.py", "close", str(self.run), "--outcome", "completed")
        self.assertEqual(code, 0, out)
        self.assertIn("closed WP-01 (merged)", out)
        self.assertIn("kept WP-02: its work isn't merged", out)
        trees = self.git("worktree", "list").stdout
        self.assertNotIn(lanes["WP-01"], trees)
        self.assertIn(lanes["WP-02"], trees)

    def test_a_status_set_in_the_checkout_and_the_lane_is_no_conflict(self):
        # live (Copilot fizzbuzz run): `building` committed in the run checkout, `done` in the lane
        self.plan()
        self.git("switch", "-q", "-c", "fyzxsflow/run")
        self.commit_all()
        lanes = self.opened(self.lanes("open")[1])
        wp = self.run.relative_to(self.root) / "work-packages" / "WP-01-x.md"
        text = (self.root / wp).read_text(encoding="utf-8")
        (self.root / wp).write_text(text.replace("status: planned", "status: building"), encoding="utf-8")
        self.commit_all("checkpoint")
        self.build_in(lanes["WP-01"], "src/a.py", "# a, built\n")
        lane_text = text.replace("status: planned", "status: done") + "\n## Notes\n- from the lane\n"
        self.build_in(lanes["WP-01"], str(wp), lane_text)
        code, out = self.lanes("merge", "--group", "WP-01")
        self.assertEqual(code, 0, out)
        self.assertIn("merged WP-01", out)
        merged = (self.root / wp).read_text(encoding="utf-8")
        self.assertIn("status: done", merged)
        self.assertNotIn("status: building", merged)
        self.assertIn("- from the lane", merged)

    def test_the_package_driver_keeps_the_status_furthest_along_and_flags_a_real_conflict(self):
        d = self.tmp / "drv"
        d.mkdir()
        def drive(base, ours, theirs):
            for n, t in (("base", base), ("ours", ours), ("theirs", theirs)):
                (d / n).write_bytes(t.encode("utf-8"))
            code, out = self.py("lanes.py", "package-merge-driver", str(d / "base"), str(d / "ours"), str(d / "theirs"))
            return code, (d / "ours").read_bytes().decode("utf-8")
        doc = "---\nid: WP-01\nstatus: {}\n---\nbody {}\n"
        self.assertEqual(drive(doc.format("planned", 1), doc.format("done", 1), doc.format("building", 1)),
                         (0, doc.format("done", 1)))
        self.assertEqual(drive(doc.format("building", 1), doc.format("building", 1), doc.format("planned", 1)),
                         (0, doc.format("planned", 1)))  # one side changed it: that side, even backwards
        crlf = doc.replace("\n", "\r\n")
        self.assertEqual(drive(crlf.format("planned", 1), crlf.format("building", 1), crlf.format("done", 2)),
                         (0, crlf.format("done", 2)))
        code, text = drive(doc.format("planned", 1), doc.format("done", 2), doc.format("building", 3))
        self.assertEqual(code, 1)
        self.assertIn("<<<<<<<", text)
        self.assertIn("status: done", text)

    def test_an_uncommitted_ledger_line_refuses_the_merge_instead_of_marking_a_conflict(self):
        self.plan()
        self.git("switch", "-q", "-c", "fyzxsflow/run")
        (self.run / "ledger.md").write_text("# ledger\n", encoding="utf-8")
        self.commit_all()
        lanes = self.opened(self.lanes("open")[1])
        ledger = self.run.relative_to(self.root) / "ledger.md"
        self.build_in(lanes["WP-01"], str(ledger), "# ledger\nlane line\n")
        (self.root / ledger).write_text("# ledger\nrun.py log line\n", encoding="utf-8")  # not checkpointed
        code, out = self.lanes("merge", "--group", "WP-01")
        self.assertEqual(code, 1, out)
        self.assertIn("refused WP-01: uncommitted here and changed in the lane", out)
        self.assertNotIn("conflict", out)
        self.commit_all("checkpoint")
        code, out = self.lanes("merge", "--group", "WP-01")
        self.assertIn("WP-01", out)
        self.assertNotIn("refused", out)

    def test_a_lane_with_uncommitted_work_is_not_merged(self):
        self.plan()
        self.git("switch", "-q", "-c", "fyzxsflow/run")
        self.commit_all()
        lanes = self.opened(self.lanes("open")[1])
        (pathlib.Path(lanes["WP-01"]) / "src" / "a.py").write_text("# unsaved\n", encoding="utf-8")
        code, out = self.lanes("merge")
        self.assertEqual(code, 1)
        self.assertIn("skipped WP-01: uncommitted in its lane: src/a.py", out)
        self.assertIn("skipped WP-02: nothing committed in its lane", out)
        self.assertIn("kept WP-01: its work isn't merged", self.lanes("close")[1])

    def test_lanes_refuse_a_dirty_checkout_or_a_broken_plan(self):
        self.plan()
        self.commit_all()
        (self.root / "src" / "a.py").write_text("# local edit\n", encoding="utf-8")
        code, out = self.lanes("open")
        self.assertEqual(code, 1)
        self.assertIn("uncommitted changes a lane would not see", out)
        self.git("checkout", "src/a.py")
        self.wp("WP-02", ["src/a.py"])
        self.commit_all("overlap")
        self.assertIn("fix the plan first", self.lanes("open")[1])

    def test_done_packages_are_never_built_again(self):
        self.plan()
        f = self.run / "work-packages" / "WP-01-x.md"
        f.write_text(f.read_text(encoding="utf-8").replace("status: planned", "status: done"), encoding="utf-8")
        self.commit_all()
        lanes = self.opened(self.lanes("open")[1])
        self.assertEqual(sorted(lanes), ["WP-02", "WP-03"])
        self.assertIn("waiting WP-04 on WP-02", self.lanes("status")[1])


class LaneLifeTests(LanesTests):
    def test_lanes_are_sibling_worktrees_and_close_takes_one_group(self):
        self.plan()
        self.git("switch", "-q", "-c", "fyzxsflow/run")
        self.commit_all()
        lanes = self.opened(self.lanes("open")[1])
        self.assertEqual(pathlib.Path(lanes["WP-01"]), self.tmp / "repo-WP-01")
        self.build_in(lanes["WP-01"], "src/a.py", "# a\n")
        self.assertEqual(self.lanes("merge", "--group", "WP-01")[0], 0)
        out = self.lanes("close", "--group", "WP-01")[1]
        self.assertEqual(out.split()[:2], ["closed", "WP-01"])
        self.assertTrue((self.tmp / "repo-WP-02").is_dir())
        self.assertFalse((self.tmp / "repo-WP-01").exists())

    def test_move_brings_an_old_lane_beside_the_checkout(self):
        self.plan()
        self.git("switch", "-q", "-c", "fyzxsflow/run")
        self.commit_all()
        self.opened(self.lanes("open")[1])
        old = self.tmp / "inside-git-WP-03"
        self.assertEqual(self.lanes("move", "--group", "WP-03", "--to", str(old))[0], 0)
        code, out = self.lanes("move", "--group", "WP-03")
        self.assertEqual(code, 0, out)
        self.assertIn(f"-> {self.tmp / 'repo-WP-03'}", out)
        self.assertIn(str(self.tmp / "repo-WP-03"), self.lanes("status")[1])

    def test_park_sets_a_group_aside_and_unpark_brings_its_work_back(self):
        self.plan()
        self.git("switch", "-q", "-c", "fyzxsflow/run")
        self.commit_all()
        lanes = self.opened(self.lanes("open")[1])
        self.build_in(lanes["WP-01"], "src/a.py", "# a, held\n")
        code, out = self.lanes("park", "--group", "WP-01", "--reason", "hold WP-01 for now")
        self.assertEqual(code, 0, out)
        self.assertIn("status: deferred", (self.run / "work-packages" / "WP-01-x.md").read_text(encoding="utf-8"))
        self.assertFalse(pathlib.Path(lanes["WP-01"]).exists())
        self.assertTrue((self.tmp / "repo-WP-02").is_dir())  # only that lane closed
        code, out = self.py("waves.py", "check", "--run", str(self.run))
        self.assertEqual(code, 0, out)
        self.assertIn("warning: deferred: WP-01; held until it returns: WP-04", out)
        self.assertNotIn("WP-04", out.split("\n")[0])
        self.assertNotIn("waiting WP-01", self.lanes("status")[1])
        self.commit_all("park WP-01")
        self.assertEqual(self.lanes("unpark", "--group", "WP-01")[0], 0)
        self.assertIn("status: planned", (self.run / "work-packages" / "WP-01-x.md").read_text(encoding="utf-8"))
        self.commit_all("unpark WP-01")
        lanes = self.opened(self.lanes("open")[1])
        self.assertEqual((pathlib.Path(lanes["WP-01"]) / "src" / "a.py").read_text(), "# a, held\n")

    def test_sync_merges_the_run_folder_without_conflicts_and_publish_refuses_a_conflict(self):
        self.plan()
        bare = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        self.git("remote", "add", "origin", "https://github.com/acme/shop.git")
        self.git("remote", "set-url", "--push", "origin", str(bare))
        self.git("config", "remote.origin.url", str(bare))
        (self.root / ".fyzxsflow" / "profile.md").write_text("- PR host: github\n", encoding="utf-8")
        self.git("switch", "-q", "-c", "fyzxsflow/run")
        self.commit_all()
        lanes = self.opened(self.lanes("open")[1])
        lane = pathlib.Path(lanes["WP-01"])
        add = lambda where, summary: self.py("findings.py", "add", "--run", str(where), "--source", "validator",
                                             "--target", "code", "--kind", "instance", "--severity", "minor",
                                             "--summary", summary, "--evidence", "a:1")[1].strip()
        lane_run = lane / self.run.relative_to(self.root)
        self.assertEqual(add(lane_run, "in the lane"), "F-1")
        self.assertEqual(add(self.run, "in the run checkout"), "F-2")
        rel = str((self.run / "findings.jsonl").relative_to(self.root))
        self.git("add", rel, cwd=lane)
        self.git("commit", "-qm", "lane finding", cwd=lane)
        self.build_in(lane, "src/shared.py", "# from the lane\n")
        self.git("add", rel)
        self.git("commit", "-qm", "run finding")
        (self.root / "src" / "shared.py").write_text("# from the run branch\n", encoding="utf-8")
        self.git("add", "src/shared.py")
        self.git("commit", "-qm", "run edit")
        bindir = self.tmp / "bin"
        bindir.mkdir()
        (bindir / "gh").write_text(FAKE_GH.format(log=self.tmp / "gh.log", counter=self.tmp / "n",
                                                  state=self.tmp), encoding="utf-8")
        (bindir / "gh").chmod(0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = f"{bindir}{os.pathsep}{old}"
        try:
            code, out = self.lanes("pr", "--group", "WP-01", "--publish")
            self.assertEqual(code, 1, out)
            self.assertIn("would conflict with the run branch in src/shared.py", out)
            self.assertIn("conflict WP-01", self.lanes("refresh")[1])
            code, out = self.lanes("sync", "--group", "WP-01")
            self.assertEqual(code, 1)
            self.assertIn("src/shared.py", out)
            self.assertNotIn("findings.jsonl", out)  # merged by id, not a conflict
            self.build_in(lane, "src/shared.py", "# from the run branch\n")
            code, out = self.lanes("sync", "--group", "WP-01")
            self.assertEqual(code, 0, out)
            ids = [json.loads(l)["id"] for l in (lane_run / "findings.jsonl").read_text().splitlines()]
            self.assertEqual(sorted(ids), ["F-1", "F-2"])
            code, out = self.lanes("pr", "--group", "WP-01", "--publish")
            self.assertEqual(code, 0, out)
            calls = (self.tmp / "gh.log").read_text()
            self.assertIn("--title WP-01 — s", calls)
            self.assertIn("gh pr edit 1 --title WP-01 — s --body", calls)
            self.assertIn("Ready for review", calls)
        finally:
            os.environ["PATH"] = old


class AzureLinkTests(unittest.TestCase):
    def test_the_web_link_not_the_api_link(self):
        import pr as prmod
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="fyzxsflow-az-"))
        try:
            subprocess.run(["git", "init", "-q", str(tmp)], check=True)
            subprocess.run(["git", "remote", "add", "origin", "https://acme@dev.azure.com/acme/Shop/_git/shop"],
                           cwd=tmp, check=True)
            api = {"url": "https://dev.azure.com/acme/guid/_apis/git/repositories/guid/pullRequests/27"}
            self.assertEqual(prmod.web_url(tmp, api, "27"), "https://dev.azure.com/acme/Shop/_git/shop/pullrequest/27")
            self.assertEqual(prmod.web_url(tmp, {**api, "repository": {"webUrl": "https://x/_git/r"}}, "27"),
                             "https://x/_git/r/pullrequest/27")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class RunWorktreeTests(ParallelBase):
    def test_a_run_refuses_a_base_behind_origin(self):
        self.commit_all("start")
        remote, other = self.tmp / "remote.git", self.tmp / "other"
        self.git("clone", "-q", "--bare", str(self.root), str(remote))
        self.git("remote", "add", "origin", str(remote))
        new = ("run.py", "new", "--source", "prompt", "--root", str(self.root), "--branch", "r1", "--ref")
        code, out = self.py(*new, "level with origin")
        self.assertEqual(code, 0, out)
        self.git("switch", "-q", "main")
        self.git("clone", "-q", str(remote), str(other))
        (other / "new.txt").write_text("x", encoding="utf-8")
        for args in (["add", "-A"], ["-c", "user.name=T", "-c", "user.email=t@x", "commit", "-qm", "newer"], ["push", "-q"]):
            self.assertEqual(self.git(*args, cwd=other).returncode, 0)
        new = (*new[:-2], "r2", "--ref")
        code, out = self.py(*new, "stale one")
        self.assertEqual(code, 3, out)
        self.assertIn("HEAD is 1 commit(s) behind origin/main", out)
        self.assertEqual(self.git("rev-parse", "--verify", "-q", "r2").returncode, 1)  # no branch was made
        code, out = self.py(*new, "stale two", "--allow-stale-base", "owner: start here")
        self.assertEqual(code, 0, out)
        ledger = pathlib.Path(out.strip().splitlines()[-1]) / "ledger.md"
        self.assertIn("behind origin/main (allowed: owner: start here)", ledger.read_text(encoding="utf-8"))
        self.git("switch", "-q", "main")
        self.git("remote", "set-url", "origin", str(self.tmp / "gone.git"))  # offline: said, never refused
        code, out = self.py(*new[:-2], "r3", "--ref", "offline")
        self.assertEqual(code, 0, out)
        self.assertIn("the base was not checked", out)

    def test_a_run_gets_its_own_worktree_and_list_finds_it(self):
        (self.root / "README.md").write_text("x\n", encoding="utf-8")
        shutil.rmtree(self.root / ".fyzxsflow" / "runs")
        self.commit_all("base")
        code, out = self.py("run.py", "new", "--source", "prompt", "--ref", "second thing", "--worktree",
                            "--root", str(self.root))
        self.assertEqual(code, 0, out)
        run = pathlib.Path(out.strip().splitlines()[-1])
        self.assertTrue(str(run).startswith(str(self.tmp / "repo.runs")), run)
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), "main")  # untouched
        self.assertIn("worktree: ", (run / "input.md").read_text(encoding="utf-8"))
        code, out = self.py("run.py", "list", "--root", str(self.root))
        self.assertIn("active: 1", out)
        self.assertIn(f"(worktree {self.tmp / 'repo.runs'}", out)

    def test_runner_locks_are_shared_by_every_checkout(self):
        self.commit_all("base")
        other = self.tmp / "other"
        self.git("worktree", "add", "-q", "-b", "other", str(other), "HEAD")
        self.assertEqual(runner.lock_dir(self.root), runner.lock_dir(other))


if __name__ == "__main__":
    unittest.main()
