"""A non-ASCII ``X-RFAI-Actor-ID`` is recorded as sent, not as mojibake (#346).

The senders put UTF-8 bytes on the wire; Starlette decodes every header as
Latin-1. Read straight, ``human:张三`` became ``human:å¼\\xa0ä¸\\x89``; forwarded
by the MCP server, httpx refused the value and the tool call failed.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from types import SimpleNamespace

from starlette.datastructures import Headers

from mantisfetch_common.actor import ACTOR_HEADER, actor_from_headers

WHO = "human:张三"
WIRE = {ACTOR_HEADER: WHO.encode("utf-8")}
HTML = b"<h1>T</h1><p>Body worth keeping around for a test.</p>"


def _asgi_headers(value: bytes) -> Headers:
    """Headers exactly as an ASGI server hands them to the app."""
    return Headers(raw=[(ACTOR_HEADER.lower().encode(), value)])


def _created_by(doc_id: str) -> str | None:
    import mantisfetch_docreader as d

    from mantisfetch_common.storage import _get_docs_dir

    doc_dir = d._resolve_doc_dir(_get_docs_dir(), doc_id)
    manifest = json.loads((doc_dir / "manifest.json").read_text(encoding="utf-8"))
    return manifest["provenance"]["created_by"]


def test_utf8_bytes_on_the_wire_read_back_as_text() -> None:
    assert actor_from_headers(_asgi_headers(WHO.encode("utf-8"))) == (WHO, None)


def test_bytes_that_are_not_utf8_are_dropped_and_said_so(caplog) -> None:
    with caplog.at_level(logging.WARNING, logger="mantisfetch_common.actor"):
        assert actor_from_headers(_asgi_headers(b"human:\xff\xfe")) == (None, None)
    assert "not UTF-8" in caplog.text


def test_utf8_inside_the_latin1_range_reads_back_too() -> None:
    assert actor_from_headers(_asgi_headers("human:José".encode())) == ("human:José", None)


def test_a_plain_mapping_that_already_holds_text_is_used_as_is() -> None:
    """``José`` fits in Latin-1, so guessing the source from the value would
    read it as broken wire bytes and drop it (Grok, PR #347)."""
    assert actor_from_headers({ACTOR_HEADER: WHO}) == (WHO, None)
    assert actor_from_headers({ACTOR_HEADER: "human:José"}) == ("human:José", None)


def test_rest_parse_records_the_identity_as_sent(client) -> None:
    resp = client.post(
        "/doc/parse",
        files={"file": ("p.html", HTML, "text/html")},
        data={"summary_mode": "off", "generate_summary": "false"},
        headers=WIRE,
    )
    assert resp.status_code == 200, resp.text
    assert _created_by(resp.json()["doc_id"]) == WHO


def test_the_mcp_hop_carries_the_identity_through(client) -> None:
    """The real in-process hop, not a stubbed post: the value has to survive
    httpx on the way out and Starlette on the way back in."""
    import mantisfetch_mcp as mm

    ctx = SimpleNamespace(headers=_asgi_headers(WHO.encode("utf-8")))
    out = asyncio.run(
        mm.doc_parse(
            content_b64=base64.b64encode(b"# hi\n").decode(),
            filename="n.md",
            store_only=True,
            ctx=ctx,
        )
    )
    assert _created_by(out["doc_id"]) == WHO


def test_owner_scoped_search_over_mcp_finds_a_rest_upload(client, monkeypatch) -> None:
    """Both doors have to land on the same string, or the owner cannot see
    their own upload once the filter is on."""
    import mantisfetch_mcp as mm

    monkeypatch.setenv("MANTISFETCH_OWNER_SCOPED_DISCOVERY", "true")
    monkeypatch.setenv("MANTISFETCH_MCP_TOKEN", "secret")
    stored = client.post(
        "/doc/parse",
        files={"file": ("zhangsan-notes.md", b"# notes\n", "application/octet-stream")},
        data={"store_only": "true"},
        headers={**WIRE, "Authorization": "Bearer secret"},
    )
    assert stored.status_code == 200, stored.text

    ctx = SimpleNamespace(headers=_asgi_headers(WHO.encode("utf-8")))
    found = asyncio.run(mm.doc_search(q="zhangsan-notes", ctx=ctx))
    assert stored.json()["doc_id"] in [row["doc_id"] for row in found["results"]]
