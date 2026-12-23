"""#168: resuming an unsaved quiz, client answer timing, and retake grouping in the history."""
import pytest

from app.routers.quiz import RESUME_WINDOW_HOURS
from tests.test_learning_data import COURSE, api_client, enroll, events, new_draft, questions, save_body


@pytest.mark.asyncio
async def test_resume_reveals_only_answered_questions(surreal_db):
    await enroll()
    qid = await new_draft()
    async with api_client() as ac:
        await ac.post("/quiz/answer", json={"quiz_id": qid, "q_index": 1, "answer_index": 1, "latency_ms": 4200})
        opened = await ac.get("/quiz/open", params={"course": COURSE})
        loaded = await ac.get(f"/quiz/open/{qid}")

    summary = opened.json()
    assert summary["quiz_id"] == qid and summary["answered"] == 1 and summary["total"] == 3
    assert "questions" not in summary

    body = loaded.json()
    assert loaded.status_code == 200 and body["quiz_id"] == qid and len(body["questions"]) == 3
    q0, q1, q2 = body["questions"]
    assert q1["user_answer_index"] == 1 and q1["is_correct"] is True
    assert q1["correct_index"] == 1 and q1["explanation"] == "because 1" and q1["latency_ms"] == 4200
    for q in (q0, q2):  # unanswered: no key, no explanation
        assert q["user_answer_index"] == -1
        assert "correct_index" not in q and "explanation" not in q
    assert "because 0" not in str(body) and "because 2" not in str(body)


@pytest.mark.asyncio
async def test_resume_is_owner_only(surreal_db):
    await enroll()
    await enroll(email="other168@test.com")
    qid = await new_draft()
    async with api_client(email="other168@test.com") as other:
        stolen = await other.get(f"/quiz/open/{qid}")
        none = await other.get("/quiz/open", params={"course": COURSE})
        discard = await other.delete(f"/quiz/open/{qid}")
    assert stolen.status_code == 404 and discard.status_code == 404
    assert none.status_code == 200 and none.json() is None
    async with api_client() as ac:
        still_there = await ac.get(f"/quiz/open/{qid}")
        saved_id = (await ac.post("/quiz/save", json=save_body(qid, [0, 1, 0]))).json()["id"]
        saved_as_open = await ac.get(f"/quiz/open/{saved_id}")
        after_save = await ac.get("/quiz/open", params={"course": COURSE})
    assert still_there.status_code == 200
    assert saved_as_open.status_code == 404  # a saved quiz is not an open one
    assert after_save.json() is None


@pytest.mark.asyncio
async def test_discard_open_quiz(surreal_db):
    await enroll()
    qid = await new_draft()
    async with api_client() as ac:
        gone = await ac.delete(f"/quiz/open/{qid}")
        again = await ac.get(f"/quiz/open/{qid}")
    assert gone.status_code == 200 and again.status_code == 404


@pytest.mark.asyncio
async def test_latency_is_clamped_stored_and_logged(surreal_db):
    await enroll()
    qid = await new_draft()
    async with api_client() as ac:
        await ac.post("/quiz/answer", json={"quiz_id": qid, "q_index": 0, "answer_index": 0, "latency_ms": 3000})
        await ac.post("/quiz/answer", json={"quiz_id": qid, "q_index": 1, "answer_index": 0,
                                            "latency_ms": 99_999_999})
        await ac.post("/quiz/answer", json={"quiz_id": qid, "q_index": 2, "answer_index": 0, "latency_ms": -50})
        # a replay cannot change the recorded time
        await ac.post("/quiz/answer", json={"quiz_id": qid, "q_index": 0, "answer_index": 0, "latency_ms": 1})
        # the client's save cannot override times recorded by /quiz/answer
        body = save_body(qid, [0, 0, 0])
        for q in body["questions"]:
            q["latency_ms"] = 1
        saved = await ac.post("/quiz/save", json=body)
        listed = await ac.get("/quiz/saved", params={"course": COURSE})

    evs = await events(surreal_db, "quiz_question_answered")
    assert [e["payload"]["latency_ms"] for e in evs] == [3000, 600_000, 0]
    assert all(isinstance(e["payload"]["server_latency_ms"], int) for e in evs)

    out = saved.json()
    assert [q["latency_ms"] for q in out["questions"]] == [3000, 600_000, 0]
    assert out["avg_latency_ms"] == round((3000 + 600_000 + 0) / 3)
    assert listed.json()[0]["avg_latency_ms"] == out["avg_latency_ms"]
    done = await events(surreal_db, "quiz_completed")
    assert [i["latency_ms"] for i in done[0]["payload"]["items"]] == [3000, 600_000, 0]


@pytest.mark.asyncio
async def test_retake_latency_from_save_and_history_groups_retakes(surreal_db):
    await enroll()
    qid = await new_draft(qs=questions(prefix="Group"))
    async with api_client() as ac:
        first = (await ac.post("/quiz/save", json=save_body(qid, [0, 0, 0]))).json()["id"]
        async def start_retake(quiz_id):
            return (await ac.post(f"/quiz/saved/{quiz_id}/retake")).json()["quiz_id"]

        body = save_body(await start_retake(first), [0, 1, -1])
        body["questions"][0]["latency_ms"] = 2000
        body["questions"][1]["latency_ms"] = 10**9
        body["questions"][2]["latency_ms"] = 5000  # unanswered: its time is not kept
        retake = (await ac.post("/quiz/save", json=body)).json()
        second = await ac.post("/quiz/save", json=save_body(await start_retake(retake["id"]), [0, 1, 2]))
        other = (await ac.post("/quiz/save", json=save_body(await new_draft(), [0, 0, 0]))).json()["id"]
        listed = (await ac.get("/quiz/saved", params={"course": COURSE})).json()

    assert [q.get("latency_ms") for q in retake["questions"]] == [2000, 600_000, None]
    assert retake["avg_latency_ms"] == 301_000
    roots = {r["id"]: r["root_id"] for r in listed}
    assert roots[first] == first and roots[retake["id"]] == first and roots[second.json()["id"]] == first
    assert roots[other] == other
    flags = {r["id"]: r["retake"] for r in listed}
    assert flags[first] is False and flags[retake["id"]] is True


@pytest.mark.asyncio
async def test_expired_draft_cannot_be_resumed(surreal_db):
    await enroll()
    qid = await new_draft()
    await surreal_db.query(
        "UPDATE type::record($id) SET created_at = time::now() - <duration>$age",
        {"id": qid, "age": f"{RESUME_WINDOW_HOURS + 1}h"},
    )
    async with api_client() as ac:
        listed = await ac.get("/quiz/open", params={"course": COURSE})
        loaded = await ac.get(f"/quiz/open/{qid}")
    assert listed.json() is None
    assert loaded.status_code == 404
