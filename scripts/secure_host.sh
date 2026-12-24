#!/usr/bin/env bash
# Replaces every default credential of a running Docker deployment and switches it to ENV=production.
# Run it on the server, from anywhere:
#   ./scripts/secure_host.sh            replaces only what is still a default
#   ./scripts/secure_host.sh --rotate   replaces the database, Redis and Grafana passwords in any case
#
# In order: backup; new secrets in backend/.env (the old file is kept next to it); the database user's
# password; restart; Grafana; app accounts that still have the password from the README. Accounts keep
# their data. Their new passwords go to a file only you can read, never to the terminal.
# The app is unavailable for about a minute. Safe to run again.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck disable=SC2034 # used by backup_lib.sh
LOG_TAG=secure
# shellcheck source=scripts/backup_lib.sh
source "$ROOT/scripts/backup_lib.sh"
cd "$ROOT"
umask 077

ROTATE=0
case "${1:-}" in
  "") ;;
  --rotate) ROTATE=1 ;;
  *) sed -n '2,12s/^# \{0,1\}//p' "$0"; exit 2 ;;
esac

ENV_FILE=backend/.env
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
KEPT="$ENV_FILE.before-$STAMP"
LOGINS="${LOGINS_FILE:-$HOME/vbook-logins-$STAMP.txt}"

require_cmds docker python3
[[ -f $ENV_FILE ]] || die "$ENV_FILE is missing"

# The files this deployment was started with (GPU hosts add one), unless COMPOSE_FILE says otherwise.
if [[ -z ${COMPOSE_FILE:-} && -z $(read_env_key .env COMPOSE_FILE) ]]; then
  id=$(docker compose ps -q backend)
  [[ -n $id ]] || die "the backend is not running: start the app first"
  COMPOSE_FILE=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.config_files"}}' "$id" | tr , :)
  export COMPOSE_FILE
fi
running=$(docker compose ps --services --status running)
for s in backend surrealdb redis; do
  grep -qx "$s" <<<"$running" || die "$s is not running: start the app first"
done
docker compose exec -T backend python -c 'import app.accounts' 2>/dev/null \
  || die "this backend image is too old for this script: update the app first"

if [[ ! -e .env ]]; then
  ln -s backend/.env .env   # like scripts/setup.sh: compose and the backend read one file
elif [[ ! .env -ef $ENV_FILE ]]; then
  die ".env and $ENV_FILE are separate files. Move the settings of .env into $ENV_FILE, then: ln -sf backend/.env .env"
fi

secret() { python3 -c 'import secrets; print(secrets.token_hex(24))'; }
set_key() { # KEY VALUE: replaces the key's lines, keeps the file's owner and links
  local rest
  rest=$(grep -vE "^[[:space:]]*(export[[:space:]]+)?$1=" "$ENV_FILE" || true)
  printf '%s\n%s=%s\n' "$rest" "$1" "$2" >"$ENV_FILE"
}
surreal_as() { # PASSWORD: runs the SurrealQL on stdin; the password is not put in any argument list
  SURREAL_PASS=$1 docker compose exec -T -e SURREAL_USER -e SURREAL_PASS surrealdb \
    /surreal sql --endpoint ws://localhost:8000 --hide-welcome 2>&1
}
db_accepts() { [[ $(surreal_as "$1" <<<'RETURN "signed-in";') == *signed-in* ]]; }

resolve_db_settings "$ROOT"
OLD_DB=$SURREAL_PASS
export SURREAL_USER
[[ $SURREAL_USER =~ ^[A-Za-z0-9_]+$ ]] || die "unexpected SURREAL_USER"
# A database keeps the password it was created with, so the settings and the database can disagree.
db_accepts "$OLD_DB" || { db_accepts root && OLD_DB=root; } || die "the database refuses the password in $ENV_FILE"

log "backup first"
SURREAL_PASS=$OLD_DB ./scripts/backup.sh
cp "$ENV_FILE" "$KEPT"
chmod 600 "$ENV_FILE" "$KEPT"

NEW_DB=$SURREAL_PASS
if ((ROTATE)) || [[ $OLD_DB == root ]]; then NEW_DB=$(secret); fi
OLD_REDIS=$(read_env_key "$ENV_FILE" REDIS_PASSWORD)
NEW_REDIS=$OLD_REDIS
if ((ROTATE)) || [[ -z $OLD_REDIS || $OLD_REDIS == changeme ]]; then NEW_REDIS=$(secret); fi
GRAFANA=$(read_env_key "$ENV_FILE" GRAFANA_ADMIN_PASSWORD)
if ((ROTATE)) || [[ -z $GRAFANA || $GRAFANA == changeme ]]; then GRAFANA=$(secret); fi

set_key SURREAL_PASS "$NEW_DB"
set_key REDIS_PASSWORD "$NEW_REDIS"
set_key GRAFANA_ADMIN_PASSWORD "$GRAFANA"
set_key ENV production
set_key CREATE_DEV_USERS false
jwt=$(read_env_key "$ENV_FILE" JWT_SECRET)
if ((${#jwt} < 32)); then set_key JWT_SECRET "$(secret)"; warn "JWT_SECRET was too short: everybody has to sign in again"; fi
# Redis URLs carry the password too (rate limits, and a backend run without Docker).
OLD_REDIS=${OLD_REDIS:-changeme} NEW_REDIS=$NEW_REDIS python3 - "$ENV_FILE" <<'PY'
import os, re, sys
path = sys.argv[1]
text = open(path).read()
for old in {os.environ["OLD_REDIS"], "changeme"}:
    text = re.sub(r"(?m)^(\w+=.*redis://[^:@\s]*:)" + re.escape(old) + "@", lambda m: m[1] + os.environ["NEW_REDIS"] + "@", text)
open(path, "w").write(text)
PY

if [[ $NEW_DB != "$OLD_DB" ]]; then
  log "changing the database password"
  surreal_as "$OLD_DB" <<<"DEFINE USER OVERWRITE $SURREAL_USER ON ROOT PASSWORD '${NEW_DB//\'/\\\'}' ROLES OWNER;" >/dev/null || true
  if ! db_accepts "$NEW_DB"; then
    cat "$KEPT" >"$ENV_FILE"
    die "the database password could not be changed; $ENV_FILE is back as it was"
  fi
fi

log "restarting with the new settings"
unset SURREAL_PASS SURREAL_NS SURREAL_DB   # compose must take them from the file
mapfile -t services <<<"$running"
docker compose up -d --no-build "${services[@]}" >/dev/null 2>&1 \
  || die "restart failed; see: docker compose ps. The old settings are in $KEPT (the database now has the new password)"
for _ in $(seq 1 60); do
  [[ $(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q backend)" 2>/dev/null) == healthy ]] && break
  sleep 2
done
docker compose exec -T backend python -c '
import urllib.request; urllib.request.urlopen("http://localhost:8001/readyz", timeout=10)' \
  || die "the backend is not ready; see: docker compose logs backend"

if grep -qx grafana <<<"$running"; then
  # Grafana reads the setting only when its own database is created.
  for _ in $(seq 1 20); do
    docker compose exec -T grafana grafana cli admin reset-admin-password --password-from-stdin <<<"$GRAFANA" >/dev/null 2>&1 && break
    sleep 3
  done || true
fi

log "accounts that still have the published password"
docker compose exec -T backend python -m app.accounts replace-published-passwords 2>/dev/null >"$LOGINS"
export SURREAL_USER
if [[ $NEW_DB != root ]] && db_accepts root; then die "the database still accepts the default password"; fi

log "done: ENV=production, no default database, Redis or Grafana password"
if [[ -s $LOGINS ]]; then
  log "$(wc -l <"$LOGINS") account(s) got a new password. Read them in $LOGINS, then delete that file"
else
  rm -f "$LOGINS"
  log "no account had the published password"
fi
log "the previous settings are in $KEPT: delete it once everything works"
