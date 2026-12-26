# ADR-07: Session Logs as the Source of Truth

**Date:** 2026-12-25
**Status:** Complete

**Builds on:** ADR-06.
**Corrects:** one explanation in ADR-06, and ADR-05's assumption that a model switch
discards the whole cached prefix (see *Correction to ADR-06*).

---

## Context

ADR-06 made Claude Code's local session logs AvIator's only data source. Those logs are not
documented: Anthropic documents where session data is stored and how long it is kept, but
not the entry types or fields, and makes no promise that the format is stable.

Before writing a parser, the format was established from real logs, recorded as it happened
in [`docs/learnings/session_logs.md`](../learnings/session_logs.md). This record keeps the
findings the parser depends on, corrects the ones that were stated too strongly, and sets the
rules the parser is built on.

Two bodies of evidence are used throughout:

- **The probe:** one throwaway session written by Claude Code 2.1.358. It exercised a model
  switch, a subagent, plan mode, a manual compaction, a resume, later switches across Opus,
  Sonnet and Haiku, and three interrupts.
- **The local corpus:** 39 transcripts in 20 session folders across 10 projects, written by
  25 Claude Code versions (2.1.222 to 2.1.358). It holds 4,296 assistant entries and 1,299
  `api-request` entries. Transcripts are deleted after 30 days by default, so this is the
  last 30 days of use on one machine.

---

## What the logs contain

**A session is a transcript plus a folder.** `<session-id>.jsonl` holds the main
conversation. The `<session-id>/` folder beside it holds one transcript per subagent
(`subagents/agent-<id>.jsonl`, with a `meta.json` whose `toolUseId` matches the spawning
`Agent` tool call), compaction calls (`subagents/model-calls/calls.jsonl.record`), large
tool outputs (`tool-results/`) and the session title. A parser that reads only the main
transcript misses subagent and compaction costs.

**One API call is several entries.** Claude Code writes one `assistant` entry per content
block, numbered by `apiBlockIndex`, and every entry repeats the full usage of the call.
`requestId` identifies the call. Summing entries counts a three-block call three times. In
the probe, every block of a call carried identical usage.

**Each call has a request record.** An `api-request` entry, linked from the assistant
entries through `requestRef`, records when the request was sent, which part of the harness
sent it (`querySource`), the request parameters, and the cache breakpoints. Request bodies
are stored incrementally, each pointing at an earlier request.

**Usage is detailed enough to price.** Each call records input, output, cache reads, and
cache writes split by 5-minute and 1-hour lifetime. In the probe, main-thread writes were
all 1-hour and subagent writes all 5-minute, consistent with how Claude Code documents its
choice of lifetime. `usage.iterations[]` breaks a call into the main model's work and any advisor
consultation, which the docs say is billed at the advisor's own rates. Thinking tokens are
reported separately but are already included in `output_tokens`.

**Both sides of the model question are recorded.** `message.model` is the model that
answered and `requestedModel` is the model asked for. In every call observed the two
matched, so a call where they differ has not been seen; treating `message.model` as the
answering model is the documented meaning, not something the logs have demonstrated.

**Order needs the chain, not the file.** Lines are written asynchronously and were written
out of timestamp order around the compaction. The `uuid` → `parentUuid` chain gives
conversation order: it starts at the first user entry, restarts at a compaction boundary
(which points back through `logicalParentUuid`), and forks at tool calls. In four of the
five forks in the probe, the next block of the response and the tool result were both
children of the `tool_use` block; in the fifth, the next block hung off the tool result.
Every parent resolved.

**Interrupts leave three different traces.** Interrupting during thinking leaves an
`api-request` and nothing else. Interrupting mid-response leaves the blocks received so far,
with `stop_reason: null`, an empty `iterations[]`, and usage that is a snapshot from the start
of the stream: input and cache figures are real, but `output_tokens` read 2 after 498
characters of text had streamed. Rejecting a tool at its permission prompt leaves an error
tool result and an interruption marker. Across the corpus, all 9 entries with
`stop_reason: null` had an empty `iterations[]`.

**Some requests are never answered.** A small number of `api-request` entries have no
assistant entry. In the corpus, these were followed within seconds by a request built on
them with the same shape, which looks like a resend. A request cancelled during thinking
leaves the same trace. Neither carries usage.

**Part of the prompt survives a model switch.** Every switch in the probe read about 16.9K
cached tokens on the new model (16,858 to 16,859), across Opus 5.5, Opus 5.6, Sonnet 5.5
and Haiku 5.5, and logged a cache-miss diagnosis for the rest (`model_changed` on three
switches; `previous_message_not_found` on the switch that followed the 7.7-hour gap). What those tokens contain was
not measured: request bodies were deliberately not read. The fixed tools-and-system prefix
measured in `observation_testing.md` was 37,489 to 41,825 tokens, so the surviving share is a
part of the fixed prefix at most, not all of it. The first cache breakpoint on every request
carries `scope: "global"`, which the docs don't describe, and is the likeliest explanation.

Three limits on that finding:

- **It does not contradict the documentation.** The docs key the cache per organization and
  workspace, not per machine. The local logs cover 30 days on one machine, so they can't show
  that a model had never been used anywhere in the workspace.
- **Cache expiry was not isolated.** The switch to Haiku came after a gap of about 7.7 hours,
  well past the 1-hour lifetime, but a model switch at the same moment means the session's
  own cache expiring was not tested on its own.
- **Equal counts on four models are one data point.** They suggest the four models tokenize
  that text the same way. They do not establish a shared tokenizer.

**Haiku accepted Claude Code's real request settings.** Haiku 5.5, selected through Claude
Code, accepted `effort`, adaptive thinking, and the same cache breakpoints with no errors.
This does not contradict ADR-06's Haiku failures, which were Haiku 4.5 receiving requests
rewritten by a proxy.

**The format has changed and will change.** Every entry records the Claude Code `version`
that wrote it. Across the corpus, the fields that cost depends on (`requestId`, the cache
write split, `iterations`, `speed`, `inference_geo`) are present in all 25 versions. Others
first appear partway through: `apiBlockIndex` in 2.1.260, `advisorModel` in 2.1.275,
`requestedModel` in 2.1.295, `api-request` and `requestRef` in 2.1.309, and
`promptCacheRequested` in 2.1.318. A change to the format could quietly break AvIator's
numbers rather than crash it.

---

## Decision

### Session scope

A session is its main transcript plus everything in its session folder. Subagent calls are
joined to the call that spawned them through `toolUseId`. Compaction calls are read from
`model-calls/`.

### Ordering

The `uuid` → `parentUuid` chain gives the order of entries. Timestamps give the gaps between
calls, which is what cache lifetime depends on. File order is not used.

### One record per API call

The parser produces one record per API call, keyed by `requestId`. A call's entries collapse
into one record and its usage is counted once; if its blocks disagree on usage, the record is
flagged. Iterations stay nested inside the record rather than becoming records of their own,
because an advisor iteration is priced at a different model's rates than the call around it.
`<synthetic>` entries are not API calls and produce no record.

| Group | Fields |
|---|---|
| Identity | `call_id`, `session_id`, `kind` (`main`, `subagent`, `harness`), raw `query_source`, `uuid`, `parent_uuid`, `agent_id`, `spawned_by`, `thread_type` |
| Time | `sent_at`, `first_block_at`, `cc_version` |
| Models and settings | `answered_model`, `requested_model`, `advisor_model`, `effort`, `thinking`, `permission_mode` |
| Tokens | `input_tokens`, `output_tokens`, `thinking_tokens`, `cache_read_tokens`, `cache_write_5m`, `cache_write_1h`, `iterations[]`, `speed`, `inference_geo`, `service_tier`, `server_tool_use` |
| Cache | `cache_ttl_requested`, `cache_breakpoints`, `cache_miss` |
| Content | `block_count`, `block_types`, `stop_reason`, `tool_uses[]`, `tool_results[]`, `compaction` |

The source of each field is listed in `session_logs.md` under *Draft per-call record*. Three
rules matter beyond that list:

- **`sent_at` is the send time**, taken from the call's `api-request` (for compaction, the
  `sent` record). Block arrival times can be out of order, and the docs measure cache
  lifetime from the start of the request.
- **Cost is computed from `iterations[]`**, as the docs direct. When `iterations[]` is empty,
  top-level usage is used as a single main-model iteration. Thinking tokens are reported but
  never added to output, since output already includes them.
- **`cache_miss` is diagnostic only.** The docs describe its missed-token counts as estimates
  from byte lengths, so it explains a cost but is never used to compute one.

### Interrupted and unanswered calls

A call with `stop_reason: null` is treated as interrupted. Its input and cache tokens are
priced from the stream-start snapshot. Its `output_tokens` is recorded as unknown, not as the
snapshot's placeholder, and an `output_estimate` is made from the streamed text using the
token estimation method below. The estimate is likely low, because the size of the thinking
can't be recovered.

Each session also reports `unanswered_requests` (requests no assistant entry answers) and
`interrupted_calls`, so a report can say how much of a session it could not fully price.

### Token estimation

The logs record tokens per call, not per piece of content, so the tokens a tool result added
have to be estimated. AvIator estimates them from character counts, with a separate
characters-per-token ratio for each of three content classes: **prose, code, and JSON**.

Text is classified with the code detection from Iteration 1 (`code_score`, preserved under the
`iteration-1` tag), plus a check for JSON. The classifier carries over; the ratios do not.
Iteration 1's multiplier was tuned to place queries in scoring bands, never against real
token counts, so each class's ratio is calibrated against measured values instead.

The measured value comes from consecutive calls inside a tool loop. Between call N and call
N+1, the cached prompt grows by call N's own response, the tool results, and small
harness-injected context. So the cache write on call N+1, minus call N's output, approximates
the tool results plus that injected context. That residual is never exact and is not used as
the record's value:

- **The record always carries the heuristic estimate.** One method, applied the same way to
  every tool result and to interrupted output.
- **The residual calibrates the ratios** and checks each estimate. A record whose estimate
  and residual disagree is flagged.

### Minimum supported version

AvIator supports sessions written by **Claude Code 2.1.309 or later**, the first version in
the corpus that writes `api-request` entries. Without them there is no send time, no
`querySource` (so no reliable `kind`), and no request parameters or cache breakpoints.

- **Below 2.1.309**, a session is skipped with a notice naming its version.
- **Above the newest version AvIator has been checked against**, a session is parsed with a
  warning that the format may have changed.

Per-field fallbacks for older sessions were rejected. Each fallback would give a field a
different meaning depending on the version, and sessions that old leave the logs within 30
days under default retention. The range AvIator has been checked against is stated wherever
it is published; today that is 2.1.309 to 2.1.358.

---

## Correction to ADR-06

ADR-06 explains the 37,489 cached tokens read at the start of every new session by saying
"every Claude Code session shares that prefix." The measurement stands. The explanation
assumed a cache shared only within one model and one user's history, and that is not
established. The docs key the cache per organization and workspace, and the probe saw part
of the prompt survive switches to models with no use in the local logs, likely through the
globally scoped first breakpoint. ADR-06's conclusion is unchanged: switching models at the
start of a session is not free. The share of the prompt that survives a switch is a measured
quantity, not zero and not the whole prefix.

---

## Consequences

- The parser reads whole session folders, orders entries by the chain, and emits one record
  per API call. Every AvIator feature reads those records, as ADR-06 set out.
- Sessions from before 2.1.309 are not reported. On a machine that has since upgraded, they
  age out of the logs within 30 days by default.
- Interrupted calls and tool-result tokens carry estimates, and the report says so. Costs
  built on them are approximate, not billed amounts.
- ADR-05's assumption that a model switch discards the whole cached prefix does not hold
  exactly. Anything that prices a switch has to account for the share that survives.
- Each new Claude Code release is a possible format change. The supported range only grows
  when a release has been checked.

---

## Deliberately deferred

- **Orphaned and superseded transcripts** (`.orphaned-…jsonl`, `.jsonl.superseded-<ts>`):
  whether to exclude them or merge them into their session.
- **Sibling order at a tool-call fork:** whether the response's next block or the tool result
  comes first when both hang off the same `tool_use`.
- **Splitting unanswered requests** into resends and cancellations. A cancellation may be
  billed; a resend probably is not. The count is reported as one number until the two can be
  told apart.
- **How the compaction call's record is joined to its `compact_boundary` entry.**
- **The tolerance** at which a token estimate and its residual count as disagreeing.
