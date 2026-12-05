# OpenSpec changes as FyzxsFlow input (`/flow-openspec`)

Status: **built** (0.7.0). Written 2026-12-02. Decisions settled by the owner 2026-12-04: 1 (a), 2 (b), 3 (a), 4 (b), all as recommended.

## The ask (owner, verbatim)
"I'd very much like to have a version of FyzxsFlow that is good at taking in OpenSpec generated "to build" files.
Maybe a /flow-openspec {open spec info/file/name} command that will best process open spec into the form that the
rest of the fyzxsFlow can use best"

Goal in one sentence: `/flow-openspec <change>` turns an OpenSpec change folder into a FyzxsFlow run whose brief,
plan and proof trace back to the change's requirements and scenarios, so the rest of the flow runs unchanged.

## What OpenSpec hands us (format as documented, Fission-AI/OpenSpec, read 2026-12-02)
- `openspec/changes/<id>/` holds the change: `proposal.md` (`## Intent`, `## Scope`, `## Approach`), an optional
  `design.md` (`## Technical Approach`, `### Decision: …`), `tasks.md` (`## 1. <group>`, `- [ ] 1.1 …`), an optional
  `.openspec.yaml`, and spec deltas in `specs/<capability>/spec.md`.
- A delta has `## ADDED|MODIFIED|REMOVED|RENAMED Requirements`, then `### Requirement: <name>` (SHALL/MUST text), then
  `#### Scenario: <name>` with GIVEN/WHEN/THEN/AND bullets (plain or bold).
- `openspec/specs/<capability>/spec.md` is the current source of truth. `openspec archive <id>` merges the deltas into
  it and moves the change to `changes/archive/YYYY-MM-DD-<id>/`.
- The CLI has `--json` output for `show`, `validate`, `status` and `archive`. The documented JSON shapes disagree
  between `docs/cli.md` and `docs/agent-contract.md`, so we don't depend on them (see the HOW).

## The mapping (the WHAT)
| OpenSpec | FyzxsFlow | Notes |
|---|---|---|
| `proposal.md` Intent | brief goal and `## Problem` | quoted, cited by path:line |
| `proposal.md` Scope / non-goals | `## Out of scope`, scope seams | |
| Each `#### Scenario:` under ADDED/MODIFIED | one `AC-n (stated)` | Given/When/Then kept word for word; source cited |
| A requirement with no scenario | one `AC-n (stated)` from its SHALL text | Logged as an observation finding: the spec is thin |
| A REMOVED requirement | `AC-n (stated)`: the behaviour is gone | its old scenarios are the test of absence |
| A RENAMED requirement | no AC; a note under Constraints | |
| `design.md` decisions | `## Constraints`, as settled decisions | the Code Indicator follows them; departing from one is an `owner-decision` |
| `tasks.md` | input to the Build Coordinator | how binding it is is **decision 1** |
| Existing `specs/<cap>/spec.md` scenarios of a MODIFIED capability | regression guards | **decision 4** |
| Close-out | ticked tasks, archived change | **decision 2** |

Every stated AC carries its source so a reviewer can walk either way:
`- **AC-4** (stated): Given …, when …, then … <!-- openspec: auth-session / Requirement: Idle timeout / Scenario: Expires after 30 min -->`

### Worked example
A change `add-idle-timeout` with one ADDED requirement ("The system SHALL end idle sessions") that has two scenarios,
one MODIFIED requirement with one scenario, and `tasks.md` holding groups 1 (API, 3 tasks) and 2 (UI, 2 tasks):
- The brief gets AC-1 and AC-2 (the two ADDED scenarios) and AC-3 (the MODIFIED scenario), all `(stated)`. Under
  decision 4 (b) it also gets AC-4 and AC-5 `(inferred)`, copied from the capability's two scenarios this change
  doesn't touch, as "unchanged" guards.
- Under decision 1 (a), the Build Coordinator might make WP-01 (API, tasks 1.1–1.3) and WP-02 (UI, tasks 2.1–2.2)
  and record the trace `1.1→WP-01 … 2.2→WP-02`. `openspec_trace` fails if any task maps nowhere without a reason.
- Under decision 2 (b), the roll-up PR ticks all five tasks and includes the archive commit, so
  `openspec/specs/auth-session/spec.md` changes in the same PR as the code.

## Decisions for the owner
1. **How binding is `tasks.md`?** The Build Coordinator normally cuts work packages by segment. `tasks.md` is
   OpenSpec's own breakdown, written before anyone looked at the code. **(a)** Advisory: packages are cut the
   FyzxsFlow way, and every task maps to a package or is dropped with a reason (a script checks this). **(b)** Binding:
   one package per task group. Simple, but it overrides segment splitting and parallel lanes. **(c)** Ignore it.
   *Recommend (a): you keep FyzxsFlow's planning, and you can still see that nothing in the task list was lost.*
2. **Write back to OpenSpec at the end?** **(a)** Read-only: the flow never touches `openspec/`. **(b)** Tick each task
   in `tasks.md` as its package is done, and add an `openspec archive <id> --yes` commit to the roll-up PR, so the
   living spec merges with the code and both can be reverted together. This needs the `openspec` CLI, and the step
   can be switched off per project or run (`openspec-archive`). Without the CLI it only ticks tasks and says the
   archive is left to you. **(c)** Tick tasks only.
   *Recommend (b): the spec changing in the same PR as the code is what OpenSpec is for.*
3. **When the spec turns out wrong mid-run** (a scenario contradicts the code, or two scenarios conflict): **(a)** fix
   the delta in `openspec/changes/<id>/` after you approve the `owner-decision`, and regenerate the affected ACs as
   `(stated, amended (owner, …))`, so the archived spec matches what shipped. **(b)** Amend only the brief and leave
   the change folder alone. *Recommend (a): otherwise the archive writes a spec the code doesn't satisfy.*
4. **Inferred criteria on top of the spec.** For a prompt, the Work Summarizer adds inferred ACs (other surfaces,
   paging, "unchanged" guards). **(a)** None: the spec is the whole contract. **(b)** Only "unchanged" guards, taken
   from the existing scenarios of each MODIFIED capability, tagged `(inferred)`; nothing that widens scope.
   **(c)** The normal inference. *Recommend (b): the guards come from your own spec, so they're cheap and
   well-founded, and the spec's scope stays as written.*

## Decided by me (reasoning, revert cost)
- **No new agent.** The Work Summarizer gains an `openspec` source mode, like its greenfield mode. *Why:* this is
  translation, not a new kind of judgment. *Revert:* delete one section.
- **The parse is a script, not a prompt: `engine/openspec_intake.py`.** It parses the change folder itself (stdlib
  only) and writes `<run>/openspec.json` (requirements, scenarios, tasks, decisions, with path:line for each) plus
  a draft AC list. The Work Summarizer rewords nothing and adds only Problem/Scope prose and inferred ACs. *Why:*
  "gates are scripts", the CLI's JSON shapes aren't settled, and the CLI isn't required. When the CLI is present,
  `openspec validate <id> --strict` runs first as a pre-check.
- **`openspec_intake.py check`** fails when a scenario has no AC, an AC cites a scenario that doesn't exist, or (under
  1a) a task maps to no package and gives no reason. Run in Intake, after Locate and in ship-check (an `openspec` row).
- **Input forms:** a change id (`add-idle-timeout`), a path to the change folder, or a path to any file inside it.
  With none given, list `openspec list` (or the folders) and ask. One change per run. Several ids mean "start one run
  each" (`--worktree`), offered and not assumed.
- **An invalid change stops at Intake** and lists its validation issues. You can say "go anyway".
- **Already-ticked tasks** (`- [x]`) go to the Code Indicator, which checks them against the code. Work already
  present isn't re-done, and its ACs still need evidence.
- **`/flow` routes an OpenSpec change itself** to the same OpenSpec runs section (changed while building: pointing
  the owner to retype the command cost a turn and bought nothing).
- **Tasks are ticked at Deliver on the run branch, not as each package lands** (changed while building: parallel
  lanes would each edit `tasks.md` and their group PRs would conflict; the roll-up PR ends the same).
- **`run.py new --source openspec:<id>`**, recorded like `ado:<id>`.

## Build list (once the decisions are settled)
1. `engine/openspec_intake.py` (parse, draft, `check`) and `engine/tests/test_openspec_intake.py`, with fixture change
   folders covering plain and bold scenario bullets, a requirement with no scenario, REMOVED, RENAMED, an invalid
   change and ticked tasks.
2. `.apm/prompts/flow-openspec.prompt.md`.
3. `run.py`: the `openspec:` source; ship-check gets an `openspec` row.
4. Work Summarizer: an `openspec` mode section. Orchestrator `start.md`: the openspec pre-check and an `/flow` pointer.
5. Build Coordinator: the task→package trace (1a). Code Indicator: design.md decisions as constraints, and ticked
   tasks.
6. Finish (2b): tick tasks, the archive commit, and the `openspec-archive` step in `steps.py`.
7. Docs: README (entry point), HOW-TO (a section), design.md (decision rows), CHANGELOG, version bump.
8. Gate: `python -I engine/tests/run_all.py` green.
