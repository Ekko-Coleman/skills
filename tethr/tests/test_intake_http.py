"""Tests for tethr.intake_http: the iOS Shortcut intake HTTP listener."""

from __future__ import annotations

import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterator

import pytest

from tethr import intake_http, store


@pytest.fixture
def db_path(tmp_path: Path) -> str:
    return str(tmp_path / "tethr-test.db")


@pytest.fixture
def server(db_path: str) -> Iterator[tuple[str, int]]:
    """Spin up the intake listener on an ephemeral port in a background thread."""
    srv = intake_http.make_server(host="127.0.0.1", port=0, db_path=db_path)
    host, port = srv.server_address[:2]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield host, port
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def _post(
    host: str,
    port: int,
    body: bytes,
    content_type: str = "text/plain",
    omit_content_length: bool = False,
) -> tuple[int, bytes]:
    url = f"http://{host}:{port}/"
    req = urllib.request.Request(url, data=body, method="POST")
    if content_type is not None:
        req.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def test_happy_path_queues_item_and_returns_id(server, db_path):
    host, port = server
    status, body = _post(host, port, b"buy oat milk")

    assert status in (200, 201)
    assert b"item_id" in body

    items = store.get_pending_items(db_path=db_path)
    assert len(items) == 1
    assert items[0].payload == "buy oat milk"
    assert items[0].source == "shortcut"


def test_empty_body_rejected_and_not_queued(server, db_path):
    host, port = server
    status, _body = _post(host, port, b"")

    assert 400 <= status < 500
    assert store.get_pending_items(db_path=db_path) == []


def test_whitespace_only_body_rejected_and_not_queued(server, db_path):
    host, port = server
    status, _body = _post(host, port, b"   \n  ")

    assert 400 <= status < 500
    assert store.get_pending_items(db_path=db_path) == []


def test_oversized_body_rejected_and_not_queued(db_path):
    # Use a small max_body_bytes so we don't need to send a real 64KB+ payload.
    srv = intake_http.make_server(host="127.0.0.1", port=0, db_path=db_path, max_body_bytes=10)
    host, port = srv.server_address[:2]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        status, _body = _post(host, port, b"this body is definitely over ten bytes")
        assert status == 413
        assert store.get_pending_items(db_path=db_path) == []
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def test_wrong_content_type_rejected_and_not_queued(server, db_path):
    host, port = server
    status, _body = _post(host, port, b"some data", content_type="application/json")

    assert 400 <= status < 500
    assert store.get_pending_items(db_path=db_path) == []


def test_store_write_failure_returns_failure_response(server, db_path, monkeypatch):
    host, port = server

    def _boom(*args, **kwargs):
        raise store.StoreUnavailableError("simulated store failure")

    monkeypatch.setattr(store, "enqueue_item", _boom)

    status, _body = _post(host, port, b"this should not be falsely acked")

    assert status >= 500
    assert store.get_pending_items(db_path=db_path) == []
