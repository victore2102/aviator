# ADR-06: From Model Router to Session Flight Recorder

**Date:** 2026-12-15
**Status:** Complete

**Supersedes:** ADR-02, and the routing decisions in ADR-03 and ADR-05.
**Defers:** ADR-04.

> **Corrected by ADR-07.** The measurements stand. The claim that a model switch throws away
> the whole cached prefix does not hold exactly: part of the prompt survives. See
> *Correction to ADR-06* in ADR-07.

---

## Context

AvIator began as a cost-saving model router for agentic coding harnesses. The goal was to
automatically re-route each request to a cheaper or more capable model based on the query
and the conversation history. Rather than using another LLM to make that judgment, a
rule-based heuristic scored each query and mapped the score to a model tier (ADR-02,
ADR-03). ADR-04 designed the interception layer that would make the substitution happen.

Before that layer was built, the traffic between Claude Code and the API was instrumented
and recorded in [`docs/learnings/observation_testing.md`](../learnings/observation_testing.md).
The measurements undercut the premise of the project.

---

## What measurement showed

**Switching models can cost more, even when the new model is cheaper.** Prompt caches are
keyed to the exact model. An agentic session reads almost all of its input from cache, so a
switch discards the cached prefix and pays to write it again at the new model's rate.

- After the first substantive request, later requests read 98.0% to 98.5% of their input
  from cache (Run 1).
- The fixed tools-and-system prefix alone was 41,825 tokens, roughly three times ADR-05's
  estimate. At that size, a mid-session switch only breaks even if the answer runs past
  about 3,000 output tokens.
- A new session is not a cold cache. Its first substantive request read 37,489 cached
  tokens, the same figure across four separate conversations, because every Claude Code
  session shares that prefix. Switching at session start, the case ADR-05 treated as free,
  throws it away (Run 3).

**The usable model range was narrower than designed.** Substituting the model on a trivial
request worked. Substituting it on a real request, as Claude Code builds it, failed on Haiku
three times on three different parameters: `effort`, adaptive thinking, and the `system`
role (Run 3).

**A static heuristic was the wrong tool for the judgment.** LLM reasoning in other tools
will beat a fixed heuristic at choosing a model, and that gap widens with every model
release.

Per-query routing depended on switching models often, and switching was the expensive part.

---

## First change of direction: observability through a proxy

The cache finding came from seeing what a session actually cost, which the user normally
can't see. That visibility became the new goal. The interception idea stayed and its purpose
changed: a self-hosted proxy, launched in a separate terminal, that every request passes
through. It would measure token usage, cost, tool calls, context window growth and cache
usage, and generate a report when a session ends or times out. Routing was dropped, and
scope narrowed to Claude Code.

This direction was designed but not built.

---

## Second change of direction: read the session logs

Claude Code already writes each session to local JSONL logs, with usage data for every API
call. Most of what the proxy would have measured can be read from those logs instead, and
reading logs has properties a proxy can't match:

- **It cannot break a session.** A proxy sits in the request path, so a proxy crash takes the
  session down with it. A log reader only reads files.
- **No setup.** Nothing to route traffic through, no base-URL redirection.
- **It works retroactively**, on finished sessions and on sessions still running.

The proxy earns its place only for data the logs don't contain, chiefly the response headers
that carry usage-limit status. Those features are deferred, not rejected.

---

## Decision

AvIator v1 is a flight recorder for Claude Code. It reads Claude Code's local session logs
and reports what a session cost, where that cost came from, which model answered each call,
and what a different routing policy would have cost. It only observes: no proxy, no network
calls, no request modification.

A single incremental log parser produces one record per API call, and every feature reads
from those records. With them, AvIator can:

- Report a session's cost, cache behaviour, context growth, and the cost attributable to
  tool use.
- Follow a live session as its log grows, and write the report when the session ends.
- Compare the model that answered each call with the model that was configured.
- Replay a recorded session under a different routing policy and estimate what it would
  have cost.

The routing work carries forward. ADR-05's cache economics are what keep the replay honest:
a replay that re-prices tokens without modelling cache loss would repeat the exact mistake
the measurements exposed.

---

## Consequences

- The scorer, selector and harness detection are retired. The code is preserved under the
  `iteration-1` git tag.
- ADR-02 is superseded. ADR-03 is partly superseded; its configuration principles (defaults
  are code, config is data; invalid configuration is reported, not absorbed) still apply.
  ADR-04 is deferred. ADR-05's routing decisions are superseded and its cache economics
  remain valid.
- AvIator supports Claude Code only. Model routing and request modification are out of
  scope.
- Replay results are a ceiling on savings, not a prediction. They assume another model
  would have taken the same steps and done the job equally well.

---

## Deliberately deferred

- **A proxy**, and the features that need one: usage-limit status and live alerts. Both
  depend on response headers that are not in the logs.
- **Harnesses other than Claude Code.**
