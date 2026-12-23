"""Versioned schema migrations and the embedding-dimension reindex.

    python -m app.migrate                       apply pending migrations, then verify
    python -m app.migrate --status              show applied/pending migrations and dimensions
    python -m app.migrate reindex --dim N --confirm
                                                rebuild HNSW indexes at N dims and re-embed every chunk
    python -m app.migrate unlock                clear a lock left by a crashed runner

Applied migrations are recorded in `schema_migration` (version, name, checksum, applied_at).
A runner holds the `schema_lock:migrate` record while it works, so concurrent runners queue
instead of racing. The HNSW dimension lives in `schema_meta:embedding`.

Services never change the schema on their own: at startup they call `startup_check`, which
fails if the database is behind, ahead, tampered with, or built for a different embedding
dimension. With AUTO_MIGRATE=true (local dev and tests) the check applies pending
migrations first.
"""
import argparse
import asyncio
import logging
import os
import re
import socket
import sys
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from app.config import settings
from app.migrations import Migration, load_migrations

logger = logging.getLogger(__name__)

HNSW_INDEXES = {
    "text_chunk": "text_embedding_idx",
    "image_chunk": "image_embedding_idx",
    "curriculum_chunk": "curriculum_embedding_idx",
}
LOCK_RECORD = "schema_lock:migrate"
LOCK_STALE_SECONDS = 30 * 60
LOCK_RENEW_SECONDS = 60
_DIM_RE = re.compile(r"\bHNSW\s+DIMENSION\s+(\d+)", re.IGNORECASE)


class SchemaError(RuntimeError):
    """The database schema is not what this code expects."""


class MigrationLockError(SchemaError):
    """Another runner holds the migration lock."""


# --------------------------------------------------------------------- helpers

async def _run(db, sql: str, params: dict | None = None) -> list[Any]:
    """Run a (multi-statement) query and fail on ANY statement error.

    The SDK's `query()` only returns the last statement's result and silently drops errors
    from earlier statements, which is not acceptable for schema changes."""
    raw = await db.query_raw(sql, params)
    if raw.get("error"):
        err = raw["error"]
        raise SchemaError(err.get("message", str(err)) if isinstance(err, dict) else str(err))
    results = raw.get("result") or []
    for stmt in results:
        if stmt.get("status") != "OK":
            raise SchemaError(f"{stmt.get('kind', 'Error')}: {stmt.get('result')}")
    return [stmt.get("result") for stmt in results]


def _is_conflict(text: Any) -> bool:
    return "conflict" in str(text).lower()


async def _run_retrying(db, sql: str, params: dict | None = None, attempts: int = 20) -> list[Any]:
    """`_run` for small idempotent statements that concurrent runners may collide on."""
    for attempt in range(attempts):
        try:
            return await _run(db, sql, params)
        except SchemaError as e:
            if not _is_conflict(e) or attempt == attempts - 1:
                raise
            await asyncio.sleep(0.05 * (attempt + 1))
    raise AssertionError("unreachable")


async def _tables(db) -> set[str]:
    info = (await _run(db, "INFO FOR DB"))[0] or {}
    return set((info.get("tables") or {}).keys())


async def bootstrap(db) -> None:
    """Bookkeeping tables. Not a migration: they hold the migration state itself."""
    await _run_retrying(db, """
        DEFINE TABLE IF NOT EXISTS schema_migration SCHEMALESS;
        DEFINE TABLE IF NOT EXISTS schema_meta SCHEMALESS;
        DEFINE TABLE IF NOT EXISTS schema_lock SCHEMALESS;
    """)


async def applied_migrations(db) -> list[dict]:
    if "schema_migration" not in await _tables(db):
        return []
    rows = (await _run(db, "SELECT version, name, checksum, applied_at FROM schema_migration ORDER BY version"))[0]
    return rows or []


async def stored_dimension(db) -> int | None:
    if "schema_meta" not in await _tables(db):
        return None
    rows = (await _run(db, "SELECT dimension FROM schema_meta:embedding"))[0] or []
    dim = rows[0].get("dimension") if rows else None
    return int(dim) if dim else None


async def index_dimensions(db) -> dict[str, int | None]:
    """Dimension each HNSW index was actually built with (None when the index is missing)."""
    dims: dict[str, int | None] = {}
    for table, index in HNSW_INDEXES.items():
        info = (await _run(db, f"INFO FOR TABLE {table}"))[0] or {}
        definition = (info.get("indexes") or {}).get(index)
        match = _DIM_RE.search(definition or "")
        dims[table] = int(match.group(1)) if match else None
    return dims


def pending_migrations(applied: list[dict], migrations: list[Migration]) -> list[Migration]:
    """Migrations not yet applied. Raises if the DB is ahead of the code or was tampered with."""
    known = {m.version: m for m in migrations}
    newest = migrations[-1].version if migrations else 0
    for row in applied:
        version = int(row["version"])
        mig = known.get(version)
        if mig is None:
            raise SchemaError(
                f"Database schema is newer than this code: migration {version} ({row.get('name')}) is "
                f"applied but this build only knows up to {newest}. Deploy a newer build or restore a backup."
            )
        if row.get("checksum") != mig.checksum:
            raise SchemaError(
                f"Checksum mismatch for applied migration {version}_{mig.name}: the file changed after it "
                f"was applied. Never edit an applied migration; revert it and add a new one."
            )
    done = {int(r["version"]) for r in applied}
    return [m for m in migrations if m.version not in done]


def _owner() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


async def acquire_lock(db, owner: str, timeout: float = 300.0, poll: float = 0.5) -> None:
    """Take `schema_lock:migrate`. CREATE of an existing record id fails atomically, so
    exactly one runner wins; the others wait for it to finish."""
    deadline = time.monotonic() + timeout
    while True:
        raw = await db.query_raw(
            f"CREATE {LOCK_RECORD} CONTENT {{ owner: $owner, acquired_at: time::now() }}", {"owner": owner}
        )
        stmt = (raw.get("result") or [{}])[0]
        if stmt.get("status") == "OK":
            return
        if stmt.get("kind") != "AlreadyExists" and not _is_conflict(stmt.get("result")):
            raise SchemaError(f"could not take migration lock: {stmt.get('result') or raw.get('error')}")
        # Break a lock whose holder crashed long ago. Conditional DELETE: only that stale row.
        await _run_retrying(db, f"DELETE {LOCK_RECORD} WHERE acquired_at < time::now() - {LOCK_STALE_SECONDS}s")
        if time.monotonic() >= deadline:
            holder = (await _run(db, f"SELECT owner, acquired_at FROM {LOCK_RECORD}"))[0] or [{}]
            raise MigrationLockError(
                f"Timed out waiting for the migration lock held by {holder[0].get('owner')} since "
                f"{holder[0].get('acquired_at')}. If that runner is dead: python -m app.migrate unlock"
            )
        await asyncio.sleep(poll)


async def release_lock(db, owner: str) -> None:
    try:
        await _run_retrying(db, f"DELETE {LOCK_RECORD} WHERE owner = $owner", {"owner": owner})
    except Exception:
        logger.exception("Could not release the migration lock (owner %s)", owner)


async def _renew_lock(db, owner: str) -> None:
    """Keep the lock fresh: re-embedding a large corpus takes longer than LOCK_STALE_SECONDS,
    and another runner would break the lock half way through."""
    while True:
        await asyncio.sleep(LOCK_RENEW_SECONDS)
        try:
            await _run_retrying(db, f"UPDATE {LOCK_RECORD} SET acquired_at = time::now() WHERE owner = $owner",
                                {"owner": owner})
        except Exception:
            logger.warning("Could not renew the migration lock (owner %s)", owner, exc_info=True)


@asynccontextmanager
async def migration_lock(db, timeout: float) -> AsyncIterator[None]:
    owner = _owner()
    await acquire_lock(db, owner, timeout=timeout)
    renewer = asyncio.create_task(_renew_lock(db, owner))
    try:
        yield
    finally:
        renewer.cancel()
        await asyncio.gather(renewer, return_exceptions=True)
        await release_lock(db, owner)


async def probe_dimension() -> int:
    """EMBEDDING_DIM when set, else one live embedding call."""
    if settings.EMBEDDING_DIM > 0:
        return settings.EMBEDDING_DIM
    from app.provider_router import router

    dim = len(await router.embed_text("probe"))
    if dim < 64 or dim > 8192:
        raise SchemaError(f"Embedding dimension probe returned {dim}; refusing to continue. "
                          f"Model: {settings.EMBEDDING_MODEL}")
    logger.info("Embedding dimension probe: %d (model: %s)", dim, settings.EMBEDDING_MODEL)
    return dim


# --------------------------------------------------------------------- migrate

async def migrate(
    db,
    migrations: list[Migration] | None = None,
    *,
    dim: int | None = None,
    lock_timeout: float = 300.0,
) -> list[int]:
    """Apply pending migrations in order under the lock. Returns the versions applied."""
    migrations = load_migrations() if migrations is None else migrations
    await bootstrap(db)
    async with migration_lock(db, lock_timeout):
        # Read state only once we hold the lock: another runner may have just finished.
        pending = pending_migrations(await applied_migrations(db), migrations)
        if not pending:
            return []

        stored = await stored_dimension(db)
        built = {d for d in (await index_dimensions(db)).values() if d}
        if len(built) > 1:
            raise SchemaError(f"HNSW indexes were built with different dimensions {sorted(built)}; "
                              f"run `python -m app.migrate reindex`")
        # Adopting a database the old startup code created: keep the dimension its indexes
        # already have (the startup check then reports any mismatch with the config).
        record_dim = stored or (built.pop() if built else None)
        if record_dim is None and any(m.needs_dim for m in pending):
            record_dim = dim or await probe_dimension()

        done: list[int] = []
        for mig in pending:
            meta = ""
            if record_dim and stored is None:
                meta = "UPSERT schema_meta:embedding CONTENT { dimension: $dim, updated_at: time::now() };"
            script = (
                "BEGIN TRANSACTION;\n"
                f"{mig.render(record_dim)}\n;\n"
                "CREATE type::record('schema_migration', $version) CONTENT "
                "{ version: $version, name: $name, checksum: $checksum, applied_at: time::now() };\n"
                f"{meta}\n"
                "COMMIT TRANSACTION;"
            )
            try:
                await _run(db, script, {"version": mig.version, "name": mig.name,
                                        "checksum": mig.checksum, "dim": record_dim})
            except SchemaError as e:
                raise SchemaError(f"migration {mig.version}_{mig.name} failed and was rolled back: {e}") from e
            if meta:
                stored = record_dim
            logger.info("Applied migration %04d_%s", mig.version, mig.name)
            done.append(mig.version)
        return done


async def verify_dimension(db, expected: int | None) -> int:
    stored = await stored_dimension(db)
    if stored is None:
        raise SchemaError("No embedding dimension is recorded in schema_meta; run `python -m app.migrate`.")
    built = await index_dimensions(db)
    wrong = {t: d for t, d in built.items() if d != stored}
    if wrong:
        raise SchemaError(f"HNSW indexes {wrong} do not match the recorded dimension {stored}. "
                          f"Run `python -m app.migrate reindex --dim {expected or stored} --confirm`.")
    if expected and expected != stored:
        raise SchemaError(
            f"Embedding dimension mismatch: the database's HNSW indexes are {stored}-d but the configured "
            f"embedding model gives {expected}-d (EMBEDDING_DIM={settings.EMBEDDING_DIM}, "
            f"model={settings.EMBEDDING_MODEL}). Refusing to start rather than query stale indexes. Either "
            f"restore the previous embedding config or follow the reindex procedure in docs/HOSTING.md "
            f"(`python -m app.migrate reindex --dim {expected} --confirm`)."
        )
    return stored


async def verify(db, migrations: list[Migration] | None = None, *, expected_dim: int | None = None) -> None:
    """Fail unless the DB is exactly at this build's schema version and embedding dimension."""
    migrations = load_migrations() if migrations is None else migrations
    applied = await applied_migrations(db)
    if not applied:
        raise SchemaError("Database schema is not initialized (no schema_migration records). "
                          "Run `python -m app.migrate` (the compose `migrate` service does this).")
    pending = pending_migrations(applied, migrations)
    if pending:
        current = max(int(r["version"]) for r in applied)
        raise SchemaError(
            f"Database schema is at version {current} but this build expects {migrations[-1].version} "
            f"(pending: {', '.join(f'{m.version:04d}_{m.name}' for m in pending)}). "
            f"Run `python -m app.migrate`."
        )
    await verify_dimension(db, expected_dim)


async def startup_check(db) -> None:
    """Called once per process on first DB connect by backend, worker and beat."""
    dim = await probe_dimension()
    if settings.AUTO_MIGRATE:
        applied = await migrate(db, dim=dim)
        if applied:
            logger.info("AUTO_MIGRATE applied migrations %s", applied)
    await verify(db, expected_dim=dim)
    logger.info("Schema check passed (version %d, embedding dim %d)", load_migrations()[-1].version, dim)


# --------------------------------------------------------------------- reindex

async def _count(db, table: str, where: str = "", params: dict | None = None) -> int:
    rows = (await _run(db, f"SELECT count() AS n FROM {table} {where} GROUP ALL", params))[0] or []
    return int(rows[0]["n"]) if rows else 0


async def _reembed(db, table: str, text_of, *, where: str, dim: int, batch_size: int) -> int:
    from app.provider_router import router

    fields = "id, topic_name, subtopics" if table == "course_topic" else "id, text"
    total, start = 0, 0
    while True:
        rows = (await _run(
            db, f"SELECT {fields} FROM {table} {where} ORDER BY id LIMIT $n START $s",
            {"n": batch_size, "s": start},
        ))[0] or []
        if not rows:
            return total
        vectors = await router.embed_text_batch([text_of(r) or " " for r in rows])
        if len(vectors) != len(rows) or any(len(v) != dim for v in vectors):
            raise SchemaError(f"embedding provider returned wrong count/dimension while re-embedding {table}")
        await _run(
            db, "FOR $r IN $rows { UPDATE $r.id SET embedding = $r.embedding; };",
            {"rows": [{"id": r["id"], "embedding": v} for r, v in zip(rows, vectors)]},
        )
        total += len(rows)
        start += len(rows)
        logger.info("  %s: re-embedded %d rows", table, total)


async def verify_reindex(db, dim: int, expected_counts: dict[str, int]) -> dict[str, Any]:
    problems: list[str] = []
    report: dict[str, Any] = {"dimension": dim, "tables": {}}
    for table in [*HNSW_INDEXES, "course_topic"]:
        where = "WHERE embedding != NONE" if table == "course_topic" else ""
        count = await _count(db, table, where)
        bad = await _count(db, table, "WHERE embedding != NONE AND array::len(embedding) != $d", {"d": dim})
        missing = 0 if table == "course_topic" else await _count(db, table, "WHERE embedding = NONE")
        report["tables"][table] = {"rows": count, "wrong_dim": bad, "missing": missing}
        if count != expected_counts.get(table, count):
            problems.append(f"{table}: {expected_counts[table]} rows before, {count} after")
        if bad or missing:
            problems.append(f"{table}: {bad} vectors with wrong dimension, {missing} without a vector")
        if table in HNSW_INDEXES and count:
            sample = (await _run(db, f"SELECT embedding FROM {table} LIMIT 1"))[0][0]["embedding"]
            hits = (await _run(db, f"SELECT id FROM {table} WHERE embedding <|1,40|> $v", {"v": sample}))[0] or []
            report["tables"][table]["search_ok"] = bool(hits)
            if not hits:
                problems.append(f"{table}: HNSW search returned nothing")
    built = await index_dimensions(db)
    report["indexes"] = built
    if any(d != dim for d in built.values()):
        problems.append(f"index dimensions {built} != {dim}")
    if await stored_dimension(db) != dim:
        problems.append("schema_meta dimension not updated")
    if problems:
        raise SchemaError("Reindex verification failed: " + "; ".join(problems))
    return report


async def reindex(db, dim: int, *, batch_size: int = 64, lock_timeout: float = 300.0) -> dict[str, Any]:
    """Drop and recreate the HNSW indexes at `dim` and re-embed every chunk and topic vector.

    Image chunks are re-embedded from their stored text description (the image bytes are
    not kept in the DB). Re-upload a PDF to get multimodal image vectors back."""
    from app.provider_router import router

    if settings.EMBEDDING_DIM > 0 and settings.EMBEDDING_DIM != dim:
        raise SchemaError(f"EMBEDDING_DIM={settings.EMBEDDING_DIM} but --dim {dim}: set EMBEDDING_DIM={dim} "
                          f"in backend/.env first so every service agrees after the reindex.")
    probe = await router.embed_text("dimension probe")
    if len(probe) != dim:
        raise SchemaError(f"The configured embedding model returns {len(probe)}-d vectors, not {dim}. "
                          f"Fix the embedding provider config before reindexing.")

    migrations = load_migrations()
    await bootstrap(db)
    async with migration_lock(db, lock_timeout):
        applied = await applied_migrations(db)
        if not applied or pending_migrations(applied, migrations):
            raise SchemaError("Apply pending migrations (`python -m app.migrate`) before reindexing.")
        counts = {t: await _count(db, t) for t in HNSW_INDEXES}
        counts["course_topic"] = await _count(db, "course_topic", "WHERE embedding != NONE")
        logger.info("Reindexing to %d dims; rows: %s", dim, counts)

        for table, index in HNSW_INDEXES.items():
            await _run(db, f"REMOVE INDEX IF EXISTS {index} ON TABLE {table}")
        for table in HNSW_INDEXES:
            await _reembed(db, table, lambda r: r.get("text"), where="", dim=dim, batch_size=batch_size)
        await _reembed(
            db, "course_topic",
            lambda r: f"{r['topic_name']} {' '.join(r.get('subtopics') or [])}",
            where="WHERE embedding != NONE", dim=dim, batch_size=batch_size,
        )
        for table, index in HNSW_INDEXES.items():
            await _run(db, f"DEFINE INDEX {index} ON TABLE {table} FIELDS embedding HNSW DIMENSION {dim} DIST COSINE")
        await _run(db, "UPSERT schema_meta:embedding CONTENT { dimension: $d, updated_at: time::now() }", {"d": dim})
        report = await verify_reindex(db, dim, counts)
        logger.info("Reindex verified: %s", report)
        return report


# --------------------------------------------------------------------- CLI

async def status(db) -> bool:
    migrations = load_migrations()
    applied = await applied_migrations(db)
    by_version = {int(r["version"]): r for r in applied}
    print(f"Code schema version: {migrations[-1].version}")
    for m in migrations:
        row = by_version.get(m.version)
        state = "MISSING"
        if row:
            state = f"applied {row.get('applied_at')}" + ("" if row.get("checksum") == m.checksum else " CHECKSUM MISMATCH")
        print(f"  {m.version:04d}_{m.name}: {state}")
    for v in sorted(set(by_version) - {m.version for m in migrations}):
        print(f"  {v:04d}_{by_version[v].get('name')}: applied but UNKNOWN to this build (DB is newer)")
    print(f"Recorded embedding dimension: {await stored_dimension(db)}")
    print(f"HNSW index dimensions: {await index_dimensions(db)}")
    print(f"Configured EMBEDDING_DIM: {settings.EMBEDDING_DIM or '0 (probed at startup)'}")
    try:
        pending_migrations(applied, migrations)
        return len(applied) == len(migrations)
    except SchemaError as e:
        print(f"ERROR: {e}")
        return False


async def _main(args) -> int:
    from app.db import SurrealDBManager

    if args.command == "reindex":
        if not args.dim or args.dim <= 0:
            print("reindex needs --dim N", file=sys.stderr)
            return 2
        if not args.confirm:
            print(f"This drops the HNSW indexes and re-embeds every chunk at {args.dim} dims. Search is "
                  f"unavailable until it finishes. Take a backup (make backup) and stop the worker first, "
                  f"then re-run with --confirm. See docs/HOSTING.md.", file=sys.stderr)
            return 2
    db = await SurrealDBManager._connect_once()
    try:
        if args.status or args.command == "status":
            return 0 if await status(db) else 1
        if args.command == "unlock":
            await bootstrap(db)
            await _run(db, f"DELETE {LOCK_RECORD}")
            print("Migration lock cleared.")
            return 0
        if args.command == "reindex":
            report = await reindex(db, args.dim, batch_size=args.batch_size)
            print(f"Reindex complete: {report}")
            return 0
        dim = await probe_dimension()
        applied = await migrate(db, dim=dim)
        print(f"Applied migrations: {applied}" if applied else "Schema is up to date.")
        await verify(db, expected_dim=dim)
        return 0
    except SchemaError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    finally:
        await db.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.migrate", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="up", choices=["up", "status", "reindex", "unlock"])
    parser.add_argument("--status", action="store_true", help="same as the `status` command")
    parser.add_argument("--dim", type=int, help="reindex: new embedding dimension")
    parser.add_argument("--confirm", action="store_true", help="reindex: actually do it")
    parser.add_argument("--batch-size", type=int, default=64, help="reindex: rows per embedding call")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")
    return asyncio.run(_main(args))


if __name__ == "__main__":
    sys.exit(main())
