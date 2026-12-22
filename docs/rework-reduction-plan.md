# Rework reduction plan (Release F)

Status: items 1 to 4 **built in 0.7.3** (2026-12-21), with the owner's backlog (`.fyzxsflow/backlog.md`) added at the
owner's request; item 5 built as a warning only (`waves.py check`). Follows `docs/token-reduction-plan.md` (Releases A to E).

## What was measured
MTG run `20261216-060823-site-updates-set-completeness`, session `793065f6`, from the 0.7.1 install
(2026-12-20 08:52 UTC) to 2026-12-22 about 02:00 UTC. Unit: input-token equivalents (eq): input 1, 5-minute cache
write 1.25, 1-hour write 2, cache read 0.1, output 5. Scripts: `scratchpad/scripts/since.py` and `rework.py`.

| | M eq | share |
|---|---|---|
| Everything since the install | 303 | 100% |
| Implementers (62 sessions) | 90 | 30% |
| Testers (59) | 72 | 24% |
| Validators (138) | 63 | 21% |
| Build Coordinators (14) | 29 | 10% |
| Orchestrator (main session) | 18 | 6% |
| Reviewers and specialists | 31 | 10% |
| **Repeat dispatches of a package and role already worked on (round 2+)** | **79** | **26%** |
| WP-73 alone (the focus ring: six implementer dispatches since the install) | 47 | 15% |

The whole run, from its own files:
- **114 work packages**, 26 of them added since the install; 57 plan amendments.
- **1,203 findings**: 786 minor, 267 medium, 107 major. At least 159 are about the run record itself: a cited line
  that moved, a report row, a path written in full.
- **Validator reports**: 729 say `corrected` and 104 say `pass`. Of the 233 now in the root run folder, 95 changed
  nothing, 58 changed only the run record, and 80 touched product or test files.

## Why so much is reworked
1. **Minor findings reopen work.** The orchestrator's "open-findings sweep" folds findings into open packages
   (F-942 into WP-94, F-949 into WP-54's second tester round), and amendments 54 to 57 add packages for findings
   (WP-116 for F-1209). "Use your recommendations" is read as permission to fix every finding in the run.
2. **A bookkeeping loop.** Reports and evidence cite `path:line`. `checks.py citations` and
   `ac_trace.py --require-evidence` hold them exact. Every later edit moves lines, so the next validator corrects
   the citations, logs a minor finding for it and commits. Example: WP-54's validator moved one citation from `:73`
   to `:74`, and WP-76's validator rewrote four line citations in `cause.md` and logged F-1211.
3. **Every follow-up gets a validator**, even one that changes only a comment or a report (138 validator
   sessions for 121 maker dispatches).
4. **The rework cap is lifted by a general instruction.** 0.7.1's cap of two rework rounds did fire on WP-73's
   fifth tester dispatch. The orchestrator then took the owner's standing "use your recommendations" as the
   override, and the implementer reached its tenth invocation.
5. **Run size.** With 114 packages and about 77 criteria across 10 feature groups, every dispatch note carries the
   run's accumulated rules: the median dispatch file is 7.5 KB, and each agent starts at about 35k tokens of context.

## Proposed changes
1. **Minor findings never reopen work.** A minor finding is logged and listed for the owner at delivery. It gets
   no dispatch, amendment or package during the run, unless the agent that found it can fix it inside its own
   current dispatch and scope. The open-findings sweep takes only major findings, and medium findings that fall
   inside an open package's own criteria. Engine: `run.py amend` refuses an amendment whose findings are all minor
   (`--reason` with owner words still overrides).
2. **Cite by file and symbol, not line.** Run-record citations use `path` or `path#Symbol`. A `path:line` that no
   longer matches is not an error: `checks.py citations` and `ac_trace.py` check only that the file exists (and
   the symbol, when one is given). Validators never edit the run record for citations and never log a finding
   for one.
3. **Re-validate only what changed.** A validator runs only when product or test files changed since the last
   validated commit of that package and role. A follow-up that changes only comments, reports or the run record
   is checked by the Build Coordinator's diff, and `package-status` accepts it.
4. **Only words that name the package lift the rework cap.** `run.py dispatch --reason` past the cap must name
   the package (as `pr.py complete` must name the PR). A general "use your recommendations" stops the package
   and lists it for the owner.
5. **Owner decision: run size.** Warn at the plan gate when a run has more than about 30 packages or 4 feature
   groups, and recommend one run per group. Cost: more runs to start, and shared work across groups needs
   ordering.

## Estimates (not measured)
Items 1 to 4 target the 79M of repeat dispatches and the 58 record-only validator rounds. A plausible saving on
a run like this is 20 to 30% of its total. That is an estimate: what any one change saves on a live run has not
been measured.

## For the run that is live now (no code)
The owner can say this to the orchestrator: "From now on: minor findings are logged for me and not fixed in this
run, so no dispatch, amendment or new package for them. Don't correct or re-validate line numbers in reports and
evidence. No validator for a follow-up that touched only comments, reports or the run record. 'Use your
recommendations' doesn't lift the rework cap: when a package reaches it, stop that package and list it for me.
Finish the open packages in the brief and add no new ones."
