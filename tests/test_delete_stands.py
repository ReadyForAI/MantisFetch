"""A confirmed delete stays confirmed (#345).

A /parse pinning a doc_id could be on its way when that doc_id was deleted —
streaming, queued, or sent by the MCP server from a staging file the caller had
not removed yet — and then take the lock after the delete and create the
document again. Most often the delete had found nothing (the parse was the
first write), so only marking real deletes would not have helped.
"""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path

import httpx
import mantisfetch_docreader as dr
import pytest

import mantisfetch_common.storage as cs

TXT = ("note.txt", b"A short note about invoices.", "text/plain")
MD = ("notes.md", b"# notes\n", "application/octet-stream")


@pytest.fixture()
def docs_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    d = tmp_path / "docs"
    d.mkdir()
    monkeypatch.setattr(cs, "DEFAULT_DOCS_DIR", d)
    return d


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=dr.app), base_url="http://doc.test")


async def _parse(client: httpx.AsyncClient, doc_id: str | None, file=TXT, **data):
    form = {"summary_mode": "off", **data}
    if doc_id:
        form["doc_id"] = doc_id
    return await client.post("/parse", files={"file": file}, data=form)


def _held_before_the_lock(monkeypatch: pytest.MonkeyPatch) -> tuple[asyncio.Event, asyncio.Event]:
    """Stop a write after it was accepted and before it takes its doc_id lock —
    the parse path and the raw path both reserve the id there."""
    entered, release = asyncio.Event(), asyncio.Event()
    real = dr._reserve_doc_id

    async def held(*args, **kwargs):
        entered.set()
        await release.wait()
        return await real(*args, **kwargs)

    monkeypatch.setattr(dr, "_reserve_doc_id", held)
    return entered, release


def _refused(response: httpx.Response, doc_id: str) -> None:
    assert response.status_code == 410, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "doc_id_deleted"
    assert detail["doc_id"] == doc_id


def _scratch_is_empty(docs_dir: Path) -> bool:
    scratch = docs_dir / ".upload-tmp"
    return not scratch.exists() or list(scratch.iterdir()) == []


@pytest.mark.parametrize(
    ("file", "extra"), [(TXT, {}), (MD, {"store_only": "true"})], ids=["parse", "store_only"]
)
async def test_a_write_already_on_its_way_does_not_undo_the_delete(
    docs_dir: Path, monkeypatch: pytest.MonkeyPatch, file, extra
) -> None:
    """Window 1, and the issue's main case: the delete finds nothing."""
    entered, release = _held_before_the_lock(monkeypatch)
    async with _client() as client:
        write = asyncio.create_task(_parse(client, "DOC-801", file=file, **extra))
        await asyncio.wait_for(entered.wait(), timeout=5)
        deleted = await client.delete("/library/DOC-801")
        assert deleted.json() == {"doc_id": "DOC-801", "deleted": False}
        release.set()
        response = await asyncio.wait_for(write, timeout=10)
        manifest = await client.get("/library/DOC-801/manifest")

    _refused(response, "DOC-801")
    assert manifest.status_code == 404, manifest.text
    assert _scratch_is_empty(docs_dir), "a refusal stranded its upload"


async def test_a_write_queued_for_a_slot_is_told_deleted_not_busy(
    docs_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The delete is recorded while the write is still on its way. With every
    parse slot taken, checking only after the slot wait answered 429 with a
    Retry-After, and a retry after the grace recreated the document."""
    monkeypatch.setenv("MANTISFETCH_PARSE_QUEUE_MAX_WAIT_SEC", "0")
    entered, release = _held_before_the_lock(monkeypatch)
    taken = 0
    async with _client() as client:
        write = asyncio.create_task(_parse(client, "DOC-808"))
        await asyncio.wait_for(entered.wait(), timeout=5)
        await client.delete("/library/DOC-808")
        try:
            while not dr._parse_sem.locked():
                await dr._parse_sem.acquire()
                taken += 1
            release.set()
            response = await asyncio.wait_for(write, timeout=10)
        finally:
            for _ in range(taken):
                dr._parse_sem.release()
    _refused(response, "DOC-808")


async def test_a_write_sent_just_after_the_delete_is_refused(docs_dir: Path) -> None:
    """Window 2: the caller deleted from the library and had not yet removed its
    staging copy, which a fallback parse then read and sent."""
    async with _client() as client:
        assert (await _parse(client, "DOC-802")).status_code == 200
        deleted = await client.delete("/library/DOC-802")
        assert deleted.json()["deleted"] is True
        response = await _parse(client, "DOC-802")
    _refused(response, "DOC-802")
    assert _scratch_is_empty(docs_dir)


async def test_replace_does_not_get_past_it(docs_dir: Path) -> None:
    async with _client() as client:
        await client.delete("/library/DOC-803")
        response = await _parse(client, "DOC-803", replace="true")
    _refused(response, "DOC-803")


def test_the_mcp_tool_reports_it(client, docs_dir: Path) -> None:
    """What the Coordinator's fallback sees: the code, not a bare failure."""
    import mantisfetch_mcp as mm

    assert client.delete("/doc/library/DOC-804").json()["deleted"] is False
    with pytest.raises(mm.ToolError, match="doc_id_deleted"):
        asyncio.run(
            mm.doc_parse(
                content_b64=base64.b64encode(b"# hi\n").decode(),
                filename="n.md",
                store_only=True,
                doc_id="DOC-804",
            )
        )


async def test_after_the_grace_the_id_can_be_used_again(
    docs_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dr, "_DELETE_GRACE_SECONDS", 0.0)
    async with _client() as client:
        await client.delete("/library/DOC-805")
        response = await _parse(client, "DOC-805")
    assert response.status_code == 200, response.text


async def test_an_id_the_library_picks_is_not_refused(docs_dir: Path) -> None:
    """source_filename hands the same id back after a delete; only a caller that
    pinned the id is naming the deleted document."""
    upload = ("invoice-2024.txt", b"A short note about invoices.", "text/plain")
    async with _client() as client:
        first = await _parse(client, None, file=upload, id_strategy="source_filename")
        assert first.json()["doc_id"] == "invoice-2024", first.text
        await client.delete("/library/invoice-2024")
        second = await _parse(client, None, file=upload, id_strategy="source_filename")
    assert second.status_code == 200, second.text
    assert second.json()["doc_id"] == "invoice-2024"


async def test_it_is_refused_before_waiting_for_the_lock(
    docs_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refused up front, not after a wait whose own refusal (429, or a budget
    422) would tell the caller to try again."""
    monkeypatch.setenv("MANTISFETCH_PARSE_QUEUE_MAX_WAIT_SEC", "0")
    async with _client() as client:
        await client.delete("/library/DOC-807")
        lock = asyncio.Lock()
        dr._doc_id_parse_locks["DOC-807"] = lock
        async with lock:
            response = await _parse(client, "DOC-807")
    _refused(response, "DOC-807")
    assert _scratch_is_empty(docs_dir)


async def test_the_retention_sweep_does_not_refuse_later_writes(docs_dir: Path) -> None:
    """Nobody is told a sweep's delete happened, so there is nothing to protect."""
    async with _client() as client:
        assert (await _parse(client, "DOC-806")).status_code == 200
        removed = await dr._delete_document_locked(
            docs_dir, "DOC-806", actor=None, trigger="retention"
        )
        assert removed is True
        response = await _parse(client, "DOC-806")
    assert response.status_code == 200, response.text
