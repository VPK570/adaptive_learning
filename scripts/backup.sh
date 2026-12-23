#!/usr/bin/env bash
# Nightly backup: SurrealDB export + backend/storage (PDFs) + backend/uploads
# (chat images) -> one checksummed archive in $BACKUP_DIR, retention, optional
# off-host rsync. See docs/HOSTING.md "Backups and restore".
#
# Env:
#   BACKUP_DIR            local destination (default: <repo>/backups)
#   BACKUP_KEEP_DAILY     newest dailies kept as-is (default 7)
#   BACKUP_KEEP_WEEKS     weekly archives kept (default 8)
#   BACKUP_RSYNC_TARGET   user@host:/path for an off-host copy (skipped if unset).
#                         SSH keys/host config come from the operator's ~/.ssh.
#   BACKUP_RSYNC_MAX_DELETE  most files one run may delete off-host (default 10).
#   SURREAL_USER/SURREAL_PASS/SURREAL_NS/SURREAL_DB  override DB settings
#                         (otherwise read from .env / backend/.env, never argv).
#   COMPOSE_PROJECT_NAME  standard compose variable, if the stack uses one.
#
# Excluded on purpose: backend/.env and other secrets (back them up separately,
# e.g. in a password manager), Redis (broker/result state only; rebuildable).
# Exit status is non-zero if any component fails; last_success is only
# written when everything, including the rsync copy, succeeded.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/backup_lib.sh
source "$ROOT/scripts/backup_lib.sh"
LOG_TAG=backup

BACKUP_DIR=${BACKUP_DIR:-backups}
[[ $BACKUP_DIR == /* ]] || BACKUP_DIR="$ROOT/$BACKUP_DIR"
KEEP_DAILY=${BACKUP_KEEP_DAILY:-7}
KEEP_WEEKS=${BACKUP_KEEP_WEEKS:-8}
[[ $KEEP_DAILY =~ ^[1-9][0-9]*$ ]] || die "BACKUP_KEEP_DAILY must be a positive integer"
[[ $KEEP_WEEKS =~ ^[0-9]+$ ]] || die "BACKUP_KEEP_WEEKS must be a non-negative integer"
RSYNC_MAX_DELETE=${BACKUP_RSYNC_MAX_DELETE:-10}
[[ $RSYNC_MAX_DELETE =~ ^[0-9]+$ ]] || die "BACKUP_RSYNC_MAX_DELETE must be a non-negative integer"
WORK=""
cleanup() { [[ -z $WORK ]] || rm -rf "$WORK"; }

compose() { (cd "$ROOT" && docker compose "$@"); }

# Password travels via the exec environment (-e NAME, value from our env),
# never as a CLI argument.
surreal_exec() {
  compose exec -T -e SURREAL_USER -e SURREAL_PASS surrealdb /surreal "$@"
}

export_db() {
  local out=$1
  surreal_exec export --log error --endpoint http://localhost:8000 \
    --ns "$SURREAL_NS" --db "$SURREAL_DB" - > "$out" \
    || { log "ERROR: surreal export failed"; return 1; }
  grep -q '^OPTION IMPORT;' "$out" || { log "ERROR: export does not look like a SurrealQL dump"; return 1; }
}

write_manifest() {
  local stage=$1 counts=$2 consistent=$3
  local git_sha surreal_ver backend_img="unknown" cid
  git_sha=$(git -C "$ROOT" rev-parse HEAD 2>/dev/null || echo unknown)
  surreal_ver=$(surreal_exec version 2>/dev/null | head -n1 || echo unknown)
  cid=$(compose ps -q backend 2>/dev/null | head -n1 || true)
  if [[ -n $cid ]]; then
    backend_img=$(docker inspect -f '{{.Config.Image}} ({{.Image}})' "$cid" 2>/dev/null || echo unknown)
  fi
  STAGE="$stage" COUNTS="$counts" CONSISTENT="$consistent" GIT_SHA="$git_sha" \
  SURREAL_VER="$surreal_ver" BACKEND_IMG="$backend_img" FORMAT="$BACKUP_FORMAT_VERSION" \
  NAME="$(basename "$stage")" PROJECT="${COMPOSE_PROJECT_NAME:-}" \
  python3 - <<'PY'
import json, os, re
from datetime import datetime, timezone

stage = os.environ["STAGE"]
files = []
with open(os.path.join(stage, "files.sha256"), encoding="utf-8", errors="surrogateescape") as fh:
    for line in fh:
        digest, path = line.rstrip("\n").split("  ", 1)
        files.append((path, digest))

def stats(prefix):
    sel = [p for p, _ in files if p.startswith(prefix + "/")]
    return {"files": len(sel)}

def sample(pattern):
    for path, digest in files:
        if re.fullmatch(pattern, path):
            return {"path": path, "sha256": digest}
    return None

counts = json.loads(os.environ["COUNTS"])
manifest = {
    "format_version": int(os.environ["FORMAT"]),
    "name": os.environ["NAME"],
    "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "git_sha": os.environ["GIT_SHA"],
    "compose_project": os.environ["PROJECT"] or None,
    "versions": {
        "surrealdb": os.environ["SURREAL_VER"],
        "backend_image": os.environ["BACKEND_IMG"],
    },
    "database": {
        "namespace": os.environ["SURREAL_NS"],
        "database": os.environ["SURREAL_DB"],
        "row_counts": counts,
        # false = rows changed while exporting; restore treats count diffs as warnings
        "counts_consistent": os.environ["CONSISTENT"] == "true",
        # tables whose name mentions "migration" (schema version bookkeeping, #120)
        "migration_tables": {t: n for t, n in counts.items() if "migration" in t.lower()},
    },
    "files": {
        "storage": stats("storage"),
        "uploads": stats("uploads"),
        "sample_pdf": sample(r"storage/pdfs/[^/]+/[^/]+\.pdf"),
        "sample_chat_image": sample(r"uploads/chat/[^/]+/[^/]+\.(jpg|png)"),
    },
    "excluded": {
        "backend/.env": "secrets; back up separately (password manager / sealed copy)",
        "redis": "broker/result state only; rebuilt empty, in-flight ingestion jobs must be re-uploaded",
    },
}
with open(os.path.join(stage, "manifest.json"), "w") as fh:
    json.dump(manifest, fh, indent=2, sort_keys=True)
    fh.write("\n")
PY
}

rsync_offhost() {
  local target=$1 plan deletions rc=0
  log "rsync: copying $BACKUP_DIR -> $target"
  # Only archives and their sidecars are synced; --delete applies to
  # those names only (excluded files on the receiver are left alone), so the
  # remote mirrors local retention without touching anything else there.
  local -a args=(-a --partial-dir=.rsync-partial -e "ssh -o BatchMode=yes"
    --include="$BACKUP_PREFIX-*.tar.zst" --include="$BACKUP_PREFIX-*.tar.xz"
    --include="$BACKUP_PREFIX-*.sha256" --exclude='*')
  # An empty BACKUP_DIR (an unmounted disk, a new checkout) must not wipe the off-host history.
  # Retention removes a few files a night; if there is more to delete, copy only and fail.
  plan=$(rsync --dry-run --itemize-changes --delete "${args[@]}" "$BACKUP_DIR/" "$target/") \
    || { log "ERROR: rsync to off-host target failed"; return 1; }
  deletions=$(grep -c '^\*deleting' <<< "$plan" || true)
  if ((deletions > RSYNC_MAX_DELETE)); then
    log "ERROR: rsync would delete $deletions off-host files (limit $RSYNC_MAX_DELETE); copying without deleting." \
        "If $BACKUP_DIR is right, run once with BACKUP_RSYNC_MAX_DELETE=$deletions"
    rc=1
  else
    args+=(--delete)
  fi
  rsync "${args[@]}" "$BACKUP_DIR/" "$target/" \
    || { log "ERROR: rsync to off-host target failed"; return 1; }
  return "$rc"
}

main() {
  require_cmds docker tar zstd xz sha256sum python3 flock find
  [[ -z ${BACKUP_RSYNC_TARGET:-} ]] || require_cmds rsync ssh
  resolve_db_settings "$ROOT"

  umask 077
  mkdir -p "$BACKUP_DIR"
  exec 9>"$BACKUP_DIR/.lock"
  flock -n 9 || die "another backup is already running (lock: $BACKUP_DIR/.lock)"

  [[ -n $(compose ps --status running -q surrealdb 2>/dev/null) ]] \
    || die "surrealdb service is not running; start the stack first (docker compose up -d surrealdb)"

  # Left behind by a run that was killed (we hold the lock, so none is active).
  find "$BACKUP_DIR" -maxdepth 1 \( -name '.work-*' -o -name "$BACKUP_PREFIX-*.partial" \) -exec rm -rf {} +

  local ts name work stage archive
  ts=$(date -u +%Y%m%dT%H%M%SZ)
  name="$BACKUP_PREFIX-$ts"
  work=$(mktemp -d "$BACKUP_DIR/.work-$ts.XXXXXX")
  WORK=$work
  trap cleanup EXIT
  stage="$work/$name"
  mkdir -p "$stage"
  archive="$BACKUP_DIR/$name.tar.zst"
  log "starting backup $name (ns=$SURREAL_NS db=$SURREAL_DB) -> $BACKUP_DIR"

  # 1. Database. Logical export through the running server (never copy live
  #    SurrealKV files). Counts are taken before and after; if rows changed
  #    mid-export, retry once, then record counts_consistent=false.
  local before after consistent=false attempt
  for attempt in 1 2; do
    before=$(db_counts)
    export_db "$stage/db.surql"
    after=$(db_counts)
    if [[ $before == "$after" ]]; then consistent=true; break; fi
    warn "rows changed during export (attempt $attempt)"
  done
  log "db: exported $(wc -c < "$stage/db.surql") bytes, tables=$(python3 -c 'import json,sys;print(len(json.loads(sys.argv[1])))' "$after")"

  # 2. Files.
  archive_files "$ROOT/backend" "$stage"
  log "files: $(wc -l < "$stage/files.sha256") files, $(wc -c < "$stage/files.tar") bytes"

  # 3. Manifest + component checksums.
  write_manifest "$stage" "$after" "$consistent"
  (cd "$stage" && sha256sum manifest.json db.surql files.tar files.sha256 > SHA256SUMS)

  # 4. Pack, then prove the archive we just wrote is readable and intact.
  pack_stage "$stage" "$archive"
  verify_archive "$archive" "$work/verify" > /dev/null || die "verification of new archive failed"
  rm -rf "$stage" "$work/verify"
  log "archive: $archive ($(du -h "$archive" | cut -f1)) verified"

  # 5. Retention (local), then mirror to the off-host target.
  #    A retention problem must not hold back tonight's off-host copy, so it is reported after it.
  local retention_ok=true
  apply_retention "$BACKUP_DIR" "$KEEP_DAILY" "$KEEP_WEEKS" || retention_ok=false

  if [[ -n ${BACKUP_RSYNC_TARGET:-} ]]; then
    rsync_offhost "$BACKUP_RSYNC_TARGET" || die "off-host copy failed; local archive kept, last_success not updated"
  else
    log "rsync: BACKUP_RSYNC_TARGET not set, skipping off-host copy"
  fi
  $retention_ok || die "retention failed (see above); the new archive is fine, last_success not updated"
  # Unix epoch of the last fully successful run, for a future metrics exporter.
  date -u +%s > "$BACKUP_DIR/last_success.tmp"
  mv -f "$BACKUP_DIR/last_success.tmp" "$BACKUP_DIR/last_success"
  log "backup OK: $name"
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
  main "$@"
fi
