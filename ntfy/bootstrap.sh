#!/bin/sh
# Idempotent accounts and access rules for TregoCon's ntfy. Run by the deploy inside the
# ntfy container:  docker compose exec -T -e NTFY_ADMIN_PASSWORD -e NTFY_APP_PASSWORD ntfy sh /etc/ntfy/bootstrap.sh
#   dirk          admin: reads and writes every topic (the organizer's phone)
#   tregocon-app  the site: may only publish to trego-* topics
#   everyone      may read trego-games (members subscribe without an account)
# Organizers who should read trego-admin get their own login, added by hand:
#   docker compose -f docker-compose.prod.yml exec ntfy ntfy user add <name>
#   docker compose -f docker-compose.prod.yml exec ntfy ntfy access <name> trego-admin read-only
set -eu

ensure_user() {  # name role password
  if ntfy user list 2>&1 | grep -q "^user $1 "; then
    NTFY_PASSWORD="$3" ntfy user change-pass "$1" >/dev/null
    ntfy user change-role "$1" "$2" >/dev/null
  else
    NTFY_PASSWORD="$3" ntfy user add --role="$2" "$1" >/dev/null
  fi
  echo "ntfy user $1 ($2) ok"
}

[ -n "${NTFY_ADMIN_PASSWORD:-}" ] && ensure_user dirk admin "$NTFY_ADMIN_PASSWORD"
if [ -n "${NTFY_APP_PASSWORD:-}" ]; then
  ensure_user tregocon-app user "$NTFY_APP_PASSWORD"
  ntfy access tregocon-app 'trego-*' write-only >/dev/null
fi
ntfy access everyone trego-games read-only >/dev/null
echo "ntfy access rules ok"
