---
id: WP-01
segment: <segment>
status: planned          # planned | building | done; the Build Coordinator keeps it current
depends_on: []          # packages that must merge first; each needs a line under ## Series reasons
pr_group: WP-01          # its PR: its own id, or a slug shared with packages that can't be reviewed apart
findings: []             # a package added for findings names them; one for minor findings only isn't built
blocks: []
---

# WP-01 — <segment>: <what this package delivers>

## Acceptance criteria
<!-- REQUIRED. The package is done when every line here passes, and only then. -->
- Serves: AC-1, AC-3            <!-- brief criteria this package satisfies (all or part of) -->
- **WP-01.1**: <package-level checkable criterion, e.g. "the mapper maps every field of X to Y, nulls to the Null Object">
- **WP-01.2**: <...>

## Context pack (load exactly these)
<!-- Pointers only: a path, `path#Heading` or `path:line-line`. Never paste content here; the agent reads
     it at the source. -->
- `.fyzxsflow/docs/tech/<stack>.md`
- `.fyzxsflow/docs/segments/<segment>.md`
- `.fyzxsflow/docs/architecture.md` §<section>
- canonical examples: `path/...`, `path/...`
- brief sections: Problem, AC-1, AC-3

## Scope
<!-- Every path this package may change: the lane's implementer and tester are held to it (lanes.py grant adds
     a granted scope-request). A folder ends in /; * and ? glob. -->
- create: `path/...`
- change: `path/...`
- derived: `path/...` — <regenerated from what (a golden doc, snapshot or generated file the change makes stale)>

## Series reasons
<!-- One line per depends_on entry: why this package can't build in parallel with it (waves.py checks it).
     Reasons: contract (consumes what it produces) | same file (both change a file) | shared resource (a locked
     Runner mode, e.g. the local database) | risk first (a risky package goes alone, early). Delete when none. -->
- WP-00: contract — <what it consumes from that package>

## Contract
- produces | consumes: <shape>

## Flag plan
<!-- Exactly one of these three lines, filled in (ac_trace.py checks it). `not-required` only when the
     project Policy or the brief's `flags:` allows it. -->
- flag: `<name>` · default: off · owner: <owner> · expiry: <date> · read at: <the one seam, per feature-flags.md>
- unflaggable — reason: <why>; revert: <how>; goes to the plan gate
- not-required (<project policy | owner, this run>) — revert: <how, e.g. revert the commit and redeploy>

## Done check
- Runner: `--quick --scope <project | test filter>`
- every acceptance criterion above has evidence in the implementer and tester reports

## Size
<estimate, 30–120 minutes; split if larger>
