"""#116: chat images are owned (chat_image record) and served only through signed, expiring URLs."""

import io
import time
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from PIL import Image

from app import chat_images
from app.auth import create_access_token
from app.chat_history import add_message
from app.courses import create_course, set_enrollments


def _picture(size=(8, 8), fmt="PNG", **save) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, "teal").save(out, fmt, **save)
    return out.getvalue()


PNG = _picture()

USERS = {
    "owner@test.com": {"email": "owner@test.com", "role": "student", "is_active": True},
    "peer@test.com": {"email": "peer@test.com", "role": "student", "is_active": True},
    "other@test.com": {"email": "other@test.com", "role": "student", "is_active": True},
}


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr("app.config.settings.JWT_SECRET", "test-secret-for-unit-tests-only-32chars")
    monkeypatch.setattr(chat_images, "UPLOAD_DIR", tmp_path)
    return tmp_path


async def _setup_courses():
    await create_course("IMG101", "Images", "d", owner_email="fac@test.com")
    await create_course("IMG202", "Other", "d", owner_email="fac@test.com")
    await set_enrollments("owner@test.com", ["IMG101"])
    await set_enrollments("peer@test.com", ["IMG101"])
    await set_enrollments("other@test.com", ["IMG202"])


def _client():
    from server import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _auth(email):
    return {"Authorization": "Bearer " + create_access_token({"sub": email, "role": "student"})}


def _user_lookup():
    return patch("server.get_user_cached", new=AsyncMock(side_effect=lambda email: USERS.get(email)))


async def _upload(ac, email, session="sess1", course="IMG101"):
    return await ac.post(
        "/chat-images",
        data={"session_id": session, "course_code": course},
        files={"file": ("a.png", PNG, "image/png")},
        headers=_auth(email),
    )


@pytest.mark.asyncio
async def test_upload_and_signed_download(surreal_db, env):
    await _setup_courses()
    with _user_lookup():
        async with _client() as ac:
            # anonymous upload is rejected by the auth middleware
            anon = await ac.post("/chat-images", data={"session_id": "s", "course_code": "IMG101"},
                                 files={"file": ("a.png", PNG, "image/png")})
            assert anon.status_code == 401

            resp = await _upload(ac, "owner@test.com")
            assert resp.status_code == 200, resp.text
            body = resp.json()
            image_id, url = body["image_id"], body["url"]
            assert url.startswith("/chat-images/" + image_id + "?")

            # the signed URL works without a bearer token (it is an <img src>)
            ok = await ac.get(url)
            assert ok.status_code == 200
            assert ok.content == PNG

            # unsigned
            assert (await ac.get("/chat-images/" + image_id)).status_code == 401
            # unsigned even with a valid bearer token: the token is not the credential here
            assert (await ac.get("/chat-images/" + image_id, headers=_auth("owner@test.com"))).status_code == 401

            q = parse_qs(urlparse(url).query)
            exp, sig = q["exp"][0], q["sig"][0]
            tampered_sig = ("0" if sig[0] != "0" else "1") + sig[1:]
            assert (await ac.get(f"/chat-images/{image_id}?exp={exp}&sig={tampered_sig}")).status_code == 403
            # extending the expiry invalidates the signature
            assert (await ac.get(f"/chat-images/{image_id}?exp={int(exp) + 3600}&sig={sig}")).status_code == 403

            # expired
            record = await chat_images.get_record(image_id)
            expired = chat_images.signed_url(record, ttl=60, now=time.time() - 3600)
            assert (await ac.get(expired)).status_code == 403

            # a signature for one image does not open another
            other = (await _upload(ac, "owner@test.com")).json()["image_id"]
            assert (await ac.get(f"/chat-images/{other}?exp={exp}&sig={sig}")).status_code == 403

            # legacy file on disk without a chat_image record is never served
            (env / "legacy").mkdir()
            (env / "legacy" / "old.png").write_bytes(PNG)
            assert (await ac.get(f"/chat-images/legacy/old.png?exp={exp}&sig={sig}")).status_code == 403


@pytest.mark.asyncio
async def test_owner_can_refresh_an_expired_url(surreal_db, env):
    await _setup_courses()
    with _user_lookup():
        async with _client() as ac:
            image_id = (await _upload(ac, "owner@test.com")).json()["image_id"]
            path = f"/chat/images/{image_id}/url"

            resp = await ac.get(path, headers=_auth("owner@test.com"))
            assert resp.status_code == 200, resp.text
            assert (await ac.get(resp.json()["url"])).content == PNG

            assert (await ac.get(path)).status_code == 401
            # enrolled in the same course, but not the owner
            assert (await ac.get(path, headers=_auth("peer@test.com"))).status_code == 404
            missing = await ac.get("/chat/images/sess1/nope.png/url", headers=_auth("owner@test.com"))
            assert missing.status_code == 404
            # unenrolled since
            await set_enrollments("owner@test.com", [])
            assert (await ac.get(path, headers=_auth("owner@test.com"))).status_code == 403


@pytest.mark.asyncio
async def test_upload_rejects_other_user_session_and_other_course(surreal_db, env):
    await _setup_courses()
    with _user_lookup():
        async with _client() as ac:
            assert (await _upload(ac, "owner@test.com", session="mine")).status_code == 200
            # same course, different user: cannot upload into the owner's session
            assert (await _upload(ac, "peer@test.com", session="mine")).status_code == 403
            # a session with the owner's messages is also protected
            await add_message("IMG101", "chatted", "user", "hi", user_id="owner@test.com")
            assert (await _upload(ac, "peer@test.com", session="chatted")).status_code == 403
            # user from another course cannot upload into IMG101
            assert (await _upload(ac, "other@test.com", session="x")).status_code == 403
            # owner cannot reuse an IMG101 session under another course (and is not enrolled there)
            assert (await _upload(ac, "owner@test.com", session="mine", course="IMG202")).status_code == 403
            # a fresh session in the user's own course is fine
            assert (await _upload(ac, "peer@test.com", session="peers")).status_code == 200


@pytest.mark.asyncio
async def test_query_only_loads_own_images(surreal_db, env):
    from app.routers.query import _load_chat_images, _owned_image_paths

    await _setup_courses()
    with _user_lookup():
        async with _client() as ac:
            image_id = (await _upload(ac, "owner@test.com", session="s1")).json()["image_id"]

    owner, peer = USERS["owner@test.com"], USERS["peer@test.com"]
    data = {"course_code": "IMG101", "session_id": "s1", "image_ids": [image_id]}
    paths = await _owned_image_paths(owner, data)
    loaded = _load_chat_images(paths)
    assert loaded and loaded[0]["mime"] == "image/jpeg"  # re-encoded for the model

    with pytest.raises(ValueError):  # another user's image
        await _owned_image_paths(peer, data)
    with pytest.raises(ValueError):  # own image, different session
        await _owned_image_paths(owner, {**data, "session_id": "s2"})
    with pytest.raises(ValueError):  # unknown / path-like id
        await _owned_image_paths(owner, {**data, "image_ids": ["../../etc/passwd"]})


@pytest.mark.asyncio
async def test_history_returns_signed_urls_and_hides_legacy(surreal_db, env):
    await _setup_courses()
    with _user_lookup():
        async with _client() as ac:
            image_id = (await _upload(ac, "owner@test.com", session="h1")).json()["image_id"]
            content = '{"text": "look", "images": ["%s", "h1/legacy.png"]}' % image_id
            await add_message("IMG101", "h1", "user", content, user_id="owner@test.com")
            resp = await ac.get("/chat-history", params={"course_code": "IMG101", "session_id": "h1"},
                                headers=_auth("owner@test.com"))
            assert resp.status_code == 200
            msgs = resp.json()
            assert len(msgs) == 1
            urls = msgs[0]["image_urls"]
            assert len(urls) == 1 and urls[0].startswith(f"/chat-images/{image_id}?exp=")
            assert (await ac.get(urls[0])).status_code == 200


@pytest.mark.asyncio
async def test_non_ascii_and_malformed_signatures_are_403(surreal_db, env):
    await _setup_courses()
    with _user_lookup():
        async with _client() as ac:
            body = (await _upload(ac, "owner@test.com")).json()
            image_id = body["image_id"]
            exp = parse_qs(urlparse(body["url"]).query)["exp"][0]
            # non-ASCII used to raise TypeError in hmac.compare_digest -> HTTP 500
            for bad_sig in ("é" * 64, "%C3%A9", "\u202e", "not-hex", "0" * 63, "x" * 5000):
                resp = await ac.get(f"/chat-images/{image_id}?exp={exp}&sig={bad_sig}")
                assert resp.status_code == 403, (bad_sig, resp.status_code)
            for bad_exp in ("abc", "١٢", "1e9", "-1"):
                resp = await ac.get(f"/chat-images/{image_id}?exp={bad_exp}&sig={'0' * 64}")
                assert resp.status_code == 403, (bad_exp, resp.status_code)


def test_verify_signature_rejects_non_ascii_without_raising(env):
    record = {"image_id": "s/a.png", "user_id": "u@test.com", "course_code": "C1"}
    url = chat_images.signed_url(record)
    q = parse_qs(urlparse(url).query)
    assert chat_images.verify_signature(record, q["exp"][0], q["sig"][0]) is True
    assert chat_images.verify_signature(record, q["exp"][0], "é" * 64) is False
    assert chat_images.verify_signature(record, q["exp"][0], "") is False


def test_load_chat_images_rejects_sibling_prefix_dir(monkeypatch, tmp_path):
    """`<root>/chat` must not accept `<root>/chat10/...` (prefix confusion) or `..` traversal."""
    from app.routers.query import _load_chat_images

    root = tmp_path / "user1"
    sibling = tmp_path / "user10"
    root.mkdir()
    sibling.mkdir()
    (root / "ok.png").write_bytes(PNG)
    (sibling / "leak.png").write_bytes(PNG)
    monkeypatch.setattr(chat_images, "UPLOAD_DIR", root)
    assert _load_chat_images([str(sibling / "leak.png")]) is None
    assert _load_chat_images([str(root / ".." / "user10" / "leak.png")]) is None
    assert len(_load_chat_images([str(root / "ok.png")])) == 1


@pytest.mark.asyncio
async def test_deleting_a_session_removes_only_its_own_images(surreal_db, env):
    await _setup_courses()
    with _user_lookup():
        async with _client() as ac:
            gone = (await _upload(ac, "owner@test.com", session="sess1")).json()["image_id"]
            kept = (await _upload(ac, "owner@test.com", session="sess2")).json()["image_id"]
            peers = (await _upload(ac, "peer@test.com", session="sess3")).json()["image_id"]
            assert (env / gone).is_file()
            # Someone else's session id must not delete anything.
            await ac.delete("/chat-sessions/sess3", params={"course_code": "IMG101"}, headers=_auth("owner@test.com"))
            r = await ac.delete("/chat-sessions/sess1", params={"course_code": "IMG101"}, headers=_auth("owner@test.com"))
    assert r.status_code == 200
    assert not (env / gone).exists()
    assert (env / kept).is_file() and (env / peers).is_file()
    rows = await surreal_db.query("SELECT VALUE image_id FROM chat_image")
    assert sorted(rows) == sorted([kept, peers])


@pytest.mark.asyncio
async def test_unreadable_picture_is_refused_and_leaves_no_file(surreal_db, env):
    await _setup_courses()
    whole = _picture((600, 400), "JPEG")
    with _user_lookup():
        async with _client() as ac:
            for broken in (b"\x89PNG" + b"\x00" * 40, whole[: len(whole) // 2]):
                resp = await ac.post("/chat-images", headers=_auth("owner@test.com"),
                                     data={"session_id": "s1", "course_code": "IMG101"},
                                     files={"file": ("a.png", broken, "image/png")})
                assert resp.status_code == 400 and "can't be read" in resp.json()["detail"]
    assert [f for f in env.rglob("*") if f.is_file()] == []


def test_pictures_are_shrunk_to_fit_the_models_context(tmp_path):
    from app import pictures

    (tmp_path / "phone.jpg").write_bytes(_picture((4000, 3000), "JPEG"))
    for count in (1, 3, 5):
        sent = [Image.open(io.BytesIO(pictures.shrink(tmp_path / "phone.jpg", count))) for _ in range(count)]
        assert max(sent[0].size) <= 1280
        assert abs(sent[0].width / sent[0].height - 4 / 3) < 0.01
        # one token per 32x32 pixels: together well under the 8,192 the model has for everything
        assert sum(i.width * i.height for i in sent) / 1024 < 2100

    (tmp_path / "small.png").write_bytes(_picture((300, 200)))
    assert Image.open(io.BytesIO(pictures.shrink(tmp_path / "small.png", 1))).size == (300, 200), "never enlarged"


def test_pictures_are_turned_upright_and_transparency_becomes_white(tmp_path):
    from app import pictures

    im = Image.new("RGB", (1600, 1200), "black")
    im.paste("white", (0, 0, 1600, 300))  # a white band along the stored top edge
    exif = Image.Exif()
    exif[0x0112] = 6  # turn 90 degrees clockwise to view
    im.save(tmp_path / "turned.jpg", exif=exif)
    out = Image.open(io.BytesIO(pictures.shrink(tmp_path / "turned.jpg", 1))).convert("L")
    assert out.height > out.width
    assert out.getpixel((out.width - 20, out.height // 2)) > 200 > 50 > out.getpixel((20, out.height // 2))

    Image.new("RGBA", (40, 40), (0, 0, 0, 0)).save(tmp_path / "clear.png")
    clear = Image.open(io.BytesIO(pictures.shrink(tmp_path / "clear.png", 1))).convert("L")
    assert clear.getpixel((20, 20)) > 250


def test_a_picture_claiming_huge_dimensions_is_refused(tmp_path, monkeypatch):
    from app import pictures

    monkeypatch.setattr(pictures, "MAX_SOURCE_PIXELS", 100 * 100)
    (tmp_path / "bomb.png").write_bytes(_picture((200, 200)))
    with pytest.raises(pictures.UnreadablePictureError, match="too many pixels"):
        pictures.shrink(tmp_path / "bomb.png", 1)
