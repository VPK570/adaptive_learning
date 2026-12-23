"""Admin account tools: user search/paging, CSV import, lockouts, sign-out; and guess limits."""
import asyncio

import pytest

from app.auth import _create_user, hash_password
from app.login_throttle import LoginThrottle, login_throttle
from app.routers.admin import BULK_MAX_ROWS, parse_user_csv
from tests.conftest import auth_headers
from tests.test_auth_hardening import _client, _login

SECRET = "s3cret-Passw0rd"


def _csv(*lines: str) -> bytes:
    return "\n".join(lines).encode()


async def _upload(ac, admin, raw: bytes):
    return await ac.post("/admin/users/bulk", headers=auth_headers(admin), files={"file": ("u.csv", raw, "text/csv")})


# ------------------------------------------------------------------ CSV parsing (no DB)

def test_csv_parses_bom_quotes_defaults_and_semicolons():
    rows, errors = parse_user_csv("\ufeffEmail, Password ,name,role\r\nA@X.com,password1,\"Rao, Asha\",Faculty\r\n\r\n"
                                  "b@x.com, spaced pw ,,\r\n".encode())
    assert errors == []
    assert [(r["email"], r["name"], r["role"]) for r in rows] == [
        ("a@x.com", "Rao, Asha", "faculty"), ("b@x.com", "", "student")]
    assert rows[1]["password"] == " spaced pw "          # passwords are taken literally
    rows, errors = parse_user_csv(_csv("email;password", "a@x.com;password1"))
    assert len(rows) == 1 and not errors


def test_csv_reports_every_bad_row_without_quoting_cells():
    rows, errors = parse_user_csv(_csv(
        "email,password,name,role",
        "good@x.com,password1,Good,student",
        f"{SECRET},not-an-email,X,student",
        f"r@x.com,password1,X,{SECRET}",
        "short@x.com,abc,X,student",
        "GOOD@x.com,password1,Again,student",
        "extra@x.com,password1,X,student,more",
        "empty@x.com,,X,student",
    ))
    assert [r["email"] for r in rows] == ["good@x.com"]
    assert [e["line"] for e in errors] == [3, 4, 5, 6, 7, 8]
    assert errors[0]["email"] is None
    assert "line 2" in errors[3]["errors"][0]
    assert SECRET not in str(errors)


@pytest.mark.parametrize("raw", [
    b"", b"\n\n", b"email,password\n", b"a@x.com,password1\n", b"email,password,shoe\na@x.com,password1,9\n",
    b"email,password,email\n", "email,password\nñ@x.com,password1".encode("latin-1"),
    b'email,password\n"a@x.com,password1\n',
    b"email,password\n" + b"".join(b"u%d@x.com,password1\n" % i for i in range(BULK_MAX_ROWS + 1)),
])
def test_csv_unusable_files_are_rejected(raw):
    with pytest.raises(ValueError):
        parse_user_csv(raw)


# ------------------------------------------------------------------ bulk create

@pytest.mark.asyncio
async def test_bulk_create_is_all_or_nothing(surreal_db, make_user):
    admin = await make_user("adm@test.com", "admin")
    await make_user("taken@test.com", "student")
    async with _client() as ac:
        r = await _upload(ac, admin, _csv("email,password,name,role", f"new1@test.com,{SECRET},N,student",
                                          f"taken@test.com,{SECRET},T,student"))
        assert r.status_code == 422
        assert r.json()["errors"] == [{"line": 3, "email": "taken@test.com",
                                       "errors": ["An account with this email already exists"]}]
        assert SECRET not in r.text
        assert await surreal_db.query("SELECT * FROM user WHERE email = 'new1@test.com'") == []

        r = await _upload(ac, admin, _csv("email,password,name,role", f"new1@test.com,{SECRET},N One,student",
                                          f"new2@test.com,{SECRET},,faculty"))
        assert r.status_code == 201, r.text
        assert r.json()["created"] == 2
        assert SECRET not in r.text and "hashed" not in r.text
        assert {u["email"]: (u["name"], u["role"]) for u in r.json()["users"]} == {
            "new1@test.com": ("N One", "student"), "new2@test.com": ("new2", "faculty")}
        assert (await _login(ac, "new2@test.com", SECRET)).status_code == 200


@pytest.mark.asyncio
async def test_bulk_create_undone_when_an_email_is_taken_mid_import(surreal_db, make_user, monkeypatch):
    """Someone creates one of the accounts after the check but before the insert."""
    import app.routers.admin as admin_routes
    admin = await make_user("adm@test.com", "admin")

    async def racing_hash(plain):
        try:
            await _create_user("race@test.com", hash_password("x" * 8), "student")
        except ValueError:
            pass
        return hash_password(plain)

    monkeypatch.setattr(admin_routes, "ahash_password", racing_hash)
    async with _client() as ac:
        r = await _upload(ac, admin, _csv("email,password", "first@test.com,password1", "race@test.com,password1"))
        assert r.status_code == 409, r.text
        assert [e["email"] for e in r.json()["errors"]] == ["race@test.com"]
        assert await surreal_db.query("SELECT * FROM user WHERE email = 'first@test.com'") == []


@pytest.mark.asyncio
async def test_bulk_create_database_failure_is_not_reported_as_success(surreal_db, make_user):
    """The second row fails inside the database: the request errors and the first row is undone."""
    admin = await make_user("adm@test.com", "admin")
    await surreal_db.query("DEFINE FIELD OVERWRITE name ON TABLE user TYPE string ASSERT $value != 'Boom'")
    try:
        async with _client() as ac:
            r = await _upload(ac, admin, _csv("email,password,name", "ok@test.com,password1,Fine",
                                              "bad@test.com,password1,Boom"))
            assert r.status_code == 500
    finally:
        await surreal_db.query("DEFINE FIELD OVERWRITE name ON TABLE user TYPE string")
    assert await surreal_db.query("SELECT * FROM user WHERE email IN ['ok@test.com', 'bad@test.com']") == []


@pytest.mark.asyncio
async def test_parallel_creates_of_one_email_conflict_cleanly(surreal_db, make_user):
    admin = await make_user("adm@test.com", "admin")
    async with _client() as ac:
        rs = await asyncio.gather(*(ac.post("/admin/users", headers=auth_headers(admin),
                                            json={"email": "twin@test.com", "password": "password1"}) for _ in range(3)))
    assert sorted(r.status_code for r in rs) == [201, 409, 409]


# ------------------------------------------------------------------ listing

@pytest.mark.asyncio
async def test_list_users_search_filter_and_paging(surreal_db, make_user):
    admin = await make_user("adm@test.com", "admin", "Zoe Admin")
    for i, name in enumerate(["bela", "Asha", "Chen"]):
        await make_user(f"s{i}@test.com", "student", name)
    await make_user("prof@test.com", "faculty", "Asha Prof")
    await surreal_db.query("UPDATE user SET is_active = false WHERE email = 's2@test.com'")
    async with _client() as ac:
        async def get(**params):
            r = await ac.get("/admin/users", headers=auth_headers(admin), params=params)
            assert r.status_code == 200, r.text
            return [u["email"] for u in r.json()], int(r.headers["X-Total-Count"])

        everyone, total = await get()
        assert total == len(everyone) == 5
        assert (await get(q="ASHA", sort="name")) == (["s1@test.com", "prof@test.com"], 2)
        assert (await get(q="asha", role="faculty")) == (["prof@test.com"], 1)
        assert (await get(status="disabled")) == (["s2@test.com"], 1)
        assert (await get(sort="name", role="student")) == (["s1@test.com", "s0@test.com", "s2@test.com"], 3)
        paged = []
        for offset in (0, 2, 4):
            emails, total = await get(limit=2, offset=offset)
            assert total == 5
            paged += emails
        assert paged == everyone
        assert (await get(q="nobody", limit=2)) == ([], 0)
        assert (await ac.get("/admin/users", headers=auth_headers(admin), params={"limit": 0})).status_code == 422


# ------------------------------------------------------------------ lockouts and sessions

@pytest.mark.asyncio
async def test_admin_lists_and_clears_lockouts(surreal_db, make_user, monkeypatch):
    monkeypatch.setattr(login_throttle.account, "limit", 2)
    admin = await make_user("adm@test.com", "admin")
    student = await make_user("stu@test.com", "student")
    async with _client() as ac:
        for _ in range(2):
            await _login(ac, student["email"], "nope-nope")
        assert (await _login(ac, student["email"], "password123")).status_code == 429

        assert (await ac.get("/admin/users/lockouts", headers=auth_headers(student))).status_code == 403
        row = (await ac.get("/admin/users/lockouts", headers=auth_headers(admin))).json()["accounts"][0]
        assert (row["email"], row["failures"], row["locked"]) == (student["email"], 2, True)

        url = "/admin/users/lockouts/clear"
        assert (await ac.post(url, headers=auth_headers(admin), json={})).status_code == 400
        assert (await ac.post(url, headers=auth_headers(student), json={"email": "x"})).status_code == 403
        r = await ac.post(url, headers=auth_headers(admin), json={"email": row["email"], "ip": row["ip"]})
        assert r.json() == {"cleared": 1}
        assert (await _login(ac, student["email"], "password123")).status_code == 200


@pytest.mark.asyncio
async def test_password_reset_lifts_the_lockout(surreal_db, make_user, monkeypatch):
    monkeypatch.setattr(login_throttle.account, "limit", 1)
    admin = await make_user("adm@test.com", "admin")
    student = await make_user("stu@test.com", "student")
    async with _client() as ac:
        await _login(ac, student["email"], "nope-nope")
        assert (await _login(ac, student["email"], "password123")).status_code == 429
        await ac.patch(f"/admin/users/{student['id']}", headers=auth_headers(admin), json={"password": "resetpass99"})
        assert (await _login(ac, student["email"], "resetpass99")).status_code == 200


@pytest.mark.asyncio
async def test_sign_out_everywhere_revokes_even_a_brand_new_token(surreal_db, make_user):
    admin = await make_user("adm@test.com", "admin")
    student = await make_user("stu@test.com", "student")
    async with _client() as ac:
        session = auth_headers(student)
        assert (await ac.get("/users/me", headers=session)).status_code == 200
        assert (await ac.post(f"/admin/users/{student['id']}/sign-out", headers=session)).status_code == 403
        r = await ac.post(f"/admin/users/{student['id']}/sign-out", headers=auth_headers(admin))
        assert r.status_code == 200, r.text
        assert (await ac.get("/users/me", headers=session)).status_code == 401
        assert (await ac.get("/users/me", headers=auth_headers(admin))).status_code == 200
        await asyncio.sleep(1.1)                       # the cutoff is the end of the current second
        token = (await _login(ac, student["email"], "password123")).json()["access_token"]
        assert (await ac.get("/users/me", headers={"Authorization": f"Bearer {token}"})).status_code == 200
        assert (await ac.post("/admin/users/nope/sign-out", headers=auth_headers(admin))).status_code == 404


# ------------------------------------------------------------------ guess limits

@pytest.mark.asyncio
async def test_current_password_guesses_are_limited(surreal_db, make_user, monkeypatch):
    monkeypatch.setattr(login_throttle.reauth, "limit", 3)
    user = await make_user("pw@test.com", "student")
    async with _client() as ac:
        async def change(current):
            return await ac.post("/users/me/password", headers=auth_headers(user),
                                 json={"current_password": current, "new_password": "brandnew123"})

        # In parallel, so a burst can't slip past the check either.
        codes = [r.status_code for r in await asyncio.gather(*(change("wrong-guess") for _ in range(6)))]
        assert sorted(codes) == [400] * 3 + [429] * 3
        r = await change("password123")
        assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
        assert (await _login(ac, user["email"], "password123")).status_code == 200   # sign-in is unaffected


@pytest.mark.asyncio
async def test_parallel_login_guesses_cannot_exceed_the_limit(surreal_db, make_user, monkeypatch):
    monkeypatch.setattr(login_throttle.account, "limit", 3)
    user = await make_user("burst@test.com", "student")
    async with _client() as ac:
        rs = await asyncio.gather(*(_login(ac, user["email"], "nope-nope") for _ in range(8)))
    assert sorted(r.status_code for r in rs) == [401] * 3 + [429] * 5


def test_reserve_and_release_leave_no_trace():
    t = LoginThrottle(per_account=2, per_ip=10, window_s=60)
    t.record_failure("a@x.com", "1.1.1.1")
    t.reserve("a@x.com", "1.1.1.1")
    assert t.retry_after("a@x.com", "1.1.1.1") > 0
    t.release("a@x.com", "1.1.1.1")
    assert t.retry_after("a@x.com", "1.1.1.1") == 0
    t.release("b@x.com", "1.1.1.1")                    # unknown key: no error
    assert t.snapshot()["total_accounts"] == 1
