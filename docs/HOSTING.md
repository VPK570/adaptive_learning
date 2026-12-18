# Hosting Runbook

## Backups and restore

### Targets

| | Target | How |
|---|---|---|
| **RPO** (max data loss) | 24 h | nightly `make backup` from cron |
| **RTO** (time to restore service) | 1 h | `make restore` into a clean stack on the same or a replacement host; the import itself takes minutes at pilot scale |

The operator who runs the server owns the backups: the nightly cron job, a
monthly `make restore-drill`, and keeping a copy of the secrets (below).

### What is covered

| Data | Where it lives | Backed up? |
|---|---|---|
| SurrealDB (users, courses, chunks + embeddings, knowledge state, logs) | `surreal_data` volume | Yes. Logical `surreal export` through the running server, never a copy of the live SurrealKV files |
| Uploaded PDFs | `backend/storage` (bind mount) | Yes |
| Chat images | `backend/uploads` (bind mount) | Yes |
| Redis | `redis_data` volume | **No.** It holds only the Celery broker and task results. A restored stack starts with an empty Redis; an ingestion that was running at backup time must be uploaded again |
| `backend/.env`, root `.env` (API keys, `JWT_SECRET`, DB/Redis passwords) | repo checkout | **No, on purpose.** Keep them in a password manager or another sealed copy. Without the same `JWT_SECRET`, existing logins are invalidated but no data is lost |
| Caddy certificates | `caddy_data` volume | No. Caddy re-issues them |

### Backup

```bash
make backup                      # = scripts/backup.sh
```

The stack must be running (at least `surrealdb`). One run does the following:

1. Exports the app namespace/database with `surreal export`. Row counts per table are taken before and after the export. If rows changed during the export, it retries once and otherwise records `counts_consistent: false`.
2. Tars `backend/storage` and `backend/uploads` and records a sha256 for every file. If the current user can't read those root-owned directories, a throwaway `alpine` container with read-only mounts does it instead.
3. Writes `manifest.json` (git sha, SurrealDB version, backend image, row counts per table, migration tables, one sample PDF and one sample chat image) and `SHA256SUMS`.
4. Packs everything into `backups/alp-backup-<UTC ts>.tar.zst` with a `.sha256` sidecar. It then re-extracts the archive and checks it before counting the backup as done.
5. Applies retention, rsyncs to the off-host target if one is set, then writes `backups/last_success` (Unix epoch).

If any step fails, the script exits non-zero and leaves `last_success` unchanged. There is no alerting yet. A future metrics exporter can report backup age from `last_success`.

DB credentials come from the environment or from `.env` (`SURREAL_USER`/`SURREAL_PASS`, default `root/root`) and `backend/.env` (`SURREAL_NS`/`SURREAL_DB`). They are passed to `docker compose exec` as environment variables, never on the command line, and never logged.

| Variable | Default | Meaning |
|---|---|---|
| `BACKUP_DIR` | `backups` (repo-relative) | Local destination; created with mode 700 |
| `BACKUP_KEEP_DAILY` | `7` | Newest daily archives kept as-is |
| `BACKUP_KEEP_WEEKS` | `8` | Weekly archives kept |
| `BACKUP_RSYNC_TARGET` | unset (skip) | `user@host:/path` for the off-host copy. SSH keys and host config come from the operator's `~/.ssh`. Runs with `BatchMode=yes` |

**Retention.** The newest 7 dailies (`.tar.zst`) are kept unchanged. Older
archives are grouped by ISO week. The newest one in each week becomes that
week's weekly and is recompressed with `xz -9` (`.tar.xz`). All other archives
in that week are deleted. Only the newest 8 weeklies are kept, so the archives
reach back about 9 weeks. The rsync runs after pruning with `--delete`. That
deletion applies only to `alp-backup-*` files, so the remote mirrors local
retention and nothing else in the remote directory is touched.

**Nightly cron** (crontab of a user in the `docker` group, on the server):

```cron
30 2 * * * cd /path/to/adaptive_learning && BACKUP_RSYNC_TARGET=backup@nas.example:/srv/backups/adaptive_learning make backup >> /var/log/adaptive-backup.log 2>&1
```

### Restore drill (monthly, and after any change to these scripts)

```bash
make restore-drill                        # newest archive in backups/
make restore-drill BACKUP=backups/alp-backup-20261218T023000Z.tar.zst
```

The drill restores into a throwaway compose project (`alp-drill-<ts>`). That project has fresh volumes, its own container names and a temporary copy of the files, so it cannot touch production data. Only `surrealdb`, `redis` and `backend` are started, and no ports are published. The drill then checks:

1. The archive sidecar and every component checksum, before anything is touched.
2. `surreal import` into an empty database, then row counts per table against the manifest. A mismatch fails the drill unless the backup was flagged `counts_consistent: false`.
3. Every restored file against `files.sha256`.
4. Backend health: `/healthz`, the backend container can read the sample PDF, and `GET /chat-images/...` returns the sample image byte-for-byte.

The drill stack is torn down afterwards (`--keep` on `scripts/restore.sh` leaves it up for inspection). The drill uses the production `backend/.env`. Set `EMBEDDING_DIM` there, otherwise backend startup makes one embedding call to probe the dimension.

### Restore into production

`make restore` refuses to run if the target database already has tables or if `backend/storage` / `backend/uploads` are not empty. Make the stack clean first:

```bash
docker compose down                                          # stop everything
docker volume rm <project>_surreal_data <project>_redis_data # <project> = repo dir name unless COMPOSE_PROJECT_NAME is set
sudo mv backend/storage backend/storage.old-$(date +%F)      # keep the old files until the restore is verified
sudo mv backend/uploads backend/uploads.old-$(date +%F)
mkdir backend/storage backend/uploads
make restore BACKUP=backups/alp-backup-20261218T023000Z.tar.zst
```

On a replacement host, first check out the repo at the `git_sha` in the
manifest (or the image tag you deploy), put the saved `.env` files back, and
copy the archive and its `.sha256` sidecar from the off-host target.

The restore runs the same checks as the drill. It starts `surrealdb` and
`redis`, imports the database, checks row counts, extracts and checks the
files, starts the full stack, and then checks `/healthz`, the PDF and the chat
image. If the bind-mount directories are root-owned, the files are extracted
through a helper container.

**Schema version.** The backup records tables whose name contains
`migration` (see #120) in `manifest.json` under
`database.migration_tables`. The restore prints them. Deploy the code version
from the manifest's `git_sha` (or newer, if its migrations upgrade
cleanly), so the schema the backend expects matches the restored data.

### Destructive `make clean`

`make clean` runs `docker compose down -v`, which deletes the SurrealDB and
Redis volumes. It now prints what will be destroyed and refuses unless you pass
`CONFIRM=yes`. Run `make backup` first. `backend/storage`, `backend/uploads`
and `backups/` are never removed by it.

### Testing the scripts

`make test-backup` (also part of `make test` and CI) runs
`scripts/test_backup.sh`. It is offline and needs no Docker. It covers archive
creation, sidecar and component checksum verification (including corrupted and
tampered archives), file extraction, and retention pruning, using fake dated
archives.
