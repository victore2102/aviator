#!/usr/bin/env python3
"""
AvIator — model substitution probe (diagnostic, not shipped code).

`observe.py` answers "what does the traffic look like". This answers the
question underneath the whole project: **can AvIator change the model at all,
through this harness, with this credential?**

    ANTHROPIC_BASE_URL=http://127.0.0.1:8080 claude

Three things could make the answer no, and none of them are visible without
trying it:

  1. The credential is a subscription OAuth token, not an API key. Whether it
     permits selecting an arbitrary model on /v1/messages is unknown.
  2. The harness may validate the `model` field on the response against what
     it asked for.
  3. Every request carries `thinking` and `output_config.effort`. A target
     model that rejects either returns 400 — the failure ADR-04's capability
     gate exists to prevent, never yet observed.

It also measures something ADR-05 currently takes from documentation rather
than evidence: that a model switch invalidates the cache. Substitute
mid-session and read `cache_read_input_tokens` on the following request. Zero
confirms it.

WHAT THIS IS NOT
----------------
Not routing. There is no scorer, no selector, no tier logic — deliberately, so
that a run measures the *mechanism* and not a policy that is still being
designed. The rule below is a hardcoded string swap.

Captures land in `captures/run-TIMESTAMP/` exactly as with the observer, and
record what the harness sent plus a `transform` note describing what was
forwarded instead.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import observe  # noqa: E402  — same directory, deliberately not a package


# ── Substitution rule ──────────────────────────────────────────────────────

SUBSTITUTE = {
    "claude-opus-5": "claude-haiku-4-5",
}

# Run these in order. Each stage risks more than the last, and a failure at
# one stage makes the next uninformative.
#
#   "noop"  rewrite a model to itself. Proves the rewrite path works end to
#           end while changing nothing observable. If this breaks, the problem
#           is the plumbing, not the substitution.
#   "aux"   auxiliary calls only — no tools, no cached prefix, nothing at
#           stake. The safest real substitution available, and the category
#           Run 1 identified as free money.
#   "first" the first substantive request only. A session-start checkpoint:
#           cold cache, so no switch cost, and the case ADR-05 says ships first.
#   "all"   every substantive request. Measures the switch cost directly and
#           stresses the parameter combinations hardest.
MODE = "first"

# Remove parameters the target model cannot accept, instead of forwarding a
# request that will 400.
#
# This is a prototype of the rule that has to replace ADR-04's "an explicit
# setting wins". That rule was written for a user's deliberate choice, but the
# settings on the wire are harness defaults the user never saw and cannot
# distinguish. The proposed replacement drops provenance and rules on
# compatibility instead:
#
#     AvIator may REMOVE a parameter the target model cannot accept.
#     It may not CHANGE a parameter to a different value the model would accept.
#
# Set False first to confirm the failure, then True to see whether substitution
# succeeds once the request is repaired.
STRIP_UNSUPPORTED = True

# What each target cannot accept, as dotted paths.
#
# Built by trial and error, one 400 at a time — which is itself the finding.
# The API reports the FIRST incompatibility it hits and stops, so a request
# that fails on `thinking` never tells you it would also have failed on
# `effort`. Stage 2 only surfaced the effort error because the title
# generation happened to send `thinking: disabled`, which Haiku accepts.
#
# This is exactly why ADR-04 wants the gate driven by a declared capability
# table rather than learned from errors: discovery by failure costs a round
# trip per parameter and can never prove you have found them all.
UNSUPPORTED_PARAMS = {
    "claude-haiku-4-5": [
        "output_config.effort",   # Stage 2: "does not support the effort parameter"
        "thinking",               # Stage 3: "adaptive thinking is not supported"
    ],
}

# ── Rules that skip substitution regardless of MODE ────────────────────────

# Only the messages endpoint is ever owned. count_tokens carries a `model`
# field and looks substitutable, but the harness uses the returned count to
# make its own context-management decisions — rewriting the model there hands
# it a count for a model it is not using, and the damage happens entirely
# outside AvIator's view. Recognising a path is not the same as owning it.
OWNED_PATH = "/v1/messages"

_substituted_count = 0


def _is_compaction(body: dict) -> bool:
    """
    A summarisation request, identified the way Run 2 found it: cache
    breakpoints written WITHOUT a ttl, defaulting to five minutes, where
    ordinary conversational requests pin 1h.

    This is an inference about intent rather than a declared field, so it is
    used only as a reason to leave a request alone. A false positive costs one
    missed substitution; a false negative would route a compaction.
    """
    marked = []
    for block in body.get("system") or []:
        if isinstance(block, dict) and block.get("cache_control"):
            marked.append(block["cache_control"])
    for msg in body.get("messages") or []:
        content = msg.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("cache_control"):
                    marked.append(block["cache_control"])
    return bool(marked) and all("ttl" not in cc for cc in marked)


def _is_auxiliary(body: dict) -> bool:
    """
    A call outside the conversation: probes and title generation. No tools
    means no agentic prefix, which in both observed runs meant no cache read
    and no cache write — nothing to lose by substituting.
    """
    return not body.get("tools")


def _strip_unsupported(body: dict, target: str):
    """
    Return (repaired_body, [removed]) for parameters `target` cannot accept.

    Copies every container it touches rather than mutating in place. The
    capture record is written from the body the harness sent, so mutating a
    nested dict here would silently corrupt the evidence — and a diagnostic
    that alters its own measurements is worse than none.
    """
    removed = []
    rules = UNSUPPORTED_PARAMS.get(target, [])
    if not rules:
        return body, removed

    body = dict(body)
    for path in rules:
        parts = path.split(".")
        if len(parts) == 1:
            if parts[0] in body:
                body.pop(parts[0])
                removed.append(path)
            continue

        parent, key = parts
        container = body.get(parent)
        if isinstance(container, dict) and key in container:
            container = dict(container)
            container.pop(key)
            removed.append(path)
            # An emptied container is dropped rather than sent as {} — the
            # harness's own retry did the same, and an empty object is one
            # more thing the target could reject.
            if container:
                body[parent] = container
            else:
                body.pop(parent)
    return body, removed


class SubstitutingHandler(observe.ObservingHandler):
    def transform(self, path, body):
        global _substituted_count

        if not isinstance(body, dict):
            return body, None

        current = body.get("model")

        # Order matters: report the most specific reason for skipping, so the
        # console says which rule fired rather than just "unchanged".
        if not path.split("?")[0].endswith(OWNED_PATH):
            return body, f"passed through — not an owned path ({path.split('?')[0]})"

        if _is_compaction(body):
            return body, "passed through — looks like compaction (cache_control has no ttl)"

        if current not in SUBSTITUTE:
            return body, None  # nothing to say about a model we do not rewrite

        aux = _is_auxiliary(body)
        if MODE == "aux" and not aux:
            return body, "passed through — MODE=aux, request has tools"
        if MODE in ("first", "all") and aux:
            return body, f"passed through — MODE={MODE}, auxiliary call"
        if MODE == "first" and _substituted_count >= 1:
            return body, "passed through — MODE=first, already substituted once"

        target = current if MODE == "noop" else SUBSTITUTE[current]
        new_body = dict(body)
        new_body["model"] = target

        removed = []
        if STRIP_UNSUPPORTED:
            new_body, removed = _strip_unsupported(new_body, target)

        _substituted_count += 1

        kind = "auxiliary" if aux else "substantive"
        repair = f"  (stripped {', '.join(removed)})" if removed else ""
        if MODE == "noop":
            return new_body, f"REWROTE (no-op) {current} → {target}  [{kind}]{repair}"
        return new_body, f"SUBSTITUTED {current} → {target}  [{kind}]{repair}"


def main():
    observe.CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    server = observe.ThreadingHTTPServer(
        (observe.LISTEN_HOST, observe.LISTEN_PORT), SubstitutingHandler
    )
    base = f"http://{observe.LISTEN_HOST}:{observe.LISTEN_PORT}"

    print(f"SUBSTITUTING  mode={MODE}  strip_unsupported={STRIP_UNSUPPORTED}")
    print(f"rule      → {SUBSTITUTE}")
    print(f"upstream  → {observe.UPSTREAM}")
    print(f"captures  → {observe.CAPTURE_DIR}")
    print(f"\nIn ANOTHER terminal:\n\n    {observe.BASE_URL_ENV}={base} claude\n")
    print("Watch for: '⇒ SUBSTITUTED', then cache_read on the NEXT request.")
    print("Ctrl-C to stop.\n")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print(f"\nstopped. substitutions made: {_substituted_count}")
        server.server_close()


if __name__ == "__main__":
    sys.exit(main())
