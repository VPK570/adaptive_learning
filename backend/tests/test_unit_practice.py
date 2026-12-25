"""The shared cards and quiz of a unit (#202), its flashcard rounds (#203) and its quiz (#206)."""
import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio

from app.courses import create_course, set_enrollments
from app.provider_router import router as provider
from app.roadmap import finish_step
from app.topics import store_curriculum
from app.unit_content import QUESTIONS_PER_DIFFICULTY, ROUND_CARDS, _spread, make_content
from tests.conftest import auth_headers

ME, OTHER, OUTSIDER = "me@test.com", "other@test.com", "outsider@test.com"
UNIT = "/courses/A101/units/unit:u1"
TEXT = "A diode conducts current in one direction only, and sentence number {} says a little more about that."


class Model:
    """Stands in for the LLM: numbered items at the levels it is asked for, quoting passage 1."""

    def __init__(self):
        self.prompts, self.n, self.change = [], 0, lambda item: item

    async def chat(self, messages, **kw):
        prompt = messages[0]["content"]
        self.prompts.append(prompt)
        level = int(prompt.split("'bloom_level': an integer, one of ")[1][0])
        items = []
        for _ in range(int(prompt.split("write ")[1].split()[0])):
            self.n += 1
            item = {"question": f"Question {self.n}?", "bloom_level": level, "source": 1,
                    "quote": "conducts current in one direction only"}
            item |= ({"answer": f"Answer {self.n}"} if kw["purpose"] == "unit_cards"
                     else {"options": ["w", "x", "y", "z"], "correct_index": 1, "explanation": "Because."})
            items.append(self.change(item))
        return json.dumps(items)


@pytest_asyncio.fixture
async def api(surreal_db, make_user, monkeypatch, no_background_content):
    from server import app
    users = {e: await make_user(e) for e in (ME, OTHER, OUTSIDER)}
    users["prof"] = await make_user("prof@test.com", "faculty")
    users["stranger"] = await make_user("stranger@test.com", "faculty")
    users["admin"] = await make_user("boss@test.com", "admin")
    await create_course("A101", "A", "d", owner_email="prof@test.com")
    for student in (ME, OTHER):
        await set_enrollments(student, ["A101"], assigned_by="boss@test.com")
    topics = [{"topic_name": t, "subtopics": [], "prerequisites": []} for t in ("Junctions", "Rectifiers", "BJT")]
    await store_curriculum("A101", {"modules": [
        {"module_no": 1, "title": "Diodes", "assessable": True, "topics": topics}], "outcomes": []})
    await surreal_db.query("CREATE document:notes CONTENT $d", {"d": {
        "course_code": "A101", "filename": "Notes.pdf", "content_hash": "n", "doc_type": "material",
        "file_url": "/pdfs/A101/n.pdf"}})
    await surreal_db.query("INSERT INTO text_chunk $rows", {"rows": [
        {"course_code": "A101", "source_title": "Notes.pdf", "topic": "Rectifiers" if p == 1 else "Junctions", "page": p,
         "text": TEXT.format(p), "embedding": [0.1] * 1536, "content_type": "text"} for p in range(1, 8)]})
    for key, position, names in (("u1", 1, ["Junctions", "Rectifiers"]), ("u2", 2, ["BJT"])):
        await surreal_db.query("CREATE type::record('unit', $key) CONTENT $u", {"key": key, "u": {
            "course_code": "A101", "module_no": 1, "position": position, "title": key, "topics": names,
            "status": "draft", "pages": [{"document_id": "document:notes", "document": "Notes.pdf", "first": 1, "last": 5}]}})
    model = Model()
    monkeypatch.setattr(provider, "chat", AsyncMock(side_effect=model.chat))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as ac:
        app.state.knowledge_state = __import__("app.knowledge_state", fromlist=["x"]).KnowledgeStateManager()

        async def call(method, url, who=ME, **kw):
            return await ac.request(method, url, headers=auth_headers(users[who]), **kw)

        async def work():
            """Run what was queued, like the worker."""
            jobs = [c.kwargs for c in no_background_content.await_args_list]
            no_background_content.reset_mock()
            return [await make_content(j["course_code"], j["unit_id"], j["run"]) for j in jobs]

        async def ready():
            assert (await call("POST", "/courses/A101/modules/1/publish", "prof")).status_code == 200
            await work()
            await finish_step("A101", ME, "unit:u1", "read")

        async def rate(*known, who=ME):
            state = (await call("GET", f"{UNIT}/flashcards", who)).json()
            for k in known:
                res = await call("POST", f"{UNIT}/flashcards/rate", who, json={
                    "lap": state["lap"], "position": len(state["results"]), "known": k, "latency_ms": 900})
                assert res.status_code == 200, res.text
                state = res.json()
            return state

        async def content():
            return (await call("GET", f"{UNIT}/content", "prof")).json()

        async def steps(unit=0):
            data = (await call("GET", "/courses/A101/roadmap")).json()
            return data["modules"][0]["units"][unit]["steps"]
        call.db, call.model, call.queued, call.work = surreal_db, model, no_background_content, work
        call.ready, call.rate, call.content, call.steps = ready, rate, content, steps
        yield call


def test_passages_are_spread_over_the_unit():
    pages = [{"n": i} for i in range(40)]
    for offset in (0, 0.5, 0.99):
        got = [p["n"] for p in _spread(pages, offset)]
        assert len(set(got)) == 10 and got[0] < 4 and got[-1] >= 36
    assert _spread(pages[:3], 0.9) == pages[:3]


@pytest.mark.asyncio
async def test_publishing_makes_the_content_in_the_background(api):
    res = await api("POST", "/courses/A101/modules/1/publish", "prof")
    assert [u["content"]["status"] for u in res.json()["modules"][0]["units"]] == ["making", "making"]
    assert api.model.prompts == [] and api.queued.await_count == 2
    total = sum(ROUND_CARDS) + 3 * QUESTIONS_PER_DIFFICULTY
    assert await api.work() == [total, total]
    got = await api.content()
    assert got["status"] == "ready" and not got["outdated"]
    assert [c["round"] for c in got["cards"]] == [1] * ROUND_CARDS[0] + [2] * ROUND_CARDS[1]
    assert [q["difficulty"] for q in got["questions"]] == [d for d in ("easy", "medium", "hard") for _ in range(3)]
    for item in [*got["cards"], *got["questions"]]:
        assert item["source"] == {"document_id": "document:notes", "document": "Notes.pdf", "page": 1,
                                  "quote": "conducts current in one direction only"}
        assert item["topic"] == "Rectifiers"       # what passage 1 is about
    assert "number 6" not in "".join(api.model.prompts)   # page 6 isn't in the unit
    # Publishing again makes nothing twice.
    await api("POST", "/courses/A101/modules/1/publish", "prof")
    assert api.queued.await_count == 0


@pytest.mark.asyncio
async def test_items_without_a_place_in_the_notes_are_dropped(api):
    api.model.change = lambda i: {**i, "source": 99, "quote": "made up words"} if api.model.n % 2 else i
    await api.ready()
    got = await api.content()
    assert got["cards"] and got["questions"]
    assert all(i["source"]["page"] == 1 for i in [*got["cards"], *got["questions"]])


@pytest.mark.asyncio
async def test_failures_are_shown_and_can_be_retried(api):
    api.queued.side_effect = OSError("broker down")
    res = await api("POST", "/courses/A101/modules/1/publish", "prof")
    assert res.status_code == 200
    assert res.json()["modules"][0]["units"][0]["content"]["status"] == "failed"
    api.queued.side_effect = None
    assert (await api("POST", f"{UNIT}/content", "prof")).json()["status"] == "making"
    api.model.change = lambda i: {}
    with pytest.raises(ValueError, match="No usable"):
        await api.work()
    # A run that was replaced stores nothing, even when it ends last.
    api.model.change = lambda i: i
    await api("POST", f"{UNIT}/content", "prof")
    old = api.queued.await_args_list[0].kwargs
    await api("POST", f"{UNIT}/content", "prof")
    assert await make_content("A101", "unit:u1", old["run"]) == 0
    assert (await api.content())["cards"] == []
    assert (await api.work())[-1] > 0
    assert (await api.content())["status"] == "ready"


@pytest.mark.asyncio
async def test_task_records_a_final_failure(api, monkeypatch):
    from app import tasks
    from app.unit_content import ContentError, fail_content
    await api("POST", "/courses/A101/modules/1/publish", "prof")
    job = api.queued.await_args_list[0].kwargs
    await fail_content("unit:u1", "another run", "no")
    assert (await api.content())["status"] == "making"
    said = []

    class Loop:
        def run_until_complete(self, coro):
            said.append(coro.cr_frame.f_locals.get("message"))
            coro.close()
            if len(said) == 1:
                raise ContentError("No text")
    monkeypatch.setattr(tasks, "_worker_loop", Loop())
    with pytest.raises(ContentError):
        tasks.make_unit_content_task.run(**job)
    assert said == [None, "No text"]


@pytest.mark.asyncio
async def test_faculty_edit_delete_and_remake_single_items(api):
    await api.ready()
    got = await api.content()
    card, question = got["cards"][0], got["questions"][0]

    async def item(method, item_id, path="", who="prof", **body):
        return await api(method, f"{UNIT}/items/{item_id}{path}", who, **({"json": body} if body else {}))
    changed = (await item("PUT", card["id"], question="New?", answer="Yes")).json()["cards"][0]
    assert changed == {**card, "question": "New?", "answer": "Yes", "edited": True}
    changed = (await item("PUT", question["id"], question="Q?", options=["a", "b"], correct_index=0)).json()["questions"][0]
    assert (changed["options"], changed["correct_index"], changed["difficulty"]) == (["a", "b"], 0, "easy")
    assert (await item("PUT", question["id"], question="Q?", options=["a", "a"], correct_index=0)).status_code == 422
    assert (await item("PUT", card["id"], question="Q?", answer=" ")).status_code == 422
    after = (await item("POST", question["id"], "/remake")).json()["questions"][0]
    assert after["id"] == question["id"] and after["question"] != "Q?" and after["difficulty"] == "easy"
    assert len((await item("DELETE", card["id"])).json()["cards"]) == len(got["cards"]) - 1
    assert (await item("DELETE", card["id"])).status_code == 404
    for q in got["questions"][1:]:
        await item("DELETE", q["id"])
    assert (await item("DELETE", question["id"])).status_code == 422       # the last one
    for who in (ME, "stranger"):
        assert (await item("DELETE", question["id"], who=who)).status_code == 403
        assert (await api("GET", f"{UNIT}/content", who)).status_code == 403


@pytest.mark.asyncio
async def test_changed_units_are_marked_outdated(api):
    await api.ready()
    await api.db.query("UPDATE unit:u1 SET pages[0].last = 7")
    assert (await api.content())["outdated"] is True


@pytest.mark.asyncio
async def test_rounds(api):
    assert (await api("GET", f"{UNIT}/flashcards")).status_code == 404     # still a draft
    await api.ready()
    first, new = ROUND_CARDS
    state = await api.rate(*[False, False], *[True] * (first - 2))
    assert (state["wrong"], state["round_2"], state["finished"]) == (2, {"wrong": 2, "new": new}, False)
    assert (await api("POST", f"{UNIT}/quiz")).status_code == 403

    async def go(redo, after):
        return (await api("POST", f"{UNIT}/flashcards/next", json={"after": after, "redo": redo})).json()
    def asked(state):
        return [c["question"] for c in state["cards"]]
    cards = asked(state)
    state = await go(True, 0)
    assert state["redo"] and asked(state) == cards[:2] and state["results"] == []
    assert await go(True, 0) == state                       # a double click starts one lap
    state = await api.rate(True, False)
    assert state["wrong"] == 1
    state = await go(False, 1)
    # Wrong in round 1 counts, whatever the redo said.
    assert state["round"] == 2 and asked(state)[:2] == cards[:2] and len(state["cards"]) == 2 + new
    state = await api.rate(*[True] * (1 + new))
    assert not state["finished"] and (await api.steps())["quiz"] == "locked"
    # Leaving halfway loses nothing.
    assert (await api("GET", f"{UNIT}/flashcards")).json()["results"] == [True] * (1 + new)
    state = await api.rate(False)
    assert state["finished"] and state["round_2"] is None
    assert await api.steps() == {"read": "done", "flashcards": "done", "quiz": "open"}
    assert asked(await go(True, 2)) == [asked(state)[-1]]
    assert (await go(False, 2))["round"] == 2               # there is no round 3


@pytest.mark.asyncio
async def test_a_rating_counts_once(api):
    await api.ready()
    await api("GET", f"{UNIT}/flashcards")
    body = {"lap": 0, "position": 0, "known": True, "latency_ms": 5}
    both = await asyncio.gather(*(api("POST", f"{UNIT}/flashcards/rate", json=body) for _ in range(4)))
    assert {len(r.json()["results"]) for r in both} == {1}
    assert sum(1 for r in both if r.json()["rewards"]) == 1
    rows = await api.db.query("SELECT topic_id AS topic, source FROM question_log WHERE student_id = $me", {"me": ME})
    assert rows == [{"topic": "Rectifiers", "source": "flashcard"}]
    run = (await api.db.query("SELECT laps FROM unit_cards"))[0]["laps"][0]
    assert run["ratings"][0]["latency_ms"] == 5
    for bad in ({**body, "position": 3}, {**body, "lap": 4}):
        assert (await api("POST", f"{UNIT}/flashcards/rate", json=bad)).json()["results"] == [True]


@pytest.mark.asyncio
async def test_content_made_again_does_not_change_a_round_that_was_started(api):
    await api.ready()
    before = (await api("GET", f"{UNIT}/flashcards")).json()["cards"]
    await api("POST", f"{UNIT}/content", "prof")
    await api.work()
    assert (await api("GET", f"{UNIT}/flashcards")).json()["cards"] == before


@pytest.mark.asyncio
async def test_no_new_cards_and_none_wrong_ends_after_round_1(api):
    await api.ready()
    await api.db.query("DELETE unit_item WHERE round = 2")
    state = await api.rate(*[True] * ROUND_CARDS[0])
    assert state["finished"] and (await api.steps())["quiz"] == "open"


@pytest.mark.asyncio
async def test_quiz_any_score_opens_the_next_unit(api):
    await api.ready()
    await finish_step("A101", ME, "unit:u1", "flashcards")
    await api.db.query("UPDATE unit:u1 SET title = $t", {"t": "T" * 120})
    quiz = (await api("POST", f"{UNIT}/quiz")).json()
    assert len(quiz["topic"]) == 100                         # what /quiz/save accepts
    assert [q["bloom_level"] for q in quiz["questions"]] == [1] * 3 + [3] * 3 + [5] * 3
    assert not any("correct_index" in q or "source" in q for q in quiz["questions"])
    first = await api("POST", "/quiz/answer", json={"quiz_id": quiz["quiz_id"], "q_index": 0, "answer_index": 1})
    assert first.json()["is_correct"] is True
    again = (await api("POST", f"{UNIT}/quiz")).json()       # picked up where it was left
    assert again["quiz_id"] == quiz["quiz_id"] and again["answered"] == 1
    assert (await api("GET", "/quiz/open", params={"course": "A101"})).json() is None

    question = (await api.content())["questions"][1]
    await api("PUT", f"{UNIT}/items/{question['id']}", "prof", json={
        "question": "Changed?", "options": ["a", "b"], "correct_index": 0})
    body = {"course_code": "A101", "topic": quiz["topic"], "quiz_id": quiz["quiz_id"],
            "questions": [{"user_answer_index": 0}] * len(quiz["questions"])}
    saved = (await api("POST", "/quiz/save", json=body)).json()
    # The one that was answered counts as it was; the correction reached the one that wasn't (#209).
    assert saved["questions"][0]["question"] == quiz["questions"][0]["question"]
    assert saved["score"] == 2 and saved["questions"][1]["question"] == "Changed?"
    assert (await api.steps())["quiz"] == "done" and (await api.steps(1))["read"] == "open"
    rows = await api.db.query("SELECT topic_id AS topic, source FROM question_log WHERE student_id = $me", {"me": ME})
    assert len(rows) == 9 and {(r["topic"], r["source"]) for r in rows} == {("Rectifiers", "quiz")}

    retake = (await api("POST", f"{UNIT}/quiz")).json()
    assert retake["retake"] and retake["quiz_id"] != quiz["quiz_id"] and retake["questions"][1]["question"] == "Changed?"


@pytest.mark.asyncio
async def test_a_quiz_with_blanks_does_not_finish_the_unit(api):
    await api.ready()
    await finish_step("A101", ME, "unit:u1", "flashcards")
    quiz = (await api("POST", f"{UNIT}/quiz")).json()
    body = {"course_code": "A101", "topic": "x", "quiz_id": quiz["quiz_id"], "questions": [{}] * len(quiz["questions"])}
    assert (await api("POST", "/quiz/save", json=body)).status_code == 200
    assert (await api.steps())["quiz"] == "open"


@pytest.mark.asyncio
async def test_units_published_before_there_was_content(api):
    await api.db.query("UPDATE unit SET status = 'published'")
    await finish_step("A101", ME, "unit:u1", "read")
    for _ in range(2):
        assert (await api("GET", f"{UNIT}/flashcards")).json()["status"] == "making"
    assert api.queued.await_count == 1
    await api.work()
    assert (await api("GET", f"{UNIT}/flashcards")).json()["status"] == "ready"


@pytest.mark.asyncio
async def test_access_and_cleanup(api):
    await api.ready()
    assert (await api("GET", f"{UNIT}/flashcards", OTHER)).status_code == 403     # hasn't read it
    for who in (OUTSIDER, "prof"):
        assert (await api("GET", f"{UNIT}/flashcards", who)).status_code == 403
        assert (await api("POST", f"{UNIT}/quiz", who)).status_code == 403
    await api("GET", f"{UNIT}/flashcards")
    await api.db.query("DELETE unit:u1")
    for table in ("unit_content", "unit_item", "unit_cards"):
        left = await api.db.query(f"SELECT VALUE unit_id FROM {table}")
        assert "unit:u1" not in left
    assert (await api("DELETE", "/courses/A101", "prof")).status_code == 200
    assert await api.db.query("SELECT * FROM unit_item") == []
