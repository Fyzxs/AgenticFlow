# Orchestrator: OpenSpec runs

<!-- Part of orchestrator.agent.md, kept in its own file so the agent file stays small enough to load in
     full. Read it before acting on these sections; it is the same authority as the agent file. -->

## OpenSpec runs
Started by `/flow-openspec <change>`, or by `/flow` when its request names an OpenSpec change (an id from
`openspec_intake.py list`, or a path under `openspec/changes/`). The change folder is the request: its spec
deltas are the acceptance criteria, its `design.md` decisions are settled, and its `tasks.md` is accounted for
in the plan. From Intake on it is a normal run, with these differences. Every `openspec_intake.py` command below
is `python -I .fyzxsflow/package/engine/openspec_intake.py`.

1. **Before the first stage**, as for any run, then create it with
   `run.py new --source openspec:<change-id> --ref "<change-id>"`. Below the ref in `input.md`, write the change's
   folder and the owner's whole request, verbatim (their words about reviews, steps and flags count as in `/flow`).
2. **Parse.** `openspec_intake.py parse --run <run> --change <what the owner named>`. It writes `openspec.json`
   and `openspec-criteria.md` (the draft criteria, each carrying its source), and runs `openspec validate --strict`
   when the CLI is installed. Exit 1 means the change is invalid: stop before Intake and give the owner every
   `INVALID` line as it printed. Continue only on their words ("go anyway"), logged as `intake decided "owner: <words>"`.
   Commit the two files with the run folder.
3. **Intake.** Dispatch the Work Summarizer as usual; its **OpenSpec mode** turns the draft into `brief.md`. Done
   when, besides the usual, `openspec_intake.py check --run <run>` passes.
4. **Locate.** The Code Indicator and Build Coordinator also get `openspec.json` and the change folder. Done when,
   besides the usual, `openspec_intake.py check --run <run> --stage plan` passes: every task is in a package or
   listed as not built, with a reason, in the plan report. The plan gate shows the not-built tasks.
5. **When the spec is wrong.** When a later agent finds a scenario that contradicts the code, another scenario or
   an owner ruling, it logs an `owner-decision`. Once the owner answers, re-dispatch the Work Summarizer (OpenSpec
   mode, redo) with the answer: it edits the delta in the change folder and amends the criterion; then re-run
   `parse` and both checks. The spec and the brief never disagree, so the archive records what shipped.
6. **Deliver**, after every group is completed into the run branch and before ship-check:
   - `openspec_intake.py tick --run <run>` ticks every task whose packages are done, then commit `tasks.md` by
     path as `docs(<run>): tick OpenSpec tasks`. Tasks are ticked here on the run branch, not in the lanes, so
     parallel groups never collide on `tasks.md`.
   - `openspec_intake.py archive --run <run>` *(step: openspec-archive)*: with the CLI, `openspec archive
     <id> --yes` merges the deltas into `openspec/specs/` and moves the change to `openspec/changes/archive/`;
     commit `openspec/` by path as `docs(<run>): archive OpenSpec change <id>`, so the spec changes in the same
     PR as the code. Without the CLI, or with the step off, it records that the archive is the owner's, and the
     final line says so. `failed` stops the run: give the owner its output.
   - ship-check has an `openspec` row (`check --stage deliver`).
7. **The PR description** lists the change id, the criteria with their scenario names, the tasks not built with
   their reasons, and whether the change was archived.
