#!/usr/bin/env python3
"""
AvIator — traffic observation script (diagnostic, not shipped code).

Sits between a CLI harness and its provider, records everything passing in
both directions, and changes nothing. It exists to turn the assumptions in
ADR-04 and ADR-05 into measurements before `proxy.py` is designed around them.

    ANTHROPIC_BASE_URL=http://127.0.0.1:8080 claude

Run it, work normally in that session, then read `captures/`.

WHAT IT IS NOT
--------------
Not a prototype of the proxy. No routing, no scoring, no adapters, no config.
It is deliberately written against the standard library so that choosing this
phase's server framework stays an open decision made on evidence — writing
this in FastAPI would quietly settle a question ADR-04 leaves open.

THE ONE DELIBERATE MODIFICATION
-------------------------------
`Accept-Encoding` is stripped from the forwarded request. urllib does not
transparently decompress, so leaving it in would write compressed bytes into
the capture and make the artefact unreadable. Everything else is verbatim.

SECURITY
--------
Loopback only. Credentials are redacted at write time, never at read time —
by the time you are reading a file it is too late for the token that was
already on disk. Captures contain real prompts, source, and file contents;
`captures/` and `*.capture.*` are gitignored, and must stay that way.
"""

import json
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# ── The four constants ─────────────────────────────────────────────────────
# These are the whole provider-specific surface of this script, and they map
# onto three of the four questions ADR-04 says an adapter must answer: which
# paths are mine, where do I forward to, and how is the harness redirected.
# Repointing at Codex or Gemini is an edit to this block.

BASE_URL_ENV = "ANTHROPIC_BASE_URL"      # what the harness reads
UPSTREAM = "https://api.anthropic.com"   # where requests really go
LISTEN_HOST = "127.0.0.1"                # loopback, always — never 0.0.0.0
LISTEN_PORT = 8080

# One subdirectory per run. The sequence counter resets when the process does,
# so a flat directory interleaves runs under any sort order and the numbering
# stops meaning anything. Grouping by run keeps `001` unambiguous.
CAPTURE_ROOT = Path(__file__).resolve().parent.parent / "captures"
CAPTURE_DIR = CAPTURE_ROOT / f"run-{time.strftime('%Y%m%d-%H%M%S')}"

# Substring match rather than an exact allow-list: over-redacting a boring
# header costs nothing, under-redacting a credential writes it to disk.
REDACT_MARKERS = ("auth", "key", "token", "cookie", "secret")

# Hop-by-hop headers are properties of one connection and must not be relayed.
HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade",
}

_seq_lock = threading.Lock()
_seq = 0

# ── Startup capability lookup ──────────────────────────────────────────────
# ADR-04 plans one call at startup to build the model resolver table — ids,
# context windows, and capability sets. It also flags what that call is:
#
#   "the one place AvIator would use that credential for a call the user did
#    not initiate."
#
# This prototypes exactly that, using the credential from the first request
# that passes through. It fires once per run, off the request path in its own
# thread so it cannot add latency, and the auth header is never written to
# disk — only the response body.
LOOKUP_MODELS = True
MODEL_DETAIL_TARGETS = ["claude-opus-5", "claude-sonnet-5", "claude-haiku-4-5"]

_models_lock = threading.Lock()
_models_done = False


def _fetch_models(auth_headers: dict):
    """Fetch the models list plus per-model detail, and dump both."""
    out = {}
    context = ssl.create_default_context()

    def get(path):
        req = urllib.request.Request(UPSTREAM + path, headers=auth_headers, method="GET")
        with urllib.request.urlopen(req, timeout=30, context=context) as r:
            return json.loads(r.read())

    try:
        out["list"] = get("/v1/models?limit=100")
    except Exception as e:
        out["list"] = {"error": repr(e)}

    out["detail"] = {}
    for model_id in MODEL_DETAIL_TARGETS:
        try:
            out["detail"][model_id] = get(f"/v1/models/{model_id}")
        except Exception as e:
            out["detail"][model_id] = {"error": repr(e)}

    (CAPTURE_DIR / "models.capture.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False)
    )

    # Console summary — the whole point is whether capability detail is there.
    listing = out.get("list") or {}
    if isinstance(listing, dict) and isinstance(listing.get("data"), list):
        entries = listing["data"]
        print(f"\n── /v1/models → {len(entries)} models", flush=True)
        if entries:
            print(f"   list entry fields: {sorted(entries[0].keys())}", flush=True)
    else:
        print(f"\n── /v1/models FAILED: {str(listing)[:200]}", flush=True)

    for model_id, detail in out["detail"].items():
        if isinstance(detail, dict) and "error" not in detail:
            print(f"   {model_id}: {sorted(detail.keys())}", flush=True)
        else:
            print(f"   {model_id}: {str(detail)[:160]}", flush=True)
    print("   full response → models.capture.json\n", flush=True)


def _maybe_fetch_models(headers):
    """Fire the lookup once per run, off the request path."""
    global _models_done
    if not LOOKUP_MODELS:
        return
    with _models_lock:
        if _models_done:
            return
        _models_done = True

    auth = {
        k: v
        for k, v in headers.items()
        if k.lower() in ("authorization", "x-api-key", "anthropic-version", "anthropic-beta")
    }
    if not any(k.lower() in ("authorization", "x-api-key") for k in auth):
        return
    threading.Thread(target=_fetch_models, args=(auth,), daemon=True).start()


def _next_seq() -> int:
    global _seq
    with _seq_lock:
        _seq += 1
        return _seq


def _redact(name: str, value: str) -> str:
    """
    Replace a credential with its shape.

    The scheme and length are kept deliberately: they answer whether the
    harness authenticated with a subscription OAuth token or an API key,
    which is an open question, without writing the secret anywhere.
    """
    if not any(m in name.lower() for m in REDACT_MARKERS):
        return value
    scheme = value.split(" ", 1)[0] if " " in value else "raw"
    return f"<redacted {scheme} len={len(value)}>"


def _summarise_request(body: dict) -> str:
    """One line of the numbers ADR-05's economics depend on."""
    msgs = body.get("messages") or []
    tools = body.get("tools") or []
    system = body.get("system")
    sys_len = len(json.dumps(system)) if system else 0
    return (
        f"model={body.get('model')} stream={body.get('stream')} "
        f"messages={len(msgs)} tools={len(tools)} "
        f"system_chars={sys_len} body_chars={len(json.dumps(body))}"
    )


def _summarise_usage(sse_path: Path) -> str:
    """
    Read token counts back off the captured stream.

    This is a tee in the ADR-04 sense and is kept honest by construction: it
    runs after the response has already been relayed and reads the file from
    disk, so it cannot delay, buffer, or corrupt anything on the wire.
    """
    fields = {}
    try:
        for line in sse_path.read_text(errors="replace").splitlines():
            if not line.startswith("data: "):
                continue
            try:
                event = json.loads(line[6:])
            except json.JSONDecodeError:
                continue
            usage = event.get("usage") or (event.get("message") or {}).get("usage")
            if isinstance(usage, dict):
                fields.update({k: v for k, v in usage.items() if v is not None})
    except OSError:
        return "usage=<unreadable>"

    if not fields:
        return "usage=<none found>"
    return " ".join(f"{k}={v}" for k, v in sorted(fields.items()))


class ObservingHandler(BaseHTTPRequestHandler):
    # HTTP/1.1 so the response can be relayed chunked. Without this the server
    # would need a Content-Length up front, which for a stream means buffering
    # the whole response — the exact failure ADR-04 warns about.
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass  # the capture is the log; the default one just adds noise

    def do_POST(self):
        self._relay()

    def do_GET(self):
        self._relay()

    # ── The one extension point ──────────────────────────────────────────
    def transform(self, path: str, body):
        """
        Return (body_to_forward, note).

        Identity here — `observe.py` forwards verbatim and its docstring is a
        promise. `scripts/substitute.py` subclasses this handler and overrides
        this method; that script is where modification lives, so that the
        observer stays an instrument you can trust without reading it again.
        """
        return body, None

    def _safe_transform(self, path, body):
        """
        Fail open, exactly as ADR-04 requires of the real proxy.

        A bug in a substitution rule must forward the original request rather
        than break the session. Practising the policy here is cheap; retrofitting
        it into `proxy.py` after a bad run is not.
        """
        try:
            new_body, note = self.transform(path, body)
            return new_body, note
        except Exception as e:
            return body, f"transform failed, forwarded unmodified: {e!r}"

    def _relay(self):
        seq = _next_seq()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        prefix = CAPTURE_DIR / f"{seq:03d}-{stamp}"

        length = int(self.headers.get("Content-Length") or 0)
        raw_body = self.rfile.read(length) if length else b""

        # ── Record the request ──
        try:
            parsed_body = json.loads(raw_body) if raw_body else None
        except json.JSONDecodeError:
            parsed_body = None

        # The capture always records what the HARNESS sent, never what was
        # forwarded — otherwise a substitution run produces captures that
        # disagree with every other run and cannot be compared.
        send_body, note = self._safe_transform(self.path, parsed_body)
        send_bytes = (
            json.dumps(send_body).encode() if note and send_body is not None
            else raw_body
        )

        record = {
            "seq": seq,
            "received_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "method": self.command,
            "path": self.path,
            "transform": note,
            "headers": {k: _redact(k, v) for k, v in self.headers.items()},
            "body": parsed_body if parsed_body is not None else raw_body.decode(
                "utf-8", errors="replace"
            ),
        }
        (prefix.with_suffix(".request.capture.json")).write_text(
            json.dumps(record, indent=2, ensure_ascii=False)
        )

        summary = (
            _summarise_request(parsed_body)
            if isinstance(parsed_body, dict)
            else f"non-json body ({len(raw_body)} bytes)"
        )
        print(f"[{seq:03d}] → {self.command} {self.path}  {summary}", flush=True)
        if note:
            print(f"[{seq:03d}]   ⇒ {note}", flush=True)

        # ── Forward upstream, verbatim apart from the documented exception ──
        fwd_headers = {
            k: v
            for k, v in self.headers.items()
            if k.lower() not in HOP_BY_HOP
            and k.lower() not in ("host", "content-length", "accept-encoding")
        }
        req = urllib.request.Request(
            UPSTREAM + self.path,
            data=send_bytes or None,
            headers=fwd_headers,
            method=self.command,
        )

        sse_path = prefix.with_suffix(".response.capture.sse")
        # Verification stays on. Turning it off to get past a certificate
        # problem is the shortcut that survives into a commit.
        context = ssl.create_default_context()

        try:
            upstream = urllib.request.urlopen(req, timeout=600, context=context)
        except urllib.error.HTTPError as e:
            # Relay the error faithfully rather than reinterpreting it.
            upstream = e
        except Exception as e:
            print(f"[{seq:03d}] ✗ upstream failed: {e}", flush=True)
            self.send_error(502, "upstream unreachable")
            return

        # send_response_only, NOT send_response: the latter injects its own
        # Date and Server headers, which then appear twice once upstream's are
        # copied. A duplicate Date is malformed, and the point here is fidelity
        # — the harness should see the provider's headers, not this script's.
        self.send_response_only(upstream.status)
        for k, v in upstream.headers.items():
            if k.lower() in HOP_BY_HOP or k.lower() == "content-length":
                continue
            self.send_header(k, v)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        # ── Stream back, teeing to disk ──
        total = 0
        disconnected = False
        with open(sse_path, "wb") as tee:
            while True:
                # read1, NOT read. `read(n)` on a chunked response blocks until
                # it has n bytes, which turns a live stream into a stalled one
                # that arrives all at once. read1 returns whatever has landed.
                chunk = upstream.read1(65536)
                if not chunk:
                    break
                total += len(chunk)
                tee.write(chunk)
                tee.flush()
                try:
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    # Client hung up (Ctrl-C). Close upstream rather than
                    # leaking the socket and paying for tokens nobody reads.
                    disconnected = True
                    break

        upstream.close()
        if not disconnected:
            try:
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                disconnected = True

        note = " (client disconnected)" if disconnected else ""
        print(
            f"[{seq:03d}] ← {upstream.status} {total}B  "
            f"{_summarise_usage(sse_path)}{note}",
            flush=True,
        )

        # After the relay, never before — the user's request is never delayed
        # by a call they did not make.
        _maybe_fetch_models(self.headers)


def main():
    CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), ObservingHandler)
    base = f"http://{LISTEN_HOST}:{LISTEN_PORT}"

    print(f"observing → {UPSTREAM}")
    print(f"captures  → {CAPTURE_DIR}")
    print(f"\nIn ANOTHER terminal:\n\n    {BASE_URL_ENV}={base} claude\n")
    print("Ctrl-C to stop.\n")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")
        server.server_close()


if __name__ == "__main__":
    sys.exit(main())
