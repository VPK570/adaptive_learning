# shellcheck shell=bash
# Shared helpers for scripts/backup.sh, scripts/restore.sh and scripts/test_backup.sh.
# Source this file; do not run it.
#
# Archive layout (one file per backup):
#   alp-backup-<UTC ts>.tar.zst        daily archive (zstd -3)
#   alp-backup-<UTC ts>.tar.xz         weekly archive (recompressed with xz -9)
#   <archive>.sha256                   sidecar checksum, `sha256sum -c` format
# Each archive holds one directory alp-backup-<ts>/ with:
#   manifest.json   versions, git sha, per-table row counts, file stats, samples
#   db.surql        `surreal export` of the app namespace/database
#   files.tar       backend/storage (PDFs) + backend/uploads (chat images)
#   files.sha256    sha256 of every file inside files.tar
#   SHA256SUMS      sha256 of the four files above

BACKUP_PREFIX="alp-backup"
# shellcheck disable=SC2034 # used by backup.sh/restore.sh
BACKUP_FORMAT_VERSION=1
BACKUP_NAME_RE='^alp-backup-[0-9]{8}T[0-9]{6}Z\.tar\.(zst|xz)$'
# Small helper image used only when host files are not readable/writable
# by the current user (bind-mounted dirs can be root-owned, see #12/#124).
BACKUP_HELPER_IMAGE="${BACKUP_HELPER_IMAGE:-alpine:3.20}"

log()  { printf '%s [%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${LOG_TAG:-backup}" "$*" >&2; }
warn() { log "WARN: $*"; }
die()  { log "ERROR: $*"; exit 1; }

require_cmds() {
  local c
  for c in "$@"; do
    command -v "$c" >/dev/null 2>&1 || die "required command not found: $c"
  done
}

# read_env_key FILE KEY: print the value of the last KEY=... line, quotes stripped.
# Prints nothing if the file or key is missing. The file is never sourced.
read_env_key() {
  local file=$1 key=$2 line
  [[ -f $file ]] || return 0
  line=$(grep -E "^[[:space:]]*(export[[:space:]]+)?${key}=" "$file" | tail -n1) || return 0
  line=${line#*=}
  line=${line%$'\r'}
  # Like docker compose and python-dotenv: quotes protect a '#', otherwise " #" starts a comment.
  if [[ $line =~ ^\"([^\"]*)\"[[:space:]]*(#.*)?$ || $line =~ ^\'([^\']*)\'[[:space:]]*(#.*)?$ ]]; then
    line=${BASH_REMATCH[1]}
  else
    line=${line%%[[:space:]]#*}
    line=${line%"${line##*[![:space:]]}"}
  fi
  printf '%s' "$line"
}

# Resolve DB connection settings without putting secrets in argv.
# Precedence: process env > env files > compose/app defaults.
#   SURREAL_USER/SURREAL_PASS: the server is started by compose from the root
#   .env (or shell env), defaulting to root/root.
#   SURREAL_NS/SURREAL_DB: what the backend uses (backend/.env).
resolve_db_settings() {
  local root=$1
  SURREAL_USER=${SURREAL_USER:-$(read_env_key "$root/.env" SURREAL_USER)}
  SURREAL_USER=${SURREAL_USER:-root}
  SURREAL_PASS=${SURREAL_PASS:-$(read_env_key "$root/.env" SURREAL_PASS)}
  SURREAL_PASS=${SURREAL_PASS:-root}
  SURREAL_NS=${SURREAL_NS:-$(read_env_key "$root/backend/.env" SURREAL_NS)}
  SURREAL_NS=${SURREAL_NS:-adaptive_learning}
  SURREAL_DB=${SURREAL_DB:-$(read_env_key "$root/backend/.env" SURREAL_DB)}
  SURREAL_DB=${SURREAL_DB:-learning_platform}
  export SURREAL_USER SURREAL_PASS SURREAL_NS SURREAL_DB
}

# Row count per table of the app database, as one SurrealQL statement.
# shellcheck disable=SC2016 # $n is SurrealQL, not shell
COUNT_QUERY='RETURN object::from_entries(object::keys((INFO FOR DB).tables).map(|$n| [$n, (SELECT count() FROM type::table($n) GROUP ALL)[0].count ?? 0]));'

# Requires the caller to define surreal_exec (runs /surreal in the db container).
# Prints canonical JSON {"table": rows, ...} for the app database.
db_counts() {
  local raw
  raw=$(printf '%s\n' "$COUNT_QUERY" | surreal_exec sql --endpoint http://localhost:8000 \
        --ns "$SURREAL_NS" --db "$SURREAL_DB" --hide-welcome --json) \
    || { log "ERROR: row-count query failed"; return 1; }
  python3 -c '
import json, sys
raw = sys.stdin.read().strip()
data = json.loads(raw)
counts = data[0] if isinstance(data, list) and data else None
if not isinstance(counts, dict) or not all(isinstance(v, int) for v in counts.values()):
    sys.exit("unexpected count result: " + raw[:200])
print(json.dumps(counts, sort_keys=True, separators=(",", ":")))
' <<< "$raw"
}

# ── Naming / dates ────────────────────────────────────────────────────────────

is_backup_name() { [[ $1 =~ $BACKUP_NAME_RE ]]; }
is_daily()       { [[ $1 == *.tar.zst ]]; }
backup_ts_of()   { local n=${1#"$BACKUP_PREFIX"-}; printf '%s' "${n%%.*}"; }

# 20261218T030000Z -> 2026-W51 (ISO week, GNU date)
iso_week_of() {
  local ts=$1
  date -u -d "${ts:0:4}-${ts:4:2}-${ts:6:2}" +%G-W%V
}

# list_backups DIR [daily|weekly|all]: backup basenames, newest first.
list_backups() {
  local dir=$1 kind=${2:-all} f name
  [[ -d $dir ]] || return 0
  for f in "$dir"/"$BACKUP_PREFIX"-*; do
    [[ -f $f ]] || continue
    name=${f##*/}
    is_backup_name "$name" || continue
    case $kind in
      daily)  is_daily "$name" || continue ;;
      weekly) is_daily "$name" && continue ;;
    esac
    printf '%s %s\n' "$(backup_ts_of "$name")" "$name"
  done | sort -r -k1,1 -k2,2 | cut -d' ' -f2
}

# ── Checksums / archives ──────────────────────────────────────────────────────

write_sidecar() {
  local archive=$1
  (cd "$(dirname "$archive")" && sha256sum "$(basename "$archive")") > "$archive.sha256.tmp"
  mv -f "$archive.sha256.tmp" "$archive.sha256"
}

verify_sidecar() {
  local archive=$1
  [[ -f $archive.sha256 ]] || { log "ERROR: missing checksum file $archive.sha256"; return 1; }
  (cd "$(dirname "$archive")" && sha256sum --quiet -c "$(basename "$archive").sha256") \
    || { log "ERROR: checksum mismatch for $archive"; return 1; }
}

decompress_cmd() {
  case $1 in
    *.tar.zst) echo "zstd -dc -q" ;;
    *.tar.xz)  echo "xz -dc" ;;
    *) return 1 ;;
  esac
}

# pack_stage STAGE_DIR OUT_ARCHIVE: tar+zstd the stage dir, write sidecar.
# Written to a .partial file first so a crash never leaves a "valid-looking" archive.
pack_stage() {
  local stage=$1 out=$2
  local partial="$out.partial"
  tar -C "$(dirname "$stage")" -cf - "$(basename "$stage")" | zstd -q -T0 -3 -o "$partial" \
    || { rm -f "$partial"; log "ERROR: failed to write $partial"; return 1; }
  zstd -q -t "$partial" || { rm -f "$partial"; log "ERROR: zstd integrity test failed"; return 1; }
  mv -f "$partial" "$out"
  write_sidecar "$out"
}

# verify_archive ARCHIVE DEST: check sidecar, extract into DEST, check SHA256SUMS.
# Prints the extracted stage directory on success.
verify_archive() {
  local archive=$1 dest=$2 name stage dc
  name=$(basename "$archive")
  is_backup_name "$name" || { log "ERROR: not a backup archive name: $name"; return 1; }
  verify_sidecar "$archive" || return 1
  dc=$(decompress_cmd "$name")
  mkdir -p "$dest"
  # shellcheck disable=SC2086 # dc is a fixed command + flags
  $dc "$archive" | tar -C "$dest" -xf - || { log "ERROR: failed to extract $archive"; return 1; }
  stage="$dest/$BACKUP_PREFIX-$(backup_ts_of "$name")"
  [[ -f $stage/SHA256SUMS ]] || { log "ERROR: SHA256SUMS missing in $name"; return 1; }
  local f
  for f in manifest.json db.surql files.tar files.sha256; do
    grep -qE "  $f\$" "$stage/SHA256SUMS" || { log "ERROR: $f not listed in SHA256SUMS"; return 1; }
  done
  (cd "$stage" && sha256sum --quiet -c SHA256SUMS) \
    || { log "ERROR: component checksum mismatch in $name"; return 1; }
  printf '%s\n' "$stage"
}

# ── Files (backend/storage + backend/uploads) ─────────────────────────────────

# all_readable DIR...: true if every file/dir below is readable by us.
all_readable() {
  local d bad
  for d in "$@"; do
    bad=$(find "$d" \( ! -readable -o \( -type d ! -executable \) \) -print -quit 2>/dev/null) || return 1
    [[ -z $bad ]] || return 1
  done
}

# run_in_files_env BACKEND_DIR CMD...: run CMD with cwd=BACKEND_DIR, where
# storage/ and uploads/ live. Falls back to a throwaway container with the two
# dirs mounted read-only when they are not readable by the current user.
run_in_files_env() {
  local bdir=$1; shift
  if all_readable "$bdir/storage" "$bdir/uploads"; then
    (cd "$bdir" && "$@")
  else
    log "storage/uploads not fully readable by $(id -un); reading them via $BACKUP_HELPER_IMAGE"
    docker run --rm -i --network none \
      -v "$bdir/storage:/b/storage:ro" -v "$bdir/uploads:/b/uploads:ro" \
      -w /b "$BACKUP_HELPER_IMAGE" "$@"
  fi
}

# hash_tar_members TARBALL: `sha256sum` lines for every regular file in the tarball, sorted by path.
hash_tar_members() {
  python3 - "$1" <<'PY'
import hashlib, os, sys, tarfile

digests = {}
with tarfile.open(sys.argv[1], "r|") as tar:
    for member in tar:
        if member.islnk():
            digests[member.name] = digests[member.linkname]
        elif member.isreg():
            h, fh = hashlib.sha256(), tar.extractfile(member)
            while chunk := fh.read(1 << 20):
                h.update(chunk)
            digests[member.name] = h.hexdigest()
for name in sorted(digests, key=os.fsencode):
    # sha256sum marks a line whose name needed escaping with a leading backslash.
    escaped = name.replace("\\", "\\\\").replace("\n", "\\n")
    line = f"{'' if escaped == name else chr(92)}{digests[name]}  {escaped}\n"
    sys.stdout.buffer.write(os.fsencode(line))
PY
}

# archive_files BACKEND_DIR STAGE: write STAGE/files.tar and STAGE/files.sha256.
archive_files() {
  local bdir=$1 stage=$2 d
  for d in storage uploads; do
    [[ -d $bdir/$d ]] || { log "ERROR: $bdir/$d does not exist (wrong repo root?)"; return 1; }
  done
  local rc=0
  run_in_files_env "$bdir" tar -cf - storage uploads > "$stage/files.tar" || rc=$?
  # GNU tar exits 1 when a file changed or vanished while it was read. The archive is complete
  # otherwise, and uploads don't stop for the backup. (In the helper container 1 is a real error.)
  if ((rc == 1)) && all_readable "$bdir/storage" "$bdir/uploads"; then
    warn "files changed while they were being archived"
  elif ((rc != 0)); then
    log "ERROR: tar of storage/uploads failed"
    return 1
  fi
  # Hash what is in the tarball, not the live directories: a file uploaded in between would be
  # listed but missing from the archive, and the restore would then fail its check.
  hash_tar_members "$stage/files.tar" > "$stage/files.sha256" \
    || { log "ERROR: hashing storage/uploads failed"; return 1; }
}

# extract_files FILES_TAR BACKEND_DIR: extract storage/ + uploads/ into BACKEND_DIR.
extract_files() {
  local tarball=$1 bdir=$2
  mkdir -p "$bdir/storage" "$bdir/uploads" 2>/dev/null || true
  if [[ -w $bdir/storage && -w $bdir/uploads ]]; then
    tar -C "$bdir" -xf "$tarball"
  else
    log "storage/uploads not writable by $(id -un); extracting via $BACKUP_HELPER_IMAGE"
    docker run --rm -i --network none \
      -v "$bdir/storage:/b/storage" -v "$bdir/uploads:/b/uploads" \
      -w /b "$BACKUP_HELPER_IMAGE" tar -xf - < "$tarball"
  fi
}

# ── Retention ─────────────────────────────────────────────────────────────────
# Policy: keep the newest KEEP_DAILY daily archives untouched. Older archives
# (dailies and existing weeklies) are grouped by ISO week; the newest one in each
# week survives as that week's weekly (recompressed to .tar.xz if it is still a
# daily), everything else is deleted. Only the newest KEEP_WEEKS weeks are kept.
#
# plan_retention DIR KEEP_DAILY KEEP_WEEKS prints one action per archive:
#   KEEP <name> | WEEKLY <name> (recompress daily -> weekly) | DELETE <name>
plan_retention() {
  local dir=$1 keep_daily=$2 keep_weeks=$3
  local -a dailies weeklies candidates=() weeks
  local -A week_best=() week_kept=()
  local i name ts wk best
  mapfile -t dailies < <(list_backups "$dir" daily)
  mapfile -t weeklies < <(list_backups "$dir" weekly)

  # Existing weeklies first so that, on a timestamp tie, the weekly wins.
  candidates+=("${weeklies[@]}")
  for i in "${!dailies[@]}"; do
    if (( i < keep_daily )); then
      echo "KEEP ${dailies[i]}"
    else
      candidates+=("${dailies[i]}")
    fi
  done

  for name in "${candidates[@]}"; do
    ts=$(backup_ts_of "$name"); wk=$(iso_week_of "$ts")
    best=${week_best[$wk]:-}
    if [[ -z $best || $ts > $(backup_ts_of "$best") ]]; then
      week_best[$wk]=$name
    fi
  done

  mapfile -t weeks < <(for wk in "${!week_best[@]}"; do echo "$wk"; done | sort -r)
  for i in "${!weeks[@]}"; do
    (( i < keep_weeks )) && week_kept[${weeks[i]}]=1
  done

  for name in "${candidates[@]}"; do
    wk=$(iso_week_of "$(backup_ts_of "$name")")
    if [[ -n ${week_kept[$wk]:-} && ${week_best[$wk]} == "$name" ]]; then
      if is_daily "$name"; then echo "WEEKLY $name"; else echo "KEEP $name"; fi
    else
      echo "DELETE $name"
    fi
  done
}

# recompress_weekly DIR NAME: daily .tar.zst -> weekly .tar.xz (xz -9), verified.
recompress_weekly() {
  local dir=$1 name=$2
  local src="$dir/$name" out="$dir/${name%.tar.zst}.tar.xz"
  verify_sidecar "$src" || return 1
  zstd -dc -q "$src" | xz -9 -T0 -c > "$out.partial" \
    || { rm -f "$out.partial"; log "ERROR: recompress of $name failed"; return 1; }
  xz -t "$out.partial" || { rm -f "$out.partial"; log "ERROR: xz integrity test failed"; return 1; }
  mv -f "$out.partial" "$out"
  write_sidecar "$out"
  rm -f "$src" "$src.sha256"
}

# apply_retention DIR KEEP_DAILY KEEP_WEEKS
# An archive that can't be recompressed (for example, a corrupt one) doesn't stop the rest, but
# the other archives of its week are kept, and the function returns 1 at the end.
apply_retention() {
  local dir=$1 keep_daily=$2 keep_weeks=$3 action name plan rc=0
  local -A failed_week=()
  plan=$(plan_retention "$dir" "$keep_daily" "$keep_weeks") || return 1
  while read -r action name; do
    [[ ${action:-} == WEEKLY ]] || continue
    log "retention: consolidating $name into weekly ${name%.tar.zst}.tar.xz"
    if ! recompress_weekly "$dir" "$name"; then
      log "ERROR: retention: could not consolidate $name; keeping every archive of its week"
      failed_week[$(iso_week_of "$(backup_ts_of "$name")")]=1
      rc=1
    fi
  done <<< "$plan"
  while read -r action name; do
    [[ ${action:-} == DELETE ]] || continue
    [[ -z ${failed_week[$(iso_week_of "$(backup_ts_of "$name")")]:-} ]] || continue
    log "retention: deleting $name"
    rm -f "${dir:?}/$name" "${dir:?}/$name.sha256" || rc=1
  done <<< "$plan"
  return "$rc"
}
