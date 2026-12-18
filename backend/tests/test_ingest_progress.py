"""#106: ingestion reports real stages with a message and a monotonic percent."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.tasks import _progress_reporter


def test_reporter_percent_never_goes_backwards():
    task = MagicMock()
    report = _progress_reporter(task)
    report("text", 50, 100, message="half")
    report("images", 10, 100, message="regress")
    report("finalizing", 1, 1, message="done", percent=100)
    percents = [c.kwargs["meta"]["percent"] for c in task.update_state.call_args_list]
    assert percents == [50, 50, 100]
    assert task.update_state.call_args_list[0].kwargs["meta"]["message"] == "half"


def test_reporter_without_total_keeps_last_percent():
    task = MagicMock()
    report = _progress_reporter(task)
    report("text", 3, 10)
    report("classifying", 0, 0)
    assert task.update_state.call_args_list[-1].kwargs["meta"]["percent"] == 30


@pytest.mark.asyncio
async def test_curriculum_ingest_reports_stages(surreal_db, tmp_path):
    from app import curriculum
    pdf = tmp_path / "syllabus.pdf"
    pdf.write_bytes(b"%PDF-1.4 unique-syllabus-bytes-106")
    pages = [SimpleNamespace(page_num=i, text=f"Unit {i} content") for i in range(1, 21)]
    events = []
    with patch("app.pdf_extractor.extract_all_pages", new=AsyncMock(return_value=pages)), \
         patch("app.curriculum_extract.syllabus_text", new=AsyncMock(return_value="text")), \
         patch("app.curriculum_extract.build_draft",
               new=AsyncMock(return_value={"method": "rules", "modules": [], "outcomes": []})):
        result = await curriculum.CurriculumManager().ingest_curriculum(
            "CS106", "Syllabus", str(pdf),
            progress_cb=lambda stage, done, total, **kw: events.append((stage, kw["percent"], kw["message"])),
        )
    assert result["status"] == "success"
    stages = [e[0] for e in events]
    assert stages[0] == "extracting" and stages[-1] == "finalizing"
    assert {"structuring", "embedding", "storing"} <= set(stages)
    # 20 pages in batches of 16 -> two embedding updates after the initial one
    assert stages.count("embedding") == 3
    percents = [e[1] for e in events]
    assert percents == sorted(percents) and percents[-1] == 100
    assert all(e[2] for e in events)
