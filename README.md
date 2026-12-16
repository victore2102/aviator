<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/aviator-dark.svg">
    <img src="assets/aviator-light.svg" alt="AvIator" width="620">
  </picture>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue.svg"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-blue.svg">
  <img alt="Status: pre-alpha" src="https://img.shields.io/badge/status-pre--alpha-orange.svg">
</p>

<p align="center">
  <b>A local flight recorder for Claude Code sessions:<br>
  what a session really cost, and where that cost came from.</b>
</p>

---

> **⚠️ Work in progress — not yet usable.**
>
> AvIator started as a model router for coding agents. Measuring real traffic showed that
> routing could raise costs instead of cutting them, so the router was retired and AvIator
> is being rebuilt around the session logs Claude Code already writes on your machine.
> [ADR-06](docs/decisions/adr-06.md) explains the change. The router code is archived under
> the `iteration-1` tag. There is no release on PyPI.

---

## Direction

AvIator reads Claude Code's local session logs and nothing else. It observes only: no proxy,
no network calls, and no changes to your requests. The reasoning, and the two changes of
direction that led here, are in [ADR-06](docs/decisions/adr-06.md).

## What measurement changed

Before building the proxy, the wire traffic was instrumented — a pair of
throwaway diagnostics that record every request and response passing between the
harness and the provider, then substitute models to see what actually happens.
Findings are recorded in
[`docs/learnings/observation_testing.md`](docs/learnings/observation_testing.md).

Several overturned decisions that had already been made on reasoning alone:

- **A cheaper model can cost more.** Agentic harnesses depend on prompt caching,
  and switching models discards the entire cached prefix. Measured on a real
  session: a 54K-token conversation reads ~98% of its input from cache. Routing
  a simple question to a cheaper model can cost *more* than leaving it alone.
- **A fresh session is not a cold cache.** Every session shares an identical
  ~37K-token system-and-tools prefix, so sessions warm each other's caches.
  "Route at session start, it's free" was assumed, and is false.
- **Substitution is viable — with limits.** Model substitution works through a
  live harness under subscription OAuth. But the cheapest tier rejects the
  request shape the harness produces, so the usable tier ladder is narrower than
  the design assumed.
- **Capabilities must be declared, not discovered.** The provider's models
  endpoint reports support at the *value* level. Discovering the same facts by
  trial and error costs a round trip per parameter and can never prove the set
  is complete.

These findings ended the router. The routing heuristic was ordinary; refusing to
build on unverified assumptions is what kept the design honest.

## Design decisions

Every significant decision is written down before it is built: the context, the
options considered, and the trade-offs accepted. Records are never deleted; when a
decision changes, the old record points to the one that replaced it. The index is in
[`docs/decisions/`](docs/decisions/README.md).

## License

MIT — see [LICENSE](LICENSE).
