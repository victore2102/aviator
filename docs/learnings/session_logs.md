# Learnings: Claude Code Session Logs

**Status:** Living document. Appended to as the log format is established.
**Source:** Claude Code's local session logs (`~/.claude/projects/<project>/`) and the files
stored alongside them.
**Last updated:** 2026-12-25, checked against Claude Code 2.1.358.

---

## Purpose

AvIator v1 reads these logs and nothing else (ADR-06), so every field the parser relies on
has to be established from real logs rather than assumed. This document records what the
logs actually contain.

**The format is not documented.** Anthropic documents where session data is stored and how
long it is kept, but not the transcript's entry types or fields, and does not describe the
format as stable. Every finding below is tied to the version it was observed on.

**Nothing identifying goes in this document.** Logs contain real prompts, source code, file
paths, and session identifiers. Only structure, field names, and aggregate numbers are
recorded here.

---

## Method

- **Probe session.** A throwaway session in an empty directory, with harmless prompts,
  exercising one action per question:
  1. a baseline question on Opus 5.5
  2. a manual switch to Sonnet 5.5
  3. one subagent
  4. plan mode
  5. a manual `/compact`
  6. after resuming, a switch to Opus 5.6, a model never used before on this account
- **Survey.** File layout across 20 session folders in 10 projects, with names masked.
- **Inspection.** Structure-only `jq` queries: entry types, key sets, field values for
  models, usage, and identifiers. Message text was not read except to confirm one entry's
  shape.
- **Documentation check.** Anthropic's published docs on the `~/.claude` directory,
  subagents, hooks, and data usage, and the Claude Code changelog.

---

## Findings

Each entry: the prediction made before looking, what the logs show, the evidence (field
names, counts, shapes, never content), and what it means for the parser.

### 1. Where session logs and subagent logs live

- **Prediction:** None recorded.
- **Finding:** A session is a main transcript plus a folder of the same name, not just one
  file:

  | Path | What it holds |
  |---|---|
  | `<project>/<session-id>.jsonl` | Main transcript |
  | `<session-id>/subagents/agent-<id>.jsonl` | One transcript per subagent, same format as the main one |
  | `<session-id>/subagents/agent-<id>.meta.json` | Links the subagent to its spawning call |
  | `<session-id>/subagents/agent-<id>.prefix.json` | Seen once; contents not yet examined |
  | `<session-id>/subagents/model-calls/calls.jsonl.record` | Model calls made outside the conversation, e.g. compaction (see 5) |
  | `<session-id>/tool-results/*.txt` | Large tool outputs moved out of the transcript (33–64 KB seen) |
  | `<session-id>/custom-title.json` | The session's name |

- **Evidence:**
  - Subagent entries carry `isSidechain: true` and an `agentId`.
  - `meta.json` fields: `agentType`, `toolUseId`, `model`, `modelNotNamed`,
    `pickedEffortModel`, `spawnDepth`, `requestShape` (`background`), `finished`.
  - `toolUseId` matches the `id` of the `Agent` tool_use block in the main transcript.
  - Survey across 20 session folders: `subagents/` in 6, `tool-results/` in 3,
    `model-calls/` in 2.
- **Documented elsewhere:**
  - Anthropic's directory docs describe `subagents/` and `tool-results/`. They say
    `tool-results/` also holds user messages too long to send in full, and full-size MCP
    images.
  - They also name set-aside transcripts: `<session>.orphaned-…jsonl` and
    `.jsonl.superseded-<ts>`.
  - `model-calls/`, `.record` files, and `meta.json` fields are not documented.
- **Consequence for the parser:**
  - Read the whole session folder, not just the main transcript.
  - Join each subagent to its parent call through `toolUseId`.
  - Never count orphaned or superseded transcripts as separate sessions.

### 2. Does each assistant entry record the model that actually answered?

- **Prediction:** Yes.
- **Finding:** Yes. `message.model` holds the model that answered. `requestedModel` holds
  the model asked for, and the matching `api-request` entry repeats it in `params.model`.
  Values are undated aliases (`claude-opus-5-5`, `claude-sonnet-5-5`, `claude-opus-5-6`).
- **Evidence:** The manual Opus 5.5 → Sonnet 5.5 switch shows as a change in `message.model`
  between consecutive calls, with `requestedModel` matching. The subagent's `meta.json`
  records its model separately.
- **Consequence for the parser:** `message.model` is the answering model.
  `requestedModel` and `meta.json` give the requested side that model auditing needs.

### 3. Is the cache-write split by 5-minute vs 1-hour TTL present?

- **Prediction:** Present, with writes on the 1-hour TTL.
- **Finding:** Present, as `usage.cache_creation.ephemeral_1h_input_tokens` and
  `ephemeral_5m_input_tokens`. Main-thread writes were all 1-hour; subagent writes were all
  5-minute. Assistant entries also carry `promptCacheRequested` (e.g. `"1h"`).
- **Evidence:** Every main-thread call: 5m = 0. Every subagent call: 1h = 0.
- **Consequence for the parser:** The TTL comes from the log, per call. Main thread and
  subagents can't share one TTL assumption.

### 4. Duplicate entries for one API call

- **Prediction:** One entry per API call, with all content blocks in a list.
- **Finding:** One `assistant` entry per **content block**, numbered by `apiBlockIndex`
  (0, 1, 2, …). **Every entry repeats the full usage of the whole call.** `requestId`
  identifies the call; `requestRef` links its entries to the matching `api-request` entry's
  `id`.
- **Evidence:** In the probe's main thread, 13 assistant entries came from 8 calls. One
  thinking + text + tool_use response produced three entries with identical usage. All 13
  `requestRef` values matched an `api-request` id.
- **Consequence for the parser:** Group by `requestId` and count usage once per call.
  Summing entries overcounts a three-block call three times.

### 5. What marks compaction

- **Prediction:** None recorded.
- **Finding:**
  - A `system` entry with `subtype: "compact_boundary"` and `compactMetadata`: `trigger`
    (`manual`), `preTokens`, `postTokens`, `cumulativeDroppedTokens`, `durationMs`, and the
    preserved messages. The summary itself is a `user` entry with `isCompactSummary: true`.
  - **The compaction API call is not in the main transcript.** It is recorded in
    `subagents/model-calls/calls.jsonl.record` as a `model_call` attachment with
    `source: "compact"`: a `sent` record (request parameters) and a `came` record
    (`requestId`, `stop_reason`, `usage`).
- **Evidence:** Manual compaction: `preTokens` 51,609 → `postTokens` 15,572. The compaction
  call read 44,387 cached tokens and produced 2,596 output tokens; the main transcript has no
  `api-request` or `assistant` entry for it.
- **Consequence for the parser:** A parser that reads only the main transcript misses the
  cost of compaction, and the session total stops matching what was billed. Compaction calls
  have to come from `model-calls/`.

### 6. Timestamp precision against the cache TTL

- **Prediction:** None recorded.
- **Finding:**
  - ISO-8601 UTC with millisecond precision (e.g. `2026-12-25T17:29:42.255Z`), well beyond
    what the 5-minute and 1-hour TTLs need.
  - **File order is not timestamp order:** around the compaction, lines were written out of
    timestamp order.
  - Anthropic's hooks docs say the transcript is written asynchronously and may lag the live
    conversation.
- **Evidence:** An 8-minute gap between main-thread calls stayed warm under the 1-hour TTL.
  The optional cold-cache step (a gap past the TTL) was not run.
- **Consequence for the parser:** Use the `uuid` / `parentUuid` chain for order and
  timestamps for gaps between calls (see *Ordering* below). Don't rely on file order.

### 7. Is plan mode visible?

- **Prediction:** None recorded.
- **Finding:** Yes, in several places:
  - `permission-mode` entries with value `plan`
  - `permissionMode: "plan"` on the user entry
  - attachments of type `plan_mode`, `plan_mode_exit`, and `plan_file_reference`
  - an `ExitPlanMode` tool_use
- **Evidence:** All of the above appear around the plan-mode step of the probe.
- **Consequence for the parser:** Plan-mode calls can be identified, so a policy that treats
  them differently is possible later.

### 8. Where configured models live

- **Prediction:** None recorded.
- **Finding:**
  - The main model is `"model"` in `~/.claude/settings.json`. **`/model` rewrites it**, so a
    switch inside one session changes the default for later sessions.
  - Subagent models are recorded per subagent in `meta.json`. `modelNotNamed: true` means no
    model was specified and the default was used.
  - Every call's requested model is logged (`requestedModel`, `params.model`).
- **Evidence:** The probe's Sonnet switch changed `"model"` in user settings from `opus` to
  `sonnet`.
- **Consequence for the parser:**
  - The log records what was requested per call, so model auditing does not depend on
    reading settings at the time of the session.
  - Settings only show the current configuration, not the configuration at the time a past
    session ran.

---

## Other observations

**The harness logs its own cache-miss diagnosis.**
- `message.diagnostics.cache_miss_reason` has `type` and `cache_missed_input_tokens`.
- Types seen: `model_changed` (2), `messages_changed` (1). Calls with no miss carry no
  diagnostics.

**A switch to a never-used model still read ~16.9K cached tokens.**

| Switch | Cache read | Cache write (1h) | Miss reason | Tokens missed |
|---|---|---|---|---|
| Opus 5.5 → Sonnet 5.5 | 16,859 | 18,620 | `model_changed` | 34,308 |
| Sonnet 5.5 → Opus 5.6 (never used) | 16,858 | 26,068 | `model_changed` | 42,231 |
| Opus 5.6 → Haiku 5.5, after a gap of ~7.7 hours | 16,859 | 42,594 | `previous_message_not_found` | — |
| Haiku 5.5 → Opus 5.5 | 16,859 | 45,285 | `model_changed` | 55,296 |

- The same ~16.9K slice was read on four models across two families, including after a gap
  far longer than the 1-hour TTL. That makes it unlikely the slice is this session's own
  cache surviving.
- The slice counted the same number of tokens on every model (16,858–16,859), so for this
  text the token counts of Opus 5.5, Opus 5.6, Sonnet 5.5, and Haiku 5.5 are effectively
  identical.
- Haiku 5.5 accepted the same request settings as the larger models: `effort: medium`,
  adaptive thinking, and the same cache breakpoints. No errors; nothing was stripped.

- The prediction for the Opus 5.6 switch was a `model_changed` miss, with the read limited
  to the system prefix. Both held.
- A model with no prior use can't have a warm cache from this account. So the ~16.9K read
  is not explained by per-model warmth, and its source is unknown.
- This contradicts the assumption in ADR-05 that a model switch discards the entire cached
  prefix. A replay model has to treat the share of input that survives a switch as a
  measured parameter, not zero.
- **A likely lead:** every `api-request` sets its first cache breakpoint on `system[1]` with
  `"scope": "global"`, while the other breakpoints carry no scope. A globally scoped cache
  entry would explain a read that doesn't depend on this account's history. How far that
  scope extends (across models, across accounts) is not established.

**`api-request` entries record each call's parameters.**
- Fields: `params`, `querySource` (`repl_main_thread`, `agent:custom:<name>`), and
  `thread.type` (`create` for a new turn, `continue` inside a tool loop).
- `api-request-blob` entries hold request message bodies by hash. Anthropic's docs say the
  transcript includes the system prompt, tool definitions, and request parameters, so the
  fixed prefix may be measurable from these.
- Not yet examined, deliberately, because they may contain content.

**Request bodies are stored incrementally.**
- Each `api-request` points at an earlier one through `base` (that request's `id`).
- `keep` is how many messages it reuses from that base, and `tail` holds the messages added
  after them.
- Rebuilding one request's full body means walking its chain of bases.
- `shapeHash` matches between requests with the same structure; `requestDigest` differs.

**Some requests get no response.**
- 8 of 1,299 `api-request` entries in the last 30 days have no `assistant` entry referencing
  them.
- In every case the next request has the unanswered one as its `base` and the same
  `shapeHash`, and was sent 0 to 34 seconds later. This looks like a retry or a resend of
  the same request.
- In the probe, the unanswered request and its replacement were 0.24 s apart, during a model
  switch. No error entry was written for any of the eight.
- Whether an unanswered request was billed isn't recorded: it carries no usage. A request
  that failed before generating anything is probably not billed. One interrupted mid-stream
  might be, with no usage logged.
- `querySource` values seen across the corpus also include `sdk`.

**Interrupted requests leave three different traces.** Tested in the probe by pressing Esc
at three points:

| Interrupted | What the log shows |
|---|---|
| During thinking, before any block arrived | The `api-request` only: no assistant entry and no interruption marker. It counts as an unanswered request |
| Mid-response, while text was streaming | Assistant entries for the blocks received so far (thinking, then 498 characters of text), each with `stop_reason: null` and an empty `iterations[]`, then a `user` entry `[Request interrupted by user]` |
| At a tool's permission prompt | A `tool_result` with `is_error: true` ("The user doesn't want to proceed with this tool use…"; `toolUseResult` "User rejected tool use"), then a `user` entry `[Request interrupted by user for tool use]`. This tested a rejected tool call, not a tool interrupted while running |

- **The usage on an interrupted response is a snapshot taken when the stream started, not
  final.**
  - Input and cache figures are populated (cache read 64,434; 1h write 432).
  - `output_tokens` is 2, although 498 characters of text had already streamed.
  - The thinking block's text is empty in the log, so the size of the thinking is not
    recoverable either.
- Across the 30-day corpus, every assistant entry with `stop_reason: null` (9) has an empty
  `iterations[]`, and no entry with `iterations[]` present has a null stop reason.
  `stop_reason: null` therefore identifies an interrupted response. 4 further entries have
  empty `iterations[]` with `end_turn`.
- **Consequence for the parser:**
  - For an interrupted call, input and cache tokens can be priced from the snapshot.
  - Output can't. The "fall back to top-level usage" rule for empty `iterations[]` holds for
    input and cache but would record a placeholder for output.

**Injected context appears as `attachment` entries.**
- Types seen: `environment`, `skill_listing`, `deferred_tools_delta`, `session_context`,
  `model`, `date`, `auto_mode`.
- The probe directory had no memory or CLAUDE.md, so whether those appear is still open.

**Every project gets a `memory/` folder**, created even when empty.

**Retention.** Transcripts are deleted after 30 days by default (`cleanupPeriodDays`).

---

## What the documentation says

Checked 2026-12-25 against Anthropic's API and Claude Code docs. Not everything was found,
and a "not documented" below means not found in the sections read.

| Field or behaviour | Documented meaning | Source |
|---|---|---|
| Cache keying | Per organization (never shared across organizations), per workspace, per model, and separately per speed (fast vs standard) and, on most models, per effort level | API prompt-caching docs; Claude Code prompt-caching docs |
| TTL refresh | A cache hit refreshes the entry's lifetime at no cost; lifetime is measured from the start of the request | API prompt-caching docs |
| TTL choice in Claude Code | 1-hour writes for the main conversation only on a subscription within plan usage; subagents, compaction, and other helper requests get 5-minute writes; API-key use gets 5 minutes throughout. Adjustable with `promptCacheTtl` / `subagentPromptCacheTtl` and related environment variables | Claude Code prompt-caching docs |
| `usage.iterations[]` | Per-iteration usage. With the advisor tool, entries are `message` (the main model) or `advisor_message` (the advisor, billed at its own rates); top-level usage covers the main model only, and the docs direct cost calculations to `iterations[]` | Advisor tool docs |
| `advisorModel` | The configured advisor: a stronger model the main model can consult mid-task, server-side. Subagents inherit it. The advisor tool is deprecated | Claude Code advisor docs |
| `output_tokens_details.thinking_tokens` | The share of billed output tokens that were thinking; thinking is included in `output_tokens` | API changelog |
| `speed`, `inference_geo` | Fast mode and US-only inference are priced above standard; `global` is standard pricing | API pricing docs |
| `diagnostics.cache_miss_reason` | An API feature, returned when a request opts in. Types: `model_changed`, `system_changed`, `tools_changed`, `messages_changed`, `previous_message_not_found`, `unavailable`. Missed-token counts are estimates from byte lengths | API cache-diagnostics docs |
| `cache_control.scope` | Not documented. The docs describe `cache_control` with `type` and `ttl` only | — |
| `fallback_credit`, `promptCacheRequested`, `requestedModel`, `service_tier` pricing | Not documented | — |

**A measured contradiction:** the docs say the cache is per model and never shared across
organizations, yet the first call on a never-used model read ~16.9K cached tokens (see
*Other observations*). The only visible difference is the undocumented `scope: "global"` on
the first breakpoint. Recorded as observed; unexplained.

---

## Version dependence

The parser depends on a format Anthropic doesn't document and can change in any Claude Code
release. A change to entry types, field names, or file layout could silently break
AvIator's numbers rather than crash it.

- Every entry carries `version` (2.1.358 throughout the probe), so the version that wrote a
  session is known per session, and even per entry if a session spans an upgrade.
- The layout has changed before: unofficial reports say subagent transcripts moved from
  sidechain entries in the main file to separate files in a 2.1.3xx release. This isn't
  confirmed in the changelog.
- AvIator is therefore only known to work with the Claude Code versions it has been checked
  against. That range has to be stated wherever AvIator is published, and the handling of
  sessions written by other versions is a parser decision.

### Format by version

A structure-only survey of 39 local transcripts, written by 25 Claude Code versions
(2.1.222 to 2.1.358). "First seen" is the earliest version in this corpus that has the field,
not necessarily the release that introduced it; transcripts older than 30 days had already
been deleted.

| Field or entry | Present in | Notes |
|---|---|---|
| `requestId`, `usage.cache_creation` 5m/1h split, `usage.iterations`, `usage.speed`, `usage.inference_geo` | All 25 versions | The cost-critical fields are stable across the whole range |
| `apiBlockIndex` | 2.1.260 onward | Before it, a call's blocks can still be grouped by `requestId`, but their order isn't recorded |
| `advisorModel` | 2.1.275 onward | |
| `requestedModel` | 2.1.295 onward | Before it, the requested model isn't recorded on assistant entries |
| `api-request` entries, `requestRef` | 2.1.309 onward | **Before it there is no send timestamp, no `querySource`, and no request parameters** |
| `promptCacheRequested` | 2.1.318 onward | |
| `diagnostics.cache_miss_reason` | All versions, on a few percent of calls | Present only when a miss occurred |
| `model: "<synthetic>"` | 2.1.326, 2.1.330 (2 entries) | Assistant entries not produced by a model; not API calls |

- Every session with subagents in this corpus (7, from 2.1.329 to 2.1.358) uses separate
  files under `subagents/` with no sidechain entries in the main file. No older session with
  subagents survived, so the earlier sidechain layout can't be confirmed here.
- **Consequence for the parser:**
  - Several record fields depend on entries that older versions don't write. `sent_at`
    needs `api-request` (2.1.309+), and `requested_model` needs 2.1.295+.
  - Handling older sessions means either a documented fallback per field (e.g. block 0's
    timestamp for `sent_at`) or a minimum supported version.
  - `<synthetic>` entries must be excluded from call records.

---

## Ordering

The transcript has three orderings, and they disagree:

1. **File order:** when each line was written.
2. **`timestamp`:** when each record was created.
3. **The `uuid` → `parentUuid` chain:** conversation order.

The chain is the one to trust for order, with timestamps for gaps between calls. The probe
shows the chain is a **tree with restarts**, not a simple list:

- **Two roots:** the first user entry, and the `compact_boundary` entry. The boundary has
  `parentUuid: null` and a `logicalParentUuid` pointing at the last entry before compaction.
- **Blocks of one call are usually linked in sequence:** block *n*'s parent is block *n−1*.
- **Tool use creates forks.** In all five branch points, a `tool_use` block had two
  children: the next block of the same response and its `tool_result`. Once, the next block
  hung off the `tool_result` instead.
- **Entries off the chain:**
  - `api-request` entries have no `uuid` and attach through `requestRef`.
  - Session metadata entries have neither `uuid` nor `requestRef`.
- Every non-root `parentUuid` resolved to an entry in the same file (109 of 109).

---

## Draft per-call record

The parser emits **one record per API call**, keyed by `requestId`. A call's assistant
entries collapse into one record, with usage taken once. Iterations are nested inside the
record, not split into separate records, because advisor iterations are billed at a
different model's rates. Fields marked *(inferred)* were added during drafting and still
need a decision.

**Identity and position**

| Field | Source |
|---|---|
| `call_id` | `assistant.requestId`; compaction: `came.requestId` in `model-calls/` |
| `session_id` | `sessionId` |
| `kind` | `main` / `subagent` / `harness` (compaction, titles, other helper requests) |
| `query_source` | `api-request.querySource`, kept raw alongside `kind` |
| `uuid`, `parent_uuid` | First block's `uuid` and `parentUuid`; the parent is what triggered the call |
| `agent_id`, `spawned_by` *(inferred)* | `agentId`; `meta.json.toolUseId` joined to the spawning `tool_use.id` |
| `thread_type` *(inferred)* | `api-request.thread.type` (`create` / `continue`) |

**Time**

| Field | Source |
|---|---|
| `sent_at` (the call's time) | `api-request.timestamp`, joined through `requestRef`; compaction: the `sent` record's timestamp. The send time is used because block arrival times can be out of order, and the docs measure cache lifetime from the start of the request |
| `first_block_at` | Block 0's `timestamp`, kept for latency |
| `cc_version` *(inferred)* | `version` |

**Models and request settings**

| Field | Source |
|---|---|
| `answered_model` | `message.model` |
| `requested_model` | `requestedModel` (= `params.model`) |
| `advisor_model` | `advisorModel` |
| `effort`, `thinking` *(inferred)* | `params.output_config.effort`, `params.thinking.type`; effort level affects cache keying |
| `permission_mode` *(inferred)* | `permissionMode` on the triggering user entry (identifies plan mode) |

**Tokens and pricing inputs**

| Field | Source |
|---|---|
| `input_tokens`, `output_tokens`, `thinking_tokens` | `usage.input_tokens`, `usage.output_tokens`, `usage.output_tokens_details.thinking_tokens` |
| `cache_read_tokens` | `usage.cache_read_input_tokens` |
| `cache_write_5m`, `cache_write_1h` | `usage.cache_creation.ephemeral_5m_input_tokens`, `ephemeral_1h_input_tokens` |
| `iterations[]` | `usage.iterations[]`; the source for cost. Each iteration keeps `type` (`message` / `advisor_message`), `input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`, and the `cache_creation` 5m / 1h split, plus a derived `model` (`answered_model` for `message`, `advisor_model` for `advisor_message`; no `advisor_message` iteration has been observed yet). When `iterations[]` is empty (13 of 4,296 assistant entries seen), the record falls back to top-level usage as a single `message` iteration. For interrupted calls (`stop_reason: null`) that usage is a stream-start snapshot whose output count is a placeholder (see *Interrupted requests*). Thinking tokens are reported only at the top level |
| `speed`, `inference_geo`, `service_tier` | `usage.speed`, `usage.inference_geo`, `usage.service_tier` |
| `server_tool_use` *(inferred)* | `usage.server_tool_use` (web search and fetch counts) |

**Cache behaviour**

| Field | Source |
|---|---|
| `cache_ttl_requested` *(inferred)* | `promptCacheRequested`; `api-request.cacheControl[].value.ttl` |
| `cache_breakpoints` *(inferred)* | `api-request.cacheControl[]` (path, TTL, scope) |
| `cache_miss` *(inferred)* | `diagnostics.cache_miss_reason.type`, `.cache_missed_input_tokens` |

**Content**

| Field | Source |
|---|---|
| `block_count`, `block_types` *(inferred)* | Number of `apiBlockIndex` values; `content[].type` |
| `stop_reason` *(inferred)* | `message.stop_reason` |
| `tool_uses[]` | `tool_use` blocks: `id`, `name` |
| `tool_results[]` | `tool_result` entries added since the previous call: `tool_use_id`, and size in characters. Tokens are not in the logs; how they are estimated is a separate decision (the character count is a raw input to a calibrated estimate, checked against the next call's cache write) |
| `compaction` *(inferred)* | For a compaction call: `trigger`, `preTokens`, `postTokens`, `durationMs` from the matching `compact_boundary` |

**Interrupted calls** (`stop_reason: null`):
- Input and cache tokens come from the stream-start snapshot, as for any call.
- `output_tokens` is marked **unknown** rather than taken from the snapshot.
- An `output_estimate` is recorded instead, from the streamed text's characters, using the
  same token estimator as tool results. It is a lower bound: thinking isn't recoverable.

**Per session, alongside the call records:**
- `unanswered_requests`: the number of `api-request` entries no assistant entry references.
  These can't be priced, so the report can say how much of the session it couldn't account
  for.
- `interrupted_calls`: the number of calls with `stop_reason: null`, whose output is an
  estimate.

**Open:**
- How the tool-result token estimate works and is calibrated.
- How a record handles a session written by a Claude Code version outside the tested range
  (see *Version dependence*).
- Whether the *(inferred)* fields stay.
