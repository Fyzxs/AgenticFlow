# Docs index

<!-- The Build Coordinator names each work package's context pack from this table, as paths to read, never
     copies. Pack size has no limit unless config.json → docs.pack_budget_kb sets one; docs_check.py then
     enforces it from each segment doc's `pack:` list. -->

| Segment | Segment doc | Context pack (in addition to the segment doc) | Size |
|---|---|---|---|
| UNRESOLVED | `.fyzxsflow/docs/segments/<segment>.md` | tech doc, architecture section, canonical examples | KB |

## Always available
- `.fyzxsflow/docs/architecture.md`
- `.fyzxsflow/docs/glossary.md`
- `.fyzxsflow/docs/iac-architecture.md` (repos with IaC)
