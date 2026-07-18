"""iOS Shortcut intake HTTP listener.

A small, stdlib-only HTTP listener bound to localhost that accepts raw-text
POST bodies (as sent by an iOS Shortcut with no required JSON structure, per
R3) and synchronously writes them into the shared queue store *before*
acknowledging the request. This is the durability-critical path described in
the plan's Key Technical Decisions: nothing gets lost, even if the
companion/orchestrator session isn't currently looking at the queue.

Deliberately not built on Claude Code's Channels feature (no delivery
guarantee) -- this listener owns its own synchronous, ack-after-write
contract instead.
"""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from tethr import store

# Default port for the intake listener; overridable via TETHR_INTAKE_PORT.
DEFAULT_PORT = 8765

# Default maximum request body size (bytes). Chosen to comfortably fit a
# Shortcut-sized text capture while bounding memory/queue growth from a
# misbehaving retry loop or unexpected traffic on the local port.
DEFAULT_MAX_BODY_BYTES = 64 * 1024

# Source tag recorded on every item queued through this listener.
SOURCE = "shortcut"


def get_intake_port() -> int:
    """Return the configured intake port.

    Reads TETHR_INTAKE_PORT if set (and a valid integer), otherwise
    DEFAULT_PORT.
    """
    env_port = os.getenv("TETHR_INTAKE_PORT")
    if env_port:
        try:
            return int(env_port)
        except ValueError:
            pass
    return DEFAULT_PORT


def make_handler(
    db_path: Optional[str] = None,
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
) -> type[BaseHTTPRequestHandler]:
    """Build a BaseHTTPRequestHandler subclass bound to the given config.

    Returning a freshly-built class (rather than a module-level one) is what
    lets tests parameterize db_path/max_body_bytes per server instance
    without global state, while still handing http.server a plain class.
    """

    class IntakeHandler(BaseHTTPRequestHandler):
        # Quiet down default stderr request logging during tests/normal use.
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

        def _send_json(self, status_code: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802 (stdlib-mandated name)
            # Any early-rejection path below returns without having read
            # (or fully read) the client's declared request body off the
            # socket. BaseHTTPRequestHandler defaults to HTTP/1.1 keep-alive,
            # and leftover unread body bytes on a reused connection would
            # desync the *next* request parsed on that same socket. Force
            # the connection closed whenever we bail out early so a
            # misbehaving or retrying client (e.g. a R16 external system)
            # can't corrupt a kept-alive connection.
            self.close_connection = True

            content_type = self.headers.get("Content-Type", "")
            if not content_type.startswith("text/plain"):
                self._send_json(
                    400,
                    {
                        "error": "unsupported_content_type",
                        "detail": "Content-Type must be text/plain",
                    },
                )
                return

            content_length_header = self.headers.get("Content-Length")
            try:
                content_length = int(content_length_header)
            except (TypeError, ValueError):
                self._send_json(
                    400,
                    {"error": "missing_content_length", "detail": "Content-Length header required"},
                )
                return

            if content_length < 0:
                self._send_json(
                    400,
                    {"error": "invalid_content_length", "detail": "Content-Length must be non-negative"},
                )
                return

            # Reject BEFORE reading/buffering more than max_body_bytes so an
            # oversized POST can't be used to exhaust memory or grow the
            # queue unbounded before triage ever runs. The connection is
            # closed (above) rather than partially drained, since the
            # client's declared content_length may exceed what we're
            # willing to buffer at all.
            if content_length > max_body_bytes:
                self._send_json(
                    413,
                    {
                        "error": "payload_too_large",
                        "detail": f"body exceeds maximum of {max_body_bytes} bytes",
                    },
                )
                return

            raw_body = self.rfile.read(content_length) if content_length > 0 else b""
            # From here on the full declared body has been consumed, so it's
            # safe to allow the connection to stay alive for reuse again.
            self.close_connection = False

            try:
                text = raw_body.decode("utf-8")
            except UnicodeDecodeError:
                self._send_json(
                    400,
                    {"error": "invalid_encoding", "detail": "body must be valid UTF-8 text"},
                )
                return

            if not text.strip():
                self._send_json(
                    400,
                    {"error": "empty_body", "detail": "POST body must not be empty"},
                )
                return

            try:
                item_id = store.enqueue_item(payload=text, source=SOURCE, db_path=db_path)
            except Exception as exc:
                self._send_json(
                    500,
                    {"error": "store_write_failed", "detail": str(exc)},
                )
                return

            self._send_json(201, {"status": "queued", "item_id": item_id})

        def do_GET(self) -> None:  # noqa: N802
            # Not part of the contract; kept minimal for basic reachability
            # checks without exposing anything sensitive.
            self._send_json(404, {"error": "not_found"})

    return IntakeHandler


def run_server(
    host: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    db_path: Optional[str] = None,
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
) -> None:
    """Start the intake listener and block serving requests forever.

    Binds to localhost only (per R14/R16: no auth beyond network
    reachability, so it must not be exposed beyond the trusted local
    network).
    """
    handler_cls = make_handler(db_path=db_path, max_body_bytes=max_body_bytes)
    server = ThreadingHTTPServer((host, port), handler_cls)
    try:
        server.serve_forever()
    finally:
        server.server_close()


def make_server(
    host: str = "127.0.0.1",
    port: int = 0,
    db_path: Optional[str] = None,
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
) -> ThreadingHTTPServer:
    """Build (but do not start) a ThreadingHTTPServer for the intake listener.

    Exposed separately from run_server so tests can bind an ephemeral port
    (port=0), start serve_forever() in a background thread, make real HTTP
    requests against it, and then shut it down cleanly -- without needing to
    block forever in the test process itself.
    """
    handler_cls = make_handler(db_path=db_path, max_body_bytes=max_body_bytes)
    return ThreadingHTTPServer((host, port), handler_cls)


if __name__ == "__main__":
    run_server(port=get_intake_port())
