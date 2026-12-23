"""Versioned migrations, the startup schema check and the embedding reindex (issue #120).

Each test runs against its own throwaway database so it can start from an empty or a
deliberately broken schema without disturbing the shared test database.
"""
import asyncio
import uuid
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from surrealdb import AsyncSurreal

from app import migrate as mig
from app.config import settings
from app.migrations import DIM_TOKEN, Migration, checksum_of, load_migrations

DIM = 1536


def _m(version: int, name: str, sql: str) -> Migration:
    return Migration(version, name, sql, checksum_of(sql))


async def _open(db_name: str) -> AsyncSurreal:
    conn = AsyncSurreal(settings.SURREAL_URL)
    await conn.connect()
    await conn.signin({"user": settings.SURREAL_USER, "pass": settings.SURREAL_PASS})
    await conn.use(settings.SURREAL_NS, db_name)
    return conn


@pytest_asyncio.fixture
async def db_name():
    name = f"mig_{uuid.uuid4().hex[:10]}"
    yield name
    conn = await _open(name)
    await conn.query(f"REMOVE DATABASE IF EXISTS {name}")
    await conn.close()


@pytest_asyncio.fixture
async def fresh(db_name):
    conn = await _open(db_name)
    yield conn
    await conn.close()


async def _versions(conn) -> list[int]:
    return [int(r["version"]) for r in await mig.applied_migrations(conn)]


# ------------------------------------------------------------------ loading

def test_repo_migrations_are_numbered_and_checksummed():
    migrations = load_migrations()
    assert [m.version for m in migrations] == list(range(1, len(migrations) + 1))
    assert migrations[0].name == "baseline" and migrations[0].needs_dim
    assert all(len(m.checksum) == 64 for m in migrations)
    assert DIM_TOKEN not in migrations[0].render(DIM)


# ------------------------------------------------------------------ fresh / upgrade

@pytest.mark.asyncio
async def test_fresh_install_applies_everything_and_verifies(fresh):
    migrations = load_migrations()
    assert await mig.migrate(fresh, dim=DIM) == [m.version for m in migrations]
    rows = await mig.applied_migrations(fresh)
    assert [r["checksum"] for r in rows] == [m.checksum for m in migrations]
    assert all(r["applied_at"] for r in rows)
    assert await mig.stored_dimension(fresh) == DIM
    assert set((await mig.index_dimensions(fresh)).values()) == {DIM}
    await mig.verify(fresh, expected_dim=DIM)
    # Second run is a no-op
    assert await mig.migrate(fresh, dim=DIM) == []


@pytest.mark.asyncio
async def test_upgrade_from_pre_migration_database_keeps_data(fresh):
    # What the old `_init_schema` left behind: full schema, data, no migration records.
    baseline = load_migrations()[0]
    await mig._run(fresh, baseline.render(DIM))
    await fresh.query("CREATE course CONTENT { course_code: 'OLD1', course_name: 'Old', description: '', icon: '' }")
    assert await mig.applied_migrations(fresh) == []

    with pytest.raises(mig.SchemaError, match="not initialized"):
        await mig.verify(fresh, expected_dim=DIM)

    assert await mig.migrate(fresh, dim=DIM) == [m.version for m in load_migrations()]
    await mig.verify(fresh, expected_dim=DIM)
    rows = await fresh.query("SELECT course_code FROM course")
    assert [r["course_code"] for r in rows] == ["OLD1"]


@pytest.mark.asyncio
async def test_upgrade_adopts_existing_index_dimension_and_fails_closed(fresh):
    """An old DB built at 768 dims must not be silently relabelled with the new config."""
    await mig._run(fresh, load_migrations()[0].render(768))
    await mig.migrate(fresh, dim=DIM)
    assert await mig.stored_dimension(fresh) == 768
    with pytest.raises(mig.SchemaError, match="dimension mismatch"):
        await mig.verify(fresh, expected_dim=DIM)
    await mig.verify(fresh, expected_dim=768)


# ------------------------------------------------------------------ ordering / integrity

M1 = _m(1, "one", "DEFINE TABLE IF NOT EXISTS widget SCHEMAFULL; DEFINE FIELD IF NOT EXISTS a ON widget TYPE int;")
M2 = _m(2, "two", "DEFINE FIELD IF NOT EXISTS b ON widget TYPE string;")
M3 = _m(3, "three", "CREATE widget:seed CONTENT { a: 1, b: 'needs field b from migration 2' };")


@pytest.mark.asyncio
async def test_pending_migrations_apply_in_order(fresh):
    assert await mig.migrate(fresh, [M1]) == [1]
    assert await mig.migrate(fresh, [M1, M2, M3]) == [2, 3]
    assert await _versions(fresh) == [1, 2, 3]
    rows = await fresh.query("SELECT a, b FROM widget")
    assert rows == [{"a": 1, "b": "needs field b from migration 2"}]


@pytest.mark.asyncio
async def test_failed_migration_rolls_back_and_is_not_recorded(fresh):
    bad = _m(2, "bad", "DEFINE TABLE gadget SCHEMALESS; THROW 'boom';")
    await mig.migrate(fresh, [M1])
    with pytest.raises(mig.SchemaError, match="2_bad failed"):
        await mig.migrate(fresh, [M1, bad])
    assert await _versions(fresh) == [1]
    assert "gadget" not in await mig._tables(fresh)
    # The lock was released despite the failure
    assert await mig.migrate(fresh, [M1, M2]) == [2]


@pytest.mark.asyncio
async def test_checksum_tamper_is_refused(fresh):
    await mig.migrate(fresh, [M1, M2])
    edited = _m(2, "two", M2.sql + " -- edited after release")
    with pytest.raises(mig.SchemaError, match="Checksum mismatch"):
        await mig.migrate(fresh, [M1, edited])
    with pytest.raises(mig.SchemaError, match="Checksum mismatch"):
        await mig.verify(fresh, [M1, edited])


@pytest.mark.asyncio
async def test_newer_schema_fails_clearly(fresh):
    await mig.migrate(fresh, [M1, M2])
    with pytest.raises(mig.SchemaError, match="newer than this code"):
        await mig.verify(fresh, [M1])
    with pytest.raises(mig.SchemaError, match="newer than this code"):
        await mig.migrate(fresh, [M1])


@pytest.mark.asyncio
async def test_behind_schema_fails_clearly(fresh):
    await mig.migrate(fresh, [M1])
    await mig._run(fresh, "UPSERT schema_meta:embedding CONTENT { dimension: 1536 }")
    with pytest.raises(mig.SchemaError, match="version 1 but this build expects 2"):
        await mig.verify(fresh, [M1, M2])


# ------------------------------------------------------------------ concurrency / lock

@pytest.mark.asyncio
async def test_concurrent_runners_apply_each_migration_once(db_name):
    slow = _m(2, "slow", "SLEEP 300ms; DEFINE FIELD IF NOT EXISTS b ON widget TYPE string;")
    conns = [await _open(db_name) for _ in range(3)]
    try:
        results = await asyncio.gather(*(mig.migrate(c, [M1, slow, M3]) for c in conns))
        assert sorted(results, key=len) == [[], [], [1, 2, 3]]
        assert await _versions(conns[0]) == [1, 2, 3]
        assert len(await conns[0].query("SELECT * FROM widget")) == 1
        assert await conns[0].query(f"SELECT * FROM {mig.LOCK_RECORD}") == []
    finally:
        for c in conns:
            await c.close()


@pytest.mark.asyncio
async def test_held_lock_times_out(fresh):
    await mig.bootstrap(fresh)
    await fresh.query(f"CREATE {mig.LOCK_RECORD} CONTENT {{ owner: 'other', acquired_at: time::now() }}")
    with pytest.raises(mig.MigrationLockError, match="held by other"):
        await mig.migrate(fresh, [M1], lock_timeout=0.3)
    assert await mig.applied_migrations(fresh) == []


@pytest.mark.asyncio
async def test_stale_lock_is_broken(fresh):
    await mig.bootstrap(fresh)
    await fresh.query(f"CREATE {mig.LOCK_RECORD} CONTENT {{ owner: 'dead', acquired_at: time::now() - 2h }}")
    assert await mig.migrate(fresh, [M1], lock_timeout=5) == [1]


@pytest.mark.asyncio
async def test_lock_stays_fresh_during_a_long_run(fresh, monkeypatch):
    """A reindex can outlast LOCK_STALE_SECONDS; another runner must not break its lock."""
    monkeypatch.setattr(mig, "LOCK_STALE_SECONDS", 1)
    monkeypatch.setattr(mig, "LOCK_RENEW_SECONDS", 0.2)
    await mig.bootstrap(fresh)
    async with mig.migration_lock(fresh, 5):
        await asyncio.sleep(1.5)
        with pytest.raises(mig.MigrationLockError):
            await mig.acquire_lock(fresh, "other", timeout=0.5, poll=0.1)
    await mig.acquire_lock(fresh, "other", timeout=1)


# ------------------------------------------------------------------ startup check

@pytest_asyncio.fixture
async def manager_on(db_name, monkeypatch):
    """Point SurrealDBManager at the throwaway DB as a brand-new process would see it."""
    from app.db import SurrealDBManager

    saved = (SurrealDBManager._instance, SurrealDBManager._schema_checked)
    monkeypatch.setattr(settings, "SURREAL_DB", db_name)
    SurrealDBManager._instance, SurrealDBManager._schema_checked = None, False
    yield SurrealDBManager
    if SurrealDBManager._instance is not None:
        await SurrealDBManager._instance.close()
    SurrealDBManager._instance, SurrealDBManager._schema_checked = saved


@pytest.mark.asyncio
async def test_service_refuses_unmigrated_db_without_mutating_it(manager_on, fresh, monkeypatch):
    monkeypatch.setattr(settings, "AUTO_MIGRATE", False)
    with pytest.raises(mig.SchemaError, match="not initialized"):
        await manager_on.get_db()
    assert manager_on._instance is None
    assert not {"text_chunk", "schema_migration"} & await mig._tables(fresh)


@pytest.mark.asyncio
async def test_service_auto_migrates_when_enabled(manager_on, fresh, monkeypatch):
    monkeypatch.setattr(settings, "AUTO_MIGRATE", True)
    await manager_on.get_db()
    assert await _versions(fresh) == [m.version for m in load_migrations()]


@pytest.mark.asyncio
async def test_service_refuses_dimension_mismatch(manager_on, fresh, monkeypatch):
    await mig.migrate(fresh, dim=DIM)
    monkeypatch.setattr(settings, "AUTO_MIGRATE", True)
    monkeypatch.setattr(settings, "EMBEDDING_DIM", 4096)
    with pytest.raises(mig.SchemaError, match="1536-d but the configured embedding model gives 4096-d"):
        await manager_on.get_db()


@pytest.mark.asyncio
async def test_stale_index_dimension_is_detected(fresh):
    await mig.migrate(fresh, dim=DIM)
    await mig._run(fresh, "REMOVE INDEX image_embedding_idx ON TABLE image_chunk; DEFINE INDEX image_embedding_idx "
                          "ON TABLE image_chunk FIELDS embedding HNSW DIMENSION 768 DIST COSINE;")
    with pytest.raises(mig.SchemaError, match="do not match the recorded dimension"):
        await mig.verify(fresh, expected_dim=DIM)


# ------------------------------------------------------------------ reindex

NEW_DIM = 16


async def _seed_chunks(conn) -> None:
    vec = [0.5] * DIM
    for i in range(5):
        await conn.query(
            "CREATE text_chunk CONTENT { course_code: 'C1', text: $t, embedding: $e, source_title: 's', topic: 't', "
            "page: 1, content_type: 'text' }", {"t": f"chunk {i}", "e": vec})
    await conn.query(
        "CREATE image_chunk CONTENT { course_code: 'C1', text: 'a diagram', embedding: $e, source_title: 's', "
        "topic: 't', page: 1, content_type: 'image', mime_type: 'image/png', image_size_kb: 1 }", {"e": vec})
    await conn.query(
        "CREATE curriculum_chunk CONTENT { course_code: 'C1', source_title: 'syl', text: 'week 1', embedding: $e, "
        "topic: 't', page: 1, content_type: 'curriculum_text' }", {"e": vec})
    await conn.query(
        "CREATE course_topic CONTENT { course_code: 'C1', topic_name: 'Sorting', subtopics: ['merge'], "
        "prerequisites: [], learning_objectives: [], order_index: 0, embedding: $e }", {"e": vec})


def _stub_provider(monkeypatch, dim: int) -> AsyncMock:
    from app.provider_router import router

    batch = AsyncMock(side_effect=lambda texts: [[0.25] * dim for _ in texts])
    monkeypatch.setattr(router, "embed_text", AsyncMock(return_value=[0.25] * dim))
    monkeypatch.setattr(router, "embed_text_batch", batch)
    return batch


@pytest.mark.asyncio
async def test_reindex_rebuilds_indexes_and_reembeds_everything(fresh, monkeypatch):
    await mig.migrate(fresh, dim=DIM)
    await _seed_chunks(fresh)
    monkeypatch.setattr(settings, "EMBEDDING_DIM", NEW_DIM)
    batch = _stub_provider(monkeypatch, NEW_DIM)

    report = await mig.reindex(fresh, NEW_DIM, batch_size=2)

    assert report["tables"]["text_chunk"] == {"rows": 5, "wrong_dim": 0, "missing": 0, "search_ok": True}
    assert report["tables"]["image_chunk"]["rows"] == 1
    assert report["tables"]["curriculum_chunk"]["rows"] == 1
    assert report["tables"]["course_topic"]["rows"] == 1
    assert set(report["indexes"].values()) == {NEW_DIM}
    assert any("Sorting merge" in call.args[0] for call in batch.call_args_list)
    await mig.verify(fresh, expected_dim=NEW_DIM)
    with pytest.raises(mig.SchemaError, match="dimension mismatch"):
        await mig.verify(fresh, expected_dim=DIM)


@pytest.mark.asyncio
async def test_reindex_refuses_when_provider_dimension_differs(fresh, monkeypatch):
    await mig.migrate(fresh, dim=DIM)
    await _seed_chunks(fresh)
    monkeypatch.setattr(settings, "EMBEDDING_DIM", NEW_DIM)
    _stub_provider(monkeypatch, 32)
    with pytest.raises(mig.SchemaError, match="returns 32-d vectors, not 16"):
        await mig.reindex(fresh, NEW_DIM)
    # Nothing was touched
    assert set((await mig.index_dimensions(fresh)).values()) == {DIM}


@pytest.mark.asyncio
async def test_reindex_refuses_when_config_disagrees(fresh):
    await mig.migrate(fresh, dim=DIM)
    with pytest.raises(mig.SchemaError, match="set EMBEDDING_DIM=16"):
        await mig.reindex(fresh, NEW_DIM)


def test_reindex_cli_requires_confirm(capsys):
    assert mig.main(["reindex", "--dim", "16"]) == 2
    assert "--confirm" in capsys.readouterr().err
