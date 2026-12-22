# Findings

A finding is one JSON object per line in `findings.jsonl`. Write findings with
`python -I .fyzxsflow/package/engine/findings.py add ...`, which validates them, and change one with
`findings.py amend <F-n> --note "..." [--fixed]`, and close one with `findings.py resolve <F-n> --by <commit sha |
F-n> --note "..."`. Never hand-edit the file, allocate ids yourself or reserve ranges: ids come from one counter
shared by every worktree of the repo (lanes included), and the file merges between lanes by finding id.

| Field | Required | Meaning |
|---|---|---|
| `id` | auto | `F-<n>` within the run, unique across its lanes |
| `run` | auto | run id |
| `source` | yes | agent that found it (`validator`, `reviewer-narrow`, `runner`, `human`, ...) |
| `target` | yes | what it is about: an agent name (`implementer`), a doc path, `code`, a package id (`WP-06`: a weakness handed forward to that package, added to its inputs when it is dispatched), or `ship:<check>` (the owner accepting a failed sign-off check) |
| `kind` | yes | see below |
| `severity` | yes | `major` (must fix before merge), `medium` (judgment call), `minor`, `observation` |
| `summary` | yes | one sentence |
| `evidence` | yes | list of `path:line` or `path#Symbol` (or a URL for a PR comment) |
| `rule` | no | the general rule that would have prevented it, written as an instruction |
| `fixed` | no | `true` if the source already corrected the output, or once `resolve` closed it |
| `resolution` | auto | written by `resolve`: `by` (the commit that fixed it, or the finding that supersedes it), `note`, `time` |
| `detail` | no | full text where a sentence is not enough: the owner's feedback, verbatim |

## Kinds
- `instance`: a one-off mistake; the output was wrong but nothing upstream misled it.
- `agent-gap`: the agent file lacked guidance, or its guidance led to the miss.
- `context-gap`: a repo doc lacked or misstated something (the Implementer followed the docs and was wrong).
- `docs-drift`: a doc cites a path or pattern that no longer matches the code.
- `flag`: a feature-flag rule was broken (coverage, placement, off-path, revert speed, data safety).
- `flake`: a test passed on rerun or failed only in shuffled order.
- `env`: environment problem (port, service, config).
- `human-edit`: the owner changed a run artifact between stages (written by `run.py edits --record`).
- `escalation`: an agent was re-run one model tier up after repeated Validator failures.
- `scope-request`: an agent needed to touch something outside its package.
- `replan`: the plan was wrong; Locate must redo it.
- `owner-decision`: only the owner can decide; goes to the next gate. **Every question for the owner is this
  kind**, whatever raised it: no other kind reaches them. Its target may be `owner`; `findings.py` refuses
  `owner` as the target of any other kind.
- `owner-feedback`: the owner's feedback on a review (reply note plus the review file's `## Human Feedback`),
  written by `review.py decide`, verbatim in `detail`. The Orchestrator routes it before the next dispatch.

## What a finding sets off
- `major`: back to Build, to the package that owns it, within the rework cap. An open `major` holds `ship-check`.
- `medium`: back to Build only when it breaks a criterion of a package that is still open; otherwise it is left for
  the owner, like a minor one.
- `minor` and `observation`: **never reopen work.** No dispatch, re-validation, plan change or new package is made
  for one. The agent that finds it may fix it only inside its own current dispatch and scope (then `--fixed`).
- Every open finding that isn't `major` is in the **owner's backlog**: `findings.py backlog` prints it,
  `.fyzxsflow/backlog.md` holds it (written whenever a run closes). Nothing waits on the backlog: no check, gate or
  close blocks on it. The owner reads it when they choose, dismisses an item (`findings.py resolve <F-n> --by owner
  --note "<their words>"`), or names items to build, which become a run of their own.
- A package added for findings names them in its frontmatter (`findings: [F-12, F-15]`). `run.py package-status
  --status building` refuses one whose findings are all minor or observations, unless the owner names it
  (`--override "<their words>"`).
- "Use your recommendations", "keep going" and the like change none of this.
- A citation whose line moved, or report wording, is not a finding: log nothing for it.

The Curator reads `kind`, `target` and `rule`. A finding without a `rule` can still be fixed, but cannot
improve anything.
