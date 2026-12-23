"""Upload -> extract -> store: damaged and scanned PDFs, API checks, task redelivery, leftover files."""
import asyncio
import io
import os
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pypdf
import pytest
import pytest_asyncio
from PIL import Image
from pypdf.generic import DictionaryObject, NameObject

from app import pdf_extractor as pe
from app import task_registry, tasks
from app.ingest_scan import clean_extracted_text
from tests.test_rag import _make_test_pdf

LONG_TEXT = "This page has a proper text layer that says something about diodes and transistors."


# ── Extraction ─────────────────────────────────────────────────────────────

def _image_pdf(seed: int = 1) -> bytes:
    image = Image.effect_noise((200, 200), 40 + seed).convert("RGB")
    out = io.BytesIO()
    image.save(out, "PDF")
    return out.getvalue()


def _merge(*parts: bytes) -> pypdf.PdfWriter:
    writer = pypdf.PdfWriter()
    for part in parts:
        writer.append(io.BytesIO(part))
    return writer


def _save(writer, path) -> str:
    with open(path, "wb") as f:
        writer.write(f)
    return str(path)


def _blank(pages=1) -> pypdf.PdfWriter:
    writer = pypdf.PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(100, 100)
    return writer


def _bytes(writer) -> bytes:
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_images_behind_indirect_references_are_found():
    writer = _merge(_image_pdf())
    page = writer.pages[0]
    resources = DictionaryObject(page["/Resources"])
    resources[NameObject("/XObject")] = writer._add_object(DictionaryObject(resources["/XObject"]))
    page[NameObject("/Resources")] = writer._add_object(resources)
    pages, with_images = pe._sync_extract_all_pages(_bytes(writer))
    assert len(pages[0].images) == 1 and with_images == {1}


def test_repeated_image_is_taken_once():
    logo = _image_pdf()
    pages, _ = pe._sync_extract_all_pages(_bytes(_merge(logo, logo, logo)))
    assert [len(p.images) for p in pages] == [1, 0, 0]


def test_one_damaged_page_does_not_lose_the_rest():
    data = _bytes(_merge(_make_test_pdf("page one"), _make_test_pdf("page two")))
    real = pypdf.PageObject.extract_text

    def flaky(self, *a, **k):
        if self.page_number == 0:
            raise KeyError("/Broken")
        return real(self, *a, **k)

    with patch.object(pypdf.PageObject, "extract_text", flaky):
        pages, _ = pe._sync_extract_all_pages(data)
    assert pages[0].text == "[Page 1]\n" and "page two" in pages[1].text


@pytest.mark.asyncio
async def test_pdf_without_any_content_is_rejected(tmp_path):
    path = _save(_blank(2), tmp_path / "blank.pdf")
    with patch.object(pe, "_ocr_fallback", return_value=[]), \
         pytest.raises(pe.PDFValidationError, match="No readable text"):
        await pe.extract_all_pages(path)


@pytest.mark.asyncio
async def test_scanned_page_in_a_text_document_is_ocred(tmp_path):
    path = _save(_merge(*[_make_test_pdf(LONG_TEXT)] * 3, _image_pdf(), _bytes(_blank())), tmp_path / "mixed.pdf")
    ocr = MagicMock(return_value=[pe.PageContent(4, "[Page 4]\n" + "scanned words " * 30, [])])
    with patch.object(pe, "_ocr_fallback", ocr):
        pages = await pe.extract_all_pages(path)
    ocr.assert_called_once_with(path, [4])  # not the text pages, nor the empty fifth one
    assert "scanned words" in pages[3].text
    assert pages[3].images == [], "the image is the scan itself"


@pytest.mark.asyncio
async def test_figure_page_keeps_its_image_when_ocr_reads_little(tmp_path):
    path = _save(_merge(_image_pdf()), tmp_path / "figure.pdf")
    with patch.object(pe, "_ocr_fallback", return_value=[pe.PageContent(1, "[Page 1]\nFig. 1", [])]):
        [page] = await pe.extract_all_pages(path)
    assert page.text == "[Page 1]\nFig. 1" and len(page.images) == 1


def test_ocr_renders_one_page_at_a_time(monkeypatch):
    rendered = []

    def convert(path, dpi, first_page, last_page, **kw):
        rendered.append((first_page, last_page))
        if first_page == 3:
            raise RuntimeError("bad page")
        return [object()]

    fake_tess = SimpleNamespace(image_to_string=lambda img, timeout: "text")
    with patch.dict("sys.modules", {"pdf2image": SimpleNamespace(convert_from_path=convert), "pytesseract": fake_tess}):
        assert [p.page_num for p in pe._ocr_fallback("x.pdf", [2, 3, 7])] == [2, 7]
        assert rendered == [(2, 2), (3, 3), (7, 7)]
        monkeypatch.setattr(pe, "OCR_MAX_SECONDS", -1)
        assert pe._ocr_fallback("x.pdf", [1]) == []


def test_validation_of_permission_locked_and_oversized_pdfs(monkeypatch):
    locked = _blank()
    locked.encrypt("", "owner-only")
    pe.validate_pdf_bytes(_bytes(locked))  # opens without a password
    secret = _blank()
    secret.encrypt("user", "owner")
    with pytest.raises(pe.PDFValidationError, match="Password"):
        pe.validate_pdf_bytes(_bytes(secret))
    monkeypatch.setattr(pe, "MAX_PDF_PAGES", 2)
    with pytest.raises(pe.PDFValidationError, match="too many pages"):
        pe.validate_pdf_bytes(_bytes(_blank(3)))


def test_heading_lines_stay_in_the_text():
    pages = [pe.PageContent(1, "[Page 1]\nModule 1: Basics\nDiode Circuits\nA diode conducts one way.\nResistor\nIt resists.", []),
             pe.PageContent(2, "[Page 2]\nmore on resistors", [])]
    sections = pe.detect_sections(pages)
    assert [(s.heading, s.page_start, s.page_end) for s in sections] == [("Diode Circuits", 1, 1), ("Resistor", 1, 2)]
    text = "\n".join(s.text for s in sections)
    assert all(line in text for p in pages for line in p.text.split("\n"))
    assert pe.detect_sections([]) == []


def test_lone_surrogates_are_removed():
    cleaned = clean_extracted_text("x \ud835 = \ud835\udc00")
    assert cleaned == "x  = \U0001d400"
    cleaned.encode("utf-8")


# ── API ────────────────────────────────────────────────────────────────────

FACULTY = {"email": "fac-rob@test.com", "role": "faculty", "is_active": True}
ADMIN = {"email": "adm-rob@test.com", "role": "admin", "is_active": True}
USERS = {u["email"]: u for u in (FACULTY, ADMIN)}
COURSE = "ROB101"


def _headers(user):
    from app.auth import create_access_token
    return {"Authorization": f"Bearer {create_access_token({'sub': user['email'], 'role': user['role']})}"}


@pytest_asyncio.fixture
async def api(surreal_db, tmp_path, monkeypatch):
    from app.courses import create_course
    from app.routers import ingestion
    from server import app
    monkeypatch.setattr(ingestion.settings, "STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(ingestion.settings, "PDFS_DIR", str(tmp_path / "pdfs"))
    await surreal_db.query("DELETE ingest_task")
    await create_course(COURSE, "Robust", "d", owner_email=FACULTY["email"])
    queue = MagicMock()
    monkeypatch.setattr(ingestion, "ingest_pdf_task", queue)
    with patch("server.get_user_cached", new=AsyncMock(side_effect=lambda email: USERS.get(email))):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield SimpleNamespace(client=client, queue=queue, db=surreal_db, tmp=tmp_path)


async def _upload(api, name="notes.pdf", data=None, user=FACULTY, course=COURSE):
    return await api.client.post("/ingest", data={"course_code": course}, headers=_headers(user),
                                 files={"file": (name, _make_test_pdf("hi") if data is None else data, "application/pdf")})


@pytest.mark.asyncio
async def test_upload_is_named_after_its_task_and_title_is_clean(api):
    r = await _upload(api, name="..\\..\\etc\\week-1_\u200bnotes.pdf")
    assert r.status_code == 200, r.text
    kwargs = api.queue.apply_async.call_args.kwargs["kwargs"]
    assert kwargs["filepath"] == str(api.tmp / f"ingest_{r.json()['task_id']}.pdf")
    assert os.path.isfile(kwargs["filepath"])
    assert kwargs["document_title"] == "week 1 notes"
    assert (await task_registry.get_task(r.json()["task_id"]))["owner_email"] == FACULTY["email"]


@pytest.mark.asyncio
async def test_broker_outage_is_a_503_and_leaves_nothing_pending(api):
    api.queue.apply_async.side_effect = ConnectionError("redis down")
    r = await _upload(api)
    assert r.status_code == 503
    assert list(api.tmp.glob("*.pdf")) == []
    [row] = await api.db.query("SELECT status FROM ingest_task")
    assert row["status"] == "FAILURE"


@pytest.mark.asyncio
async def test_bad_uploads_are_refused(api, monkeypatch):
    assert (await _upload(api, name="notes.exe")).status_code == 400
    assert (await _upload(api, data=b"MZ not a pdf")).status_code == 400
    assert (await _upload(api, user=ADMIN, course="NOPE1")).status_code == 404
    monkeypatch.setattr("app.routers.ingestion.MAX_FILE_SIZE", 50)  # as if Content-Length were absent
    assert (await _upload(api)).status_code == 413
    api.queue.apply_async.assert_not_called()
    assert list(api.tmp.glob("*.pdf")) == []


async def _seed_document(db, doc_type, table, path=None):
    dim = int(os.environ["EMBEDDING_DIM"])
    await db.query("CREATE document CONTENT $d", {"d": {
        "course_code": COURSE, "filename": "Same", "content_hash": doc_type, "doc_type": doc_type, "file_path": path}})
    await db.query(f"INSERT INTO {table} $c", {"c": [{
        "course_code": COURSE, "source_title": "Same", "topic": "", "page": 1, "text": "t",
        "embedding": [0.1] * dim, "content_type": "text"}]})


@pytest.mark.asyncio
async def test_deleting_material_keeps_curriculum_of_the_same_title(api):
    pdf = api.tmp / "pdfs" / COURSE / "a.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF")
    await _seed_document(api.db, "material", "text_chunk", str(pdf))
    await _seed_document(api.db, "curriculum", "curriculum_chunk")

    async def delete(kind, name="Same"):
        r = await api.client.delete(f"/{kind}/{COURSE}", params={"filename": name}, headers=_headers(FACULTY))
        return r.status_code

    assert await delete("materials") == 200
    docs = await api.db.query("SELECT doc_type FROM document WHERE course_code = $c", {"c": COURSE})
    assert [d["doc_type"] for d in docs] == ["curriculum"]
    assert not await api.db.query("SELECT id FROM text_chunk WHERE course_code = $c", {"c": COURSE})
    assert not pdf.exists()
    assert await delete("materials") == 404

    # A wrong name used to wipe the live topics all the same.
    await api.db.query("CREATE course_topic CONTENT { course_code: $c, topic_name: 'Live', order_index: 0, subtopics: [], "
                       "prerequisites: [], learning_objectives: [] }", {"c": COURSE})
    live = "SELECT id FROM course_topic WHERE course_code = $c"
    assert await delete("curriculum", "Typo") == 404
    assert await api.db.query(live, {"c": COURSE})
    assert await delete("curriculum") == 200
    assert not await api.db.query(live, {"c": COURSE})


@pytest.mark.asyncio
async def test_status_prefers_the_recorded_outcome(api):
    await task_registry.record_task("t-final", owner_email=FACULTY["email"], course_code=COURSE, kind="pdf")
    await task_registry.revoke_if_pending("t-final")
    with patch("app.routers.tasks.celery_app.AsyncResult", return_value=MagicMock(state="RETRY")):
        r = await api.client.get("/tasks/t-final", headers=_headers(FACULTY))
    assert r.json()["status"] == "REVOKED"


# ── Worker ─────────────────────────────────────────────────────────────────

@pytest.fixture
def worker(monkeypatch, tmp_path):
    loop = asyncio.new_event_loop()
    monkeypatch.setattr(tasks, "_worker_loop", loop)
    monkeypatch.setattr(tasks.settings, "STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(tasks.settings, "PDFS_DIR", str(tmp_path / "pdfs"))
    env = SimpleNamespace(tmp=tmp_path, upload=tmp_path / "ingest_w.pdf", record=None, outcomes=[],
                          exists=AsyncMock(return_value=True), delete=AsyncMock(),
                          ingest=AsyncMock(return_value={"status": "ok"}))
    env.upload.write_bytes(b"%PDF-1.4 worker")
    monkeypatch.setattr(tasks, "_task_record", lambda tid: env.record)
    monkeypatch.setattr(tasks, "_persist_outcome", lambda tid, status, **kw: env.outcomes.append(
        (status, kw.get("error"), env.upload.exists())))
    monkeypatch.setattr(tasks, "_remove_if_unreferenced", AsyncMock(side_effect=lambda p: tasks._remove_upload(p)))
    monkeypatch.setattr("app.courses.course_exists", env.exists)
    monkeypatch.setattr("app.courses.delete_course", env.delete)
    monkeypatch.setattr(type(tasks.ingest_pdf_task._get_current_object()), "update_state", lambda self, **kw: None)

    def run(**extra):
        with patch("app.rag.RAGPipeline") as rag:
            rag.return_value.ingest_pdf = env.ingest
            return tasks.ingest_pdf_task.apply(kwargs={
                "course_code": "W1", "document_title": "Doc", "filepath": str(env.upload), **extra})

    env.run = run
    yield env
    loop.close()


def test_outcome_is_recorded_before_the_upload_is_removed(worker):
    assert worker.run().successful()
    assert worker.outcomes == [("SUCCESS", None, True)]
    assert not worker.upload.exists()


def test_redelivered_finished_task_returns_the_stored_result(worker):
    worker.record = {"status": "SUCCESS", "result": {"total_chunks": 4}}
    worker.upload.unlink()
    assert worker.run().result == {"total_chunks": 4}
    worker.ingest.assert_not_called()
    assert worker.outcomes == []


def test_cancelled_task_does_not_run_after_a_worker_restart(worker):
    worker.record = {"status": "REVOKED"}
    owned = worker.tmp / "pdfs" / "W1" / "x.pdf"
    owned.parent.mkdir(parents=True)
    owned.write_bytes(b"x")
    worker.run(owned_permanent=str(owned))
    worker.ingest.assert_not_called()
    assert not worker.upload.exists() and not owned.exists()


def test_missing_upload_is_a_recorded_failure(worker):
    worker.upload.unlink()
    assert worker.run().failed()
    assert worker.outcomes[0][0] == "FAILURE" and "upload it again" in worker.outcomes[0][1]


def test_course_deleted_during_ingest_leaves_nothing(worker):
    worker.exists.side_effect = [True, False]
    assert worker.run().failed()
    worker.delete.assert_awaited_once_with("W1")
    assert "deleted during the upload" in worker.outcomes[0][1]


def test_course_deleted_before_ingest_starts(worker):
    worker.exists.return_value = False
    assert worker.run().failed()
    worker.ingest.assert_not_called()
    assert list((worker.tmp / "pdfs" / "W1").iterdir()) == []


def test_time_limit_is_a_permanent_failure(worker, monkeypatch):
    assert tasks.INGEST_TIME_LIMIT_S < tasks.celery_app.conf.broker_transport_options["visibility_timeout"]
    monkeypatch.setattr(tasks, "INGEST_TIME_LIMIT_S", 0.01)

    async def slow(**kw):
        await asyncio.sleep(5)

    worker.ingest.side_effect = slow
    outcome = worker.run()
    assert outcome.failed() and isinstance(outcome.result, tasks.IngestAbortedError)
    assert not tasks.is_transient(outcome.result)


def test_interrupted_copy_leaves_no_permanent_file(worker, monkeypatch):
    def disk_full(src, dst):
        with open(dst, "wb") as f:
            f.write(b"%PD")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(tasks.shutil, "copyfile", disk_full)
    assert worker.run().failed()
    assert list((worker.tmp / "pdfs" / "W1").iterdir()) == []


@pytest.mark.asyncio
async def test_reaper_removes_only_uploads_nothing_will_process(surreal_db, tmp_path, monkeypatch):
    monkeypatch.setattr(tasks.settings, "STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(tasks.settings, "PDFS_DIR", str(tmp_path / "pdfs"))
    await surreal_db.query("DELETE ingest_task")
    for tid in ("queued", "failed", "abandoned"):
        await task_registry.record_task(tid, owner_email="a@b.c", course_code="C", kind="pdf")
    await task_registry.finish_task("failed", "FAILURE", error="x", files_kept=True)

    def make(name, days):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        os.utime(path, (time.time() - days * 86400,) * 2)
        return path

    kept = [make("ingest_new.pdf", 0), make("ingest_queued.pdf", 3), make("pdfs/C/live.pdf", 90), make("other.pdf", 90)]
    gone = [make("ingest_failed.pdf", 3), make("curriculum_unknown.pdf", 3), make("ingest_abandoned.pdf", 8),
            make("pdfs/C/live.pdf.ab.part", 3)]
    assert sorted(await tasks.reap_orphaned_uploads()) == sorted(p.name for p in gone)
    assert all(p.exists() for p in kept) and not any(p.exists() for p in gone)
