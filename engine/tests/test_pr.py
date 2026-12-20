"""Tests for engine/pr.py: a draft PR from the first product commit, ready only when the run ships."""

import contextlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ENGINE = pathlib.Path(__file__).resolve().parent.parent
PY = sys.executable
sys.path.insert(0, str(ENGINE))
import lanes  # noqa: E402
import pr  # noqa: E402

FAKE = """#!/bin/sh
echo "$0 $*" >> "{log}"
case "$1 $2" in
  "pr create") echo "https://github.com/acme/shop/pull/42" ;;
  "repos pr") [ "$3" = "create" ] && echo '{{"pullRequestId": 7, "url": "https://dev.azure.com/acme/_git/shop/pullrequest/7"}}' ;;
esac
exit 0
"""


class PrTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="fyzxsflow-pr-"))
        self.root = self.tmp / "repo"
        self.root.mkdir()
        self.bare = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.bare)], check=True)
        for a in (["init", "-q", "-b", "main"], ["config", "user.name", "T"], ["config", "user.email", "t@x"],
                  ["remote", "add", "origin", "https://github.com/acme/shop.git"],
                  ["remote", "set-url", "--push", "origin", str(self.bare)]):
            self.git(*a)
        (self.root / "app.py").write_text("v1\n", encoding="utf-8")
        (self.root / ".fyzxsflow").mkdir()
        self.profile()
        self.commit("base", "app.py", ".fyzxsflow/profile.md")
        base = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("switch", "-q", "-c", "fyzxsflow/r1")
        self.run = self.root / ".fyzxsflow" / "runs" / "active" / "r1"
        (self.run / "work-packages").mkdir(parents=True)
        (self.run / "input.md").write_text(f"---\nbranch: fyzxsflow/r1\nbase: {base}\nbase_branch: main\n---\n\nadd export\n",
                                           encoding="utf-8")
        (self.run / "brief.md").write_text("# Orders CSV export\n\n- **AC-1**: a header line\n- **AC-2**: one line per order\n",
                                           encoding="utf-8")
        for wp, st in (("WP-01-api-export", "done"), ("WP-02-ui-button", "planned")):
            (self.run / "work-packages" / f"{wp}.md").write_text(f"---\nid: {wp[:5]}\nstatus: {st}\n---\n# {wp}\n",
                                                                 encoding="utf-8")
        self.commit("fyzxsflow(r1): plan", ".fyzxsflow/runs")
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "calls.log"
        for tool in ("gh", "az"):
            f = self.bin / tool
            f.write_text(FAKE.format(log=self.log), encoding="utf-8")
            f.chmod(0o755)
        self.old_path = os.environ["PATH"]
        os.environ["PATH"] = f"{self.bin}{os.pathsep}{self.old_path}"

    def tearDown(self):
        os.environ["PATH"] = self.old_path
        shutil.rmtree(self.tmp, ignore_errors=True)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.root, capture_output=True, text=True)

    def profile(self, extra=""):
        (self.root / ".fyzxsflow" / "profile.md").write_text(
            f"# Profile\n## Pull requests\n- Opening a PR: pre-authorised\n- Target branch: main\n{extra}",
            encoding="utf-8")

    def commit(self, msg, *paths):
        self.git("add", *paths)
        self.git("commit", "-qm", msg)
        return self.git("rev-parse", "HEAD").stdout.strip()

    def p(self, *args):
        proc = subprocess.run([PY, "-I", str(ENGINE / "pr.py"), *args, "--run", str(self.run)], cwd=self.root,
                              capture_output=True, text=True, env=os.environ.copy())
        return proc.returncode, proc.stdout + proc.stderr

    def calls(self):
        return self.log.read_text(encoding="utf-8") if self.log.exists() else ""

    # ---- completing a PR: the host is stubbed in-process, so these run where a shell-script gh can't

    def complete(self, host="github", reason="merge it to main", ready=True, group=None, into=None, **changed):
        """(exit code, output, the merge calls) of pr.py complete, or of lanes.py complete for a group."""
        branch = "fyzxsflow/r1"
        head = self.git("rev-parse", branch).stdout.strip()
        base = into or ("fyzxsflow/run" if group else "main")
        gh = {"state": "OPEN", "isDraft": False, "mergeable": "MERGEABLE", "headRefOid": head, "baseRefName": base,
              "statusCheckRollup": [{"name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}]}
        az = {"status": "active", "isDraft": False, "mergeStatus": "succeeded", "targetRefName": f"refs/heads/{base}",
              "lastMergeSourceCommit": {"commitId": head}, "repository": {"id": "r", "project": {"name": "p"}}}
        policies = changed.pop("policies", [])
        (gh if host == "github" else az).update(changed)
        merges = []

        def call(cmd, cwd):
            answer = ""
            if cmd[:3] == ["gh", "pr", "view"]:
                answer = json.dumps(gh)
            elif cmd[:4] == ["az", "repos", "pr", "show"]:
                answer = json.dumps(az)
            elif cmd[:4] == ["az", "repos", "pr", "policy"]:
                answer = json.dumps(policies)
            else:
                body = json.loads(pathlib.Path(cmd[cmd.index("--in-file") + 1]).read_text()) if "--in-file" in cmd else {}
                merges.append((cmd, body))
                answer = json.dumps({"status": "completed"})
            return types.SimpleNamespace(returncode=0, stdout=answer, stderr="")
        record = {"host": host, "number": "42", "url": "https://github.com/acme/shop/pull/42", "state": "ready",
                  "branch": branch, "target": "main"}
        out = io.StringIO()
        with mock.patch.object(pr, "call", call), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            if group:
                lane = {"pr": record, "state": "published", "branch": branch, "into": base}
                with mock.patch.object(lanes, "load", lambda root, run: {group: lane}):
                    code = lanes.cmd_complete(types.SimpleNamespace(run=str(self.run), group=group, reason=reason))
            else:
                pr.save(self.run, record)
                with mock.patch.object(pr, "ship_ready", lambda run: (ready, "ready=no")):
                    code = pr.cmd_complete(types.SimpleNamespace(run=str(self.run), reason=reason))
        return code, out.getvalue(), merges

    def ledger(self):
        f = self.run / "ledger.md"
        return f.read_text(encoding="utf-8") if f.exists() else ""

    def test_the_roll_up_is_completed_on_the_owners_words(self):
        head = self.git("rev-parse", "HEAD").stdout.strip()
        code, out, merges = self.complete()
        self.assertEqual(code, 0, out)
        self.assertEqual([m[0] for m in merges], [["gh", "pr", "merge", "42", "--merge", "--match-head-commit", head]])
        self.assertIn('"merge it to main"', self.ledger())
        self.assertEqual(pr.load(self.run)["state"], "completed")

    def test_azure_completes_with_a_merge_commit_pinned_to_the_head(self):
        head = self.git("rev-parse", "HEAD").stdout.strip()
        code, out, merges = self.complete(host="azure-devops")
        self.assertEqual(code, 0, out)
        self.assertEqual(merges[0][1], {"status": "completed", "lastMergeSourceCommit": {"commitId": head},
                                        "completionOptions": {"mergeStrategy": "noFastForward",
                                                              "deleteSourceBranch": False, "bypassPolicy": False}})
        policy = [{"configuration": {"type": {"displayName": "Build"}}, "status": "queued"}]
        code, out, merges = self.complete(host="azure-devops", policies=policy)
        self.assertEqual((code, merges), (1, []))
        self.assertIn("checks pending: Build", out)

    def test_completing_refuses_and_changes_nothing(self):
        for changed, why in (({"isDraft": True}, "is a draft"), ({"state": "MERGED"}, "is merged, not open"),
                             ({"mergeable": "CONFLICTING"}, "it has conflicts"),
                             ({"mergeable": "UNKNOWN"}, "still computing"),
                             ({"baseRefName": "release"}, "targets `release`, not `main`"),
                             ({"headRefOid": "0" * 40}, "push or pull until they agree"),
                             ({"statusCheckRollup": [{"name": "ci", "conclusion": "FAILURE"}]}, "checks failing: ci"),
                             ({"statusCheckRollup": [{"name": "ci", "status": "IN_PROGRESS"}]}, "checks pending: ci"),
                             ({"ready": False}, "ship-check must say ready=yes"), ({"reason": " "}, "it is empty"),
                             ({"reason": "complete the group PRs"}, "Ask the owner")):
            code, out, merges = self.complete(**changed)
            self.assertEqual((code, merges), (1, []), f"{changed}: {out}")
            self.assertIn(why, out)
        self.assertEqual(self.ledger(), "")

    def test_a_group_pr_is_completed_into_the_run_branch_only(self):
        code, out, merges = self.complete(group="WP-01", reason="complete group PRs as they are ready")
        self.assertEqual((code, len(merges)), (0, 1), out)
        self.assertIn("(group WP-01)", self.ledger())
        code, out, merges = self.complete(group="WP-01", reason="complete them all", into="main")
        self.assertEqual((code, merges), (1, []), out)
        self.assertIn("the default branch", out)

    def test_only_clear_words_cover_the_roll_up(self):
        record = {"number": "42", "url": "https://github.com/acme/shop/pull/42"}
        for words in ("complete PR 42", "merge #42", "ok, merge to main", "merge https://github.com/acme/shop/pull/42",
                      "ship it into the default branch"):
            self.assertTrue(pr.names_roll_up(words, record, "main"), words)
        for words in ("complete the PRs", "go ahead", "don't merge to main", "merge everything except 42",
                      "merge main into the run branch", "complete PR 421", "42 looks good", "I'll merge 42 myself",
                      "merge to main-next", "wait before you merge to main"):
            self.assertFalse(pr.names_roll_up(words, record, "main"), words)

    def test_the_pr_is_the_run_branch_with_every_commit_on_it(self):
        (self.root / "app.py").write_text("v2\n", encoding="utf-8")
        self.commit("feat: export", "app.py")
        code, out = self.p("draft")
        self.assertEqual(code, 0, out)
        self.assertIn("--head fyzxsflow/r1 ", self.calls())
        remote = subprocess.run(["git", "ls-tree", "-r", "--name-only", "fyzxsflow/r1"], cwd=self.bare,
                                capture_output=True, text=True).stdout.split()
        self.assertIn("app.py", remote)
        self.assertTrue(any(f.startswith(".fyzxsflow/runs/") for f in remote))  # the run's record ships too
        self.assertNotIn("-pr", self.git("branch").stdout)

    def test_a_draft_opens_with_the_first_product_commit_and_is_updated_as_packages_land(self):
        (self.root / "app.py").write_text("v2\n", encoding="utf-8")
        self.commit("feat: export", "app.py")
        code, out = self.p("draft")
        self.assertEqual(code, 0, out)
        self.assertIn("draft https://github.com/acme/shop/pull/42", out)
        self.assertIn("gh pr create --draft --base main --head fyzxsflow/r1 --title Orders CSV export", self.calls())
        self.assertIn("fyzxsflow/r1", subprocess.run(["git", "branch"], cwd=self.bare, capture_output=True,
                                                      text=True).stdout)  # pushed
        state = json.loads((self.run / "pr.json").read_text(encoding="utf-8"))
        self.assertEqual((state["number"], state["state"]), ("42", "draft"))
        self.assertIn("already open", self.p("draft")[1])
        body = self.p("body")[1]
        self.assertIn("- [x] WP-01-api-export", body)
        self.assertIn("- [ ] WP-02-ui-button", body)
        self.assertIn("- [ ] **AC-1**: a header line", body)
        self.assertIn("Draft: work in progress", body)
        lanes_dir = self.root / ".git" / "fyzxsflow-lanes" / "r1"
        lanes_dir.mkdir(parents=True)
        (lanes_dir / "lanes.json").write_text(json.dumps({"export": {
            "packages": ["WP-01"], "state": "completed", "path": "x", "branch": "b",
            "pr": {"host": "github", "number": "5", "url": "https://github.com/acme/shop/pull/5"}}}), encoding="utf-8")
        self.assertIn("- export (WP-01): completed, https://github.com/acme/shop/pull/5", self.p("body")[1])
        code, out = self.p("update")
        self.assertEqual(code, 0, out)
        self.assertIn("gh pr edit 42 --body-file", self.calls())

    COMMENT_FAKE = """#!/bin/sh
echo "$0 $*" >> "{log}"
for a in "$@"; do case "$a" in *.json) [ -f "$a" ] && cat "$a" >> "{log}" && echo >> "{log}" ;; esac; done
case "$1 $2" in
  "repo view") echo "acme/shop" ;;
  "api "*) echo '{{"id": 555}}' ;;
  "repos pr") echo '{{"repository": {{"id": "rid", "project": {{"name": "proj"}}}}}}' ;;
  "devops invoke") echo '{{"id": 9}}' ;;
esac
exit 0
"""

    def lane(self, host):
        d = self.root / ".git" / "fyzxsflow-lanes" / "r1"
        d.mkdir(parents=True, exist_ok=True)
        (d / "lanes.json").write_text(json.dumps({"export": {
            "packages": ["WP-01"], "state": "open", "path": "x", "branch": "fyzxsflow/r1",
            "pr": {"host": host, "number": "5", "url": f"https://example/pull/5"}}}), encoding="utf-8")
        for tool in ("gh", "az"):
            (self.bin / tool).write_text(self.COMMENT_FAKE.format(log=self.log), encoding="utf-8")

    def test_comment_is_always_prefixed_once_and_logged(self):
        self.lane("github")
        body = self.tmp / "reply.md"
        body.write_text("Fixed in abc123 (src/orders.py:9); Runner ci-4 green.\n", encoding="utf-8")
        code, out = self.p("comment", "--group", "export", "--body-file", str(body))
        self.assertEqual(code, 0, out)
        self.assertIn("posted comment 555", out)
        self.assertIn("api repos/acme/shop/issues/5/comments -f body=Agent AI Finding: Fixed in abc123", self.calls())
        body.write_text("Agent AI Finding: already prefixed\n", encoding="utf-8")
        self.p("comment", "--group", "export", "--body-file", str(body), "--reply-to", "77")
        self.assertIn("pulls/5/comments/77/replies -f body=Agent AI Finding: already prefixed", self.calls())
        self.assertNotIn("Finding: Agent AI Finding", self.calls())
        self.p("comment", "--group", "export", "--body-file", str(body), "--path", "src/orders.py", "--line", "9")
        self.assertIn("-f path=src/orders.py -F line=9 -f side=RIGHT", self.calls())
        ledger = (self.run / "ledger.md").read_text(encoding="utf-8")
        self.assertIn("| build | done | posted comment 555 on PR 5 (group export) thread 77 |", ledger)
        self.assertIn("on src/orders.py:9 |", ledger)
        self.assertNotEqual(self.p("comment", "--group", "nope", "--body-file", str(body))[0], 0)
        self.assertNotEqual(self.p("comment", "--roll-up", "--body-file", str(body))[0], 0)  # no roll-up PR yet

    def test_azure_comment_replies_on_the_thread_and_anchors_new_threads(self):
        self.lane("azure")
        body = self.tmp / "reply.md"
        body.write_text("Pushed back: the design says 201.\n", encoding="utf-8")
        code, out = self.p("comment", "--group", "export", "--body-file", str(body), "--reply-to", "747")
        self.assertEqual(code, 0, out)
        calls = self.calls()
        self.assertIn("--resource pullRequestThreadComments", calls)
        self.assertIn("threadId=747", calls)
        self.assertIn('"content": "Agent AI Finding: Pushed back: the design says 201."', calls)
        self.p("comment", "--group", "export", "--body-file", str(body), "--path", "src/a.py", "--line", "3")
        self.assertIn('"rightFileStart": {"line": 3, "offset": 1}', self.calls())

    def first_commit(self):
        (self.root / "app.py").write_text("v2\n", encoding="utf-8")
        self.commit("feat: export", "app.py")

    def test_no_draft_before_the_first_product_commit(self):
        code, out = self.p("draft")
        self.assertEqual(code, 1)
        self.assertIn("nothing to draft yet", out)
        self.assertEqual(self.calls(), "")

    def test_ready_only_when_ship_check_passes(self):
        self.first_commit()
        self.p("draft")
        code, out = self.p("ready")
        self.assertEqual(code, 1)
        self.assertIn("stays a draft until ship-check says ready=yes", out)
        self.assertNotIn("gh pr ready", self.calls())
        old = pr.ship_ready
        pr.ship_ready = lambda run: (True, "")
        try:
            self.assertEqual(pr.main(["ready", "--run", str(self.run)]), 0)
        finally:
            pr.ship_ready = old
        self.assertIn("gh pr ready 42", self.calls())
        self.assertEqual(json.loads((self.run / "pr.json").read_text(encoding="utf-8"))["state"], "ready")

    def test_azure_devops_through_az(self):
        self.profile("- PR host: azure\n")
        self.first_commit()
        code, out = self.p("draft")
        self.assertEqual(code, 0, out)
        self.assertIn("az repos pr create --draft true --source-branch fyzxsflow/r1 --target-branch main", self.calls())
        self.assertIn("pullrequest/7", out)
        old = pr.ship_ready
        pr.ship_ready = lambda run: (True, "")
        try:
            pr.main(["ready", "--run", str(self.run)])
        finally:
            pr.ship_ready = old
        self.assertIn("az repos pr update --id 7 --draft false", self.calls())


if __name__ == "__main__":
    unittest.main()
