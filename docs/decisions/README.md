# Architecture Decision Records

Every significant decision is written down before it is built: the context, the options
considered, and the trade-offs accepted. Records are never deleted or renumbered. When a
decision changes, the old record keeps its text and gains a status banner pointing to the
record that replaced it.

Evidence behind several of these decisions lives in
[`docs/learnings/observation_testing.md`](../learnings/observation_testing.md).

## Index

| ADR | Subject | Direction | Status |
|---|---|---|---|
| [01](adr-01.md) | Project name and repository structure | Routing (retired) | Name stands; structure superseded by 03 |
| [02](adr-02.md) | Scoring criteria and heuristic values | Routing (retired) | Superseded by 06 |
| [03](adr-03.md) | Model selection, harness detection, package namespace | Routing (retired) | Partly superseded by 06 |
| [04](adr-04.md) | Interception strategy and model resolution | Routing (retired) | Deferred by 06 |
| [05](adr-05.md) | Routing cadence and prompt cache economics | Routing (retired) | Partly superseded by 06; corrected by 07 |
| [06](adr-06.md) | The pivot from model router to session flight recorder | Flight recorder | Complete; corrected by 07 |
| [07](adr-07.md) | Session logs as the source of truth: format, per-call record, version policy | Flight recorder | Complete |

The routing-era code is preserved under the `iteration-1` git tag.
