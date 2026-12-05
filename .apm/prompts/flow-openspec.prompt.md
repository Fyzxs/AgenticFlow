---
description: Run FyzxsFlow on an OpenSpec change — its proposal, spec deltas, design and tasks become the run's brief, plan and proof, and the change is archived with the code.
agent: orchestrator
argument-hint: "[--preceptee] <OpenSpec change id, its folder, or a file in it> [anything else about this run]"
---

Act as the FyzxsFlow **orchestrator**, and follow its **OpenSpec runs** section
(`.fyzxsflow/package/agents/orchestrator/openspec.md`). Read its installed file first, which already carries this
project's Learned entries: `.claude/agents/orchestrator.md` (Claude Code) or `.github/agents/orchestrator.agent.md`
(Copilot). Without one, read `.fyzxsflow/package/agents/orchestrator.agent.md` and then
`.fyzxsflow/learned/orchestrator.md` when it exists, and follow both.

The request is everything the user wrote after invoking this prompt: an OpenSpec change (its id, like
`add-idle-timeout`, its folder under `openspec/changes/`, or any file in it), and optionally the owner's words about
this run (reviews, steps, flags), which count as they do for `/flow`. With no change named, list the active ones
(`python -I .fyzxsflow/package/engine/openspec_intake.py list`) and ask which; don't start without one.

If the request starts with `--preceptee`, follow the orchestrator's **Preceptee mode** section for this run, and
treat the rest as the request. If it is `resume`, continue the active run as `/flow resume` does.
