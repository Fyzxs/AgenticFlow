# Token reduction plan

Status: Release A built in 0.7.1 (2026-12-20); B to E are proposals. Source: transcripts of two real runs plus two small sessions on one
large project (875 transcripts, flow 0.6.x), analysed by ten read-only agents.

**Unit.** M eq = million input-token equivalents: input 1, 5-minute cache write 1.25, 1-hour write 2, cache read 0.1, output 5.
Total 1,012M eq. It ignores model price. From the host's own cost records, one Opus eq costs about 1.9x one Sonnet eq.

**Labels.** *Measured* = counted from usage records. *Replayed* = real call sequence run through a cost model.
*Estimated* = rests on a stated assumption. No change has been run live.

## Where the tokens go (measured)

| Role | Dispatches | % of eq | % of cost (price-weighted, estimated) |
|---|---|---|---|
| validator | 329 | 30.5 | 34 |
| build-coordinator | 27 | 21.7 | 24 |
| tester | 124 | 9.8 | 6 |
| implementer | 128 | 9.6 | 6 |
| general-purpose (mostly not flow work) | 40 | 7.0 | 7 |
| main session | 4 | 5.1 | 5 |

- Cache reads 55%, cache writes 29%, output 15%. The cost is carried context, not writing.
- About a tenth of the total was owner work outside any run.
- The engine's own output is not a problem: 3.6M for the scripts, 0.4M for the Runner.

## Expected result

Applied one after another, so nothing is counted twice, the savings below come to about 28% if every estimate holds and about
15% if each delivers half. Plan for 15-28%.

## Release A: small and mechanical

Built with one change: the form check gates the validator's dispatch, not `stamp`, so the dear step is what stops and a
refused stamp can't block the next hand-off. A1 and A2 were checked live in a bare project: validator and implementer
startup fell from about 25K tokens to 13K, and the coordinator's writes went to the 1-hour cache. The saving on a real
run is still to be measured.

### A1. Limit the tools of generated agents. 76M (7.5%), estimated from measured block sizes
Each flow agent starts at about 56K tokens; 18K is tool definitions and 12K is the skill list and deferred tool names. Agents
whose definition sets `tools:` start at 33-34K.
- `engine/install.py`: add `with_tools` beside `with_model`, Claude host only, writing `disallowedTools`.
- Default: `Skill`, and `Agent` for roles that don't dispatch. Roles seen using `Agent`: build-coordinator, repo-cartographer,
  code-indicator, reviewer-narrow (decide whether the last two should).
- `PowerShell` only when Git Bash is present (22 validators and 11 implementers used it).
- `config.json`: a project list of extra entries, for example MCP servers no flow role needs.
- Use a deny list, not an allow list: 6 implementers and 1 validator needed browser tools.
- Accept: one dispatch per main role; first-call usage falls by 15K or more, and the agent still hands back, uses `Monitor`
  and finishes. That denying `Skill` drops the skill list is seen in transcripts, not documented: confirm it here.

### A2. One-hour cache for the build-coordinator only. 32M (3.1%), replayed
It waits on agents past the 5-minute cache life: about 190 full-context rewrites, 49-51M (measured by three agents separately).
- `build-coordinator.agent.md` frontmatter: `experimental: {cacheTtl: 1h}`; `copilot_frontmatter` must drop it.
- Ignored while a subscription draws on usage credits. Mostly superseded by B1. Do not set it for every role: that costs 39M more.

### A3. Catch form errors before hand-back. Up to 29M (2.9%), estimated
67% of validator findings on makers are report, citation or bookkeeping slips. `cmd_stamp` (`engine/run.py:473`) finds the same
problems but only prints warnings, after the maker has gone.
- Makers run the report check themselves as their last step and fix what it names; `stamp` then refuses (exit 3) instead of warning.
- `validator.agent.md`: drop the citation step; one finding per dispatch for all wording slips; a shorter report.
- An overclaimed `met` stays a real finding.

### A4. Bugs and missing guards
- **Scope slash (confirmed in code), about 3M.** `engine/waves.py:72` strips the trailing `/`; `engine/lane_resolve.py:81` needs it
  to match a folder, so a lane can't write inside a folder its own scope lists. Keep the slash, normalise only where
  `waves.py:252` compares scopes, and add a test.
- **`partial` refutes for good (confirmed), 2.5M.** `engine/ac_trace.py:217`: refute only on `not met`; a validator's later `met`
  clears a `partial`.
- **Stale base, 17M once.** `engine/run.py:132-163` never fetches. One run started 470 commits behind. Fetch, and refuse a base
  behind its remote unless overridden.
- **The 2-round cap is prose only (confirmed).** 36M was spent after a package's second rework round. `run.py dispatch` counts
  rounds and refuses a third without a logged reason. The override matters: one round-four check found the worst product bug.

## Release B: the build coordinator. 70M (6.9%), replayed together

| Change | Alone |
|---|---|
| B1. `run.py wait <run> --max 270`: blocks until a report lands, so the cache stays warm | 39M |
| B2. Hand over to a fresh coordinator about every 10 agents | 29M |
| B3. `run.py advance <run> --wp <id>`: check, trace, review check, status, ledger, commit by path, next dispatch | 16M |

- **Do not use one coordinator per PR group.** One model showed 66-80M saved, but it treated the work as a single sequence.
  The replay with the real parallel lanes shows 23M *more*, because each coordinator then waits alone.
- B2 alternative: `autoCompactWindow: 200000` (53-66M modelled). Simpler, but more compactions and more lost detail.
- B1 assumes hand-backs arrive between tool calls. Pilot on one PR group first.
- B3 must refuse files outside the package's scope, and stop loudly when a sub-step fails.

## Release C: validation and rework

- **C1. `run.py dispatch --recheck`, 37M (3.7%), estimated.** Rounds 2+ get the earlier report, the diff since, and the open
  findings, not the full procedure. Only 3 of 92 later rounds found a major or medium product or test defect, but one was the
  worst bug, so keep Opus and let it read the fix's callers.
- **C2. Batch fix rounds, 27M, overlaps C1.** One fix dispatch per segment for all review items, then one validator on the combined diff.
- **C3. No validator on PR bodies, 10M.** Add a script check; `pr-reviewer` takes over deploy and revert claims (10 of 71 findings
  there were medium).
- **C4. Text-only rounds and reviewer notes don't start a validated round, about 9M.**

**Keep:** round-1 validation (42 of 172 found a major or medium product or test defect; nothing deterministic catches a test that can't
fail) and plan validation (79 of 159 findings medium or major).
**Rejected:** one validator per package (modelled 20M worse); resuming the same maker for fix rounds (57.8M against 44.6M).

## Release D: planning

- **D1. Amend mode, about 23M.** Amendments cost 65M in one run. Give `plan.md` an Amend section limited to the named packages, each
  written to its own file, and plan stray findings once per wave. Keep validating them.
- **D2. Join twin and adjacent-layer packages in a lane, 25-43M, estimated.** A package of 1-50 changed lines has a median cost of
  4.5M, against 8.7M above 1,200 lines.
- **D3. `route: light`, 22-35M, estimated.** One maker and one validator that also judges the tests; Runner and Review stay. Only for
  tests, docs, config or up to 50 product lines, and never for contract, UI, migration, IaC or security changes. Size alone is
  unsafe: a 78-line package had a major defect.

## Release E: guidance and small engine options. About 30M together, estimated
- `role-contracts.md`: issue independent reads, greps and git queries in one message. Wording alone may not be followed; measure it.
- `runner.py --wait-lock <s>`, under 270 s a call: 12.7M over four roles.
- Runner verdict prints test counts and an error excerpt: its logs were reopened after 317 of 407 passes.
- Hand-backs: verdict, report path, finding ids, blocker.

## Owner decisions
1. **`omitClaudeMd` for flow agents:** up to 60M, but validators and makers stop seeing the project's rules. Recommend no.
2. **D3's criteria:** what may take the light route. Recommend the list above.
3. **Stray findings:** join the current run or go to a list. Recommend a list, with only blockers joining.
4. **Cheaper validator model:** decided 2026-12-20: the validator moves to `standard` (0.7.1). Untested at full scale (7 narrow
   Sonnet runs), so a package's validators go back up a tier when something later finds a major they passed.

## Not established
- Whether the plugin's path-scoped pointer rules reach lane agents: they loaded in 0 implementers and 0 testers. The likely cause,
  an inference, is that lanes are sibling worktrees. Check this before relying on those pointers.
- Defects missed by any lighter step, beyond the packages replayed.
- Stage-review rework for the larger run, which was unfinished.

## Order
A, then B, then C, D and E. After A and B, rerun the ledger on one new run and compare eq per finished package before going on.
