#!/usr/bin/env bash
# Offline tests for scripts/backup_lib.sh: archive creation, checksum
# verification (incl. tamper detection), file extraction and retention pruning
# with fake dated archives. Needs bash, tar, zstd, xz, sha256sum, GNU date.
# No Docker, database or network. Run: scripts/test_backup.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/backup_lib.sh
source "$ROOT/scripts/backup_lib.sh"
LOG_TAG="test"

T=$(mktemp -d "${TMPDIR:-/tmp}/alp-backup-test.XXXXXX")
trap 'rm -rf "$T"' EXIT
PASS=0 FAIL=0
ok()   { PASS=$((PASS + 1)); echo "ok   - $*"; }
bad()  { FAIL=$((FAIL + 1)); echo "FAIL - $*"; }
check() { local desc=$1; shift; if "$@"; then ok "$desc"; else bad "$desc"; fi; }
check_fails() { local desc=$1; shift; if "$@" 2>/dev/null; then bad "$desc"; else ok "$desc"; fi; }

# ── read_env_key ──────────────────────────────────────────────────────────────
cat > "$T/env" <<'EOF'
# comment
SURREAL_PASS=first
export SURREAL_NS="quoted ns"
SURREAL_PASS='s3cr=t'
SURREAL_USER=admin   # the owner
SURREAL_DB="a # b"  # quoted
EOF
check "read_env_key: last value wins, quotes stripped" test "$(read_env_key "$T/env" SURREAL_PASS)" = "s3cr=t"
check "read_env_key: export prefix" test "$(read_env_key "$T/env" SURREAL_NS)" = "quoted ns"
check "read_env_key: trailing comment stripped" test "$(read_env_key "$T/env" SURREAL_USER)" = "admin"
check "read_env_key: '#' inside quotes kept" test "$(read_env_key "$T/env" SURREAL_DB)" = "a # b"
check "read_env_key: missing key is empty" test -z "$(read_env_key "$T/env" NOPE)"
check "read_env_key: missing file is empty" test -z "$(read_env_key "$T/nope" NOPE)"

# ── archive creation + verification ───────────────────────────────────────────
B="$T/repo/backend"
mkdir -p "$B/storage/pdfs/CS101" "$B/uploads/chat/sess 1"
printf '%%PDF-1.4 fake\n' > "$B/storage/pdfs/CS101/doc.pdf"
printf '\x89PNG fake' > "$B/uploads/chat/sess 1/img.png"
stage="$T/work/$BACKUP_PREFIX-20261218T030000Z"
mkdir -p "$stage"
archive_files "$B" "$stage"
check "files.tar lists storage and uploads" bash -c "tar -tf '$stage/files.tar' | grep -q 'storage/pdfs/CS101/doc.pdf' && tar -tf '$stage/files.tar' | grep -q 'uploads/chat/sess 1/img.png'"
check "files.sha256 has one line per file" test "$(wc -l < "$stage/files.sha256")" -eq 2
# An upload that lands after the tar was written must not be listed: the restore would miss it.
mkdir -p "$T/late/bin" "$T/late/stage"
cp -r "$B" "$T/late/backend"
ln "$T/late/backend/storage/pdfs/CS101/doc.pdf" "$T/late/backend/storage/pdfs/CS101/hardlink.pdf"
printf 'x' > "$T/late/backend/storage/pdfs/CS101/back\\slash.pdf"
cat > "$T/late/bin/tar" <<EOF
#!/usr/bin/env bash
"$(command -v tar)" "\$@"; rc=\$?
echo late > "$T/late/backend/storage/pdfs/CS101/late.pdf"
exit \$rc
EOF
chmod +x "$T/late/bin/tar"
(PATH="$T/late/bin:$PATH" archive_files "$T/late/backend" "$T/late/stage")
check "files.sha256 lists what is in the tar, not later uploads" \
  bash -c "test -e '$T/late/backend/storage/pdfs/CS101/late.pdf' && ! grep -q late.pdf '$T/late/stage/files.sha256'"
mkdir "$T/late/out" && tar -C "$T/late/out" -xf "$T/late/stage/files.tar"
check "sha256sum accepts files.sha256 (hard links, backslashes)" \
  bash -c "cd '$T/late/out' && sha256sum --quiet -c '$T/late/stage/files.sha256' && test \$(wc -l < '$T/late/stage/files.sha256') -eq 4"

printf 'OPTION IMPORT;\n' > "$stage/db.surql"
echo '{"format_version": 1}' > "$stage/manifest.json"
(cd "$stage" && sha256sum manifest.json db.surql files.tar files.sha256 > SHA256SUMS)
mkdir -p "$T/backups"
A="$T/backups/$BACKUP_PREFIX-20261218T030000Z.tar.zst"
pack_stage "$stage" "$A"
check "archive and sidecar written" test -s "$A" -a -s "$A.sha256"
check "no .partial left behind" test ! -e "$A.partial"
out=$(verify_archive "$A" "$T/v1")
check "verify_archive passes on a good archive" test -f "$out/db.surql"

mkdir -p "$T/restore/backend"
extract_files "$out/files.tar" "$T/restore/backend"
check "extracted files match files.sha256" bash -c "cd '$T/restore/backend' && sha256sum --quiet -c '$out/files.sha256'"

C="$T/backups/$BACKUP_PREFIX-20261217T030000Z.tar.zst"
cp "$A" "$C"; write_sidecar "$C"
printf 'X' | dd of="$C" bs=1 seek=100 conv=notrunc status=none
check_fails "verify_archive rejects a corrupted archive" verify_archive "$C" "$T/v2"
rm -f "$C.sha256"
check_fails "verify_archive rejects a missing sidecar" verify_archive "$C" "$T/v3"
rm -f "$C"

# Tampered component inside an otherwise self-consistent archive.
echo "tampered" >> "$stage/db.surql"
pack_stage "$stage" "$C"
check_fails "verify_archive rejects a component that fails SHA256SUMS" verify_archive "$C" "$T/v4"
rm -f "$C" "$C.sha256" "$A" "$A.sha256"

# ── retention ─────────────────────────────────────────────────────────────────
# Real (tiny) archives so WEEKLY recompression is exercised end to end.
R="$T/ret"; mkdir -p "$R"
tiny="$T/tiny/$BACKUP_PREFIX-x"; mkdir -p "$tiny"; echo hi > "$tiny/f"
make_daily() {  # make_daily YYYY-MM-DD
  local ts; ts="$(date -u -d "$1" +%Y%m%d)T030000Z"
  tar -C "$(dirname "$tiny")" -cf - "$(basename "$tiny")" | zstd -q -o "$R/$BACKUP_PREFIX-$ts.tar.zst"
  write_sidecar "$R/$BACKUP_PREFIX-$ts.tar.zst"
}
make_weekly() {  # make_weekly YYYY-MM-DD
  local ts; ts="$(date -u -d "$1" +%Y%m%d)T030000Z"
  tar -C "$(dirname "$tiny")" -cf - "$(basename "$tiny")" | xz -c > "$R/$BACKUP_PREFIX-$ts.tar.xz"
  write_sidecar "$R/$BACKUP_PREFIX-$ts.tar.xz"
}
# Dailies 2026-11-23 .. 2026-12-18 (26 days), plus two older weeklies:
# one in 2026-W47 (survives as-is) and one in 2026-W40 (beyond KEEP_WEEKS).
d=2026-11-23
while [[ $d < 2026-12-19 ]]; do make_daily "$d"; d=$(date -u -d "$d + 1 day" +%F); done
make_weekly 2026-11-20
make_weekly 2026-10-02
# Also an older weekly in 2026-W50 that a newer daily of the same week must replace.
make_weekly 2026-12-07
: > "$R/unrelated-file.txt"
touch "$R/$BACKUP_PREFIX-garbage.tar.zst"

# KEEP_DAILY=7 keeps Dec 12..18. Candidates: Nov 23..Dec 11 + weeklies.
# Newest per ISO week: W50 Fri Dec 11, W49 Sun Dec 6, W48 Sun Nov 29,
# W47 weekly Nov 20, W40 weekly Oct 2. KEEP_WEEKS=4 drops W40.
apply_retention "$R" 7 4 2>/dev/null
expected="alp-backup-20261120T030000Z.tar.xz
alp-backup-20261129T030000Z.tar.xz
alp-backup-20261206T030000Z.tar.xz
alp-backup-20261211T030000Z.tar.xz
alp-backup-20261212T030000Z.tar.zst
alp-backup-20261213T030000Z.tar.zst
alp-backup-20261214T030000Z.tar.zst
alp-backup-20261215T030000Z.tar.zst
alp-backup-20261216T030000Z.tar.zst
alp-backup-20261217T030000Z.tar.zst
alp-backup-20261218T030000Z.tar.zst"
actual=$(list_backups "$R" all | sort)
if [[ $actual == "$expected" ]]; then ok "retention keeps 7 dailies + 4 newest weeklies"
else bad "retention result"; diff <(echo "$expected") <(echo "$actual") || true; fi
all_sidecars_ok() { local f; for f in $(list_backups "$R" all); do verify_sidecar "$R/$f" || return 1; done; }
check "every kept archive has a valid sidecar" all_sidecars_ok
check "recompressed weekly is a valid xz tar" bash -c "xz -dc '$R/alp-backup-20261211T030000Z.tar.xz' | tar -tf - | grep -q 'alp-backup-x/f'"
check "orphan sidecars removed" test "$(find "$R" -name '*.sha256' | wc -l)" -eq 11
check "non-backup files untouched" test -e "$R/unrelated-file.txt" -a -e "$R/$BACKUP_PREFIX-garbage.tar.zst"
check "retention is idempotent" test -z "$(plan_retention "$R" 7 4 | grep -v '^KEEP ')"

# Next night: Dec 19 (Sat, W51) arrives; Dec 12 (Sat, W50) leaves the daily
# window and, being newer than the W50 weekly (Dec 11), replaces it.
make_daily 2026-12-19
apply_retention "$R" 7 4 2>/dev/null
check "newer daily supersedes same-week weekly" \
  bash -c "test -e '$R/alp-backup-20261212T030000Z.tar.xz' && test ! -e '$R/alp-backup-20261211T030000Z.tar.xz' && test ! -e '$R/alp-backup-20261212T030000Z.tar.zst'"
check "still 7 dailies" test "$(list_backups "$R" daily | wc -l)" -eq 7
check "still 4 weeklies" test "$(list_backups "$R" weekly | wc -l)" -eq 4

# A corrupt archive must not stop retention, nor cost the good archives of its week.
make_daily 2026-12-20
broken="$R/alp-backup-20261213T030000Z.tar.zst"   # Sun of W50, about to become that week's weekly
printf 'X' | dd of="$broken" bs=1 seek=10 conv=notrunc status=none
check_fails "retention reports an archive it cannot consolidate" apply_retention "$R" 7 4
check "the week of a corrupt archive keeps its good weekly" test -e "$R/alp-backup-20261212T030000Z.tar.xz"
rm -f "$broken" "$broken.sha256"

# ── off-host copy ─────────────────────────────────────────────────────────────
if command -v rsync >/dev/null 2>&1; then
  mkdir -p "$T/offsite"
  echo keep > "$T/offsite/other.txt"
  # A local path stands in for the remote. backup.sh only runs main when executed directly.
  offhost() { (BACKUP_DIR="$1" BACKUP_RSYNC_MAX_DELETE="$2" bash -c "source '$ROOT/scripts/backup.sh'; rsync_offhost '$T/offsite'") 2>/dev/null; }
  count() { find "$T/offsite" -name "$BACKUP_PREFIX-*" | wc -l; }
  check "off-host copy succeeds" offhost "$R" 10
  full=$(count)
  rm -f "$R/alp-backup-20261212T030000Z.tar.xz"*
  check "off-host copy mirrors retention" offhost "$R" 10
  check "the pruned archive and its sidecar are gone off-host" test "$(count)" -eq $((full - 2))
  mkdir -p "$T/unmounted"
  check_fails "an empty BACKUP_DIR fails the off-host copy" offhost "$T/unmounted" 10
  check "and leaves the off-host archives alone" test "$(count)" -eq $((full - 2))
  check "other files off-host are untouched" test -e "$T/offsite/other.txt"
else
  echo "skip - rsync is not installed; off-host copy not tested"
fi

echo "# $PASS passed, $FAIL failed"
((FAIL == 0))
