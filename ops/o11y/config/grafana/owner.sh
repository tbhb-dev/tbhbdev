#!/bin/sh
# Reconcile the owner's org role on full-project up, using recovery Basic
# auth only on curl's stdin. Never print API bodies or credentials.
set -eu
umask 077

fail() {
  echo 'grafana-owner: owner reconciliation failed' >&2
  exit 1
}

password=$(cat /run/o11y/grafana_admin_password)
response=$(mktemp)
trap 'rm -f "$response"' EXIT
# Renderer validation limits the login to characters safe in JSON and curl config.
login=${O11Y_GRAFANA_OWNER_LOGIN:?}
throwaway_raw=$(od -An -N32 -tx1 /dev/urandom)
throwaway=$(printf '%s' "$throwaway_raw" | tr -d ' \n')
request() {
  curl_cfg=$(printf 'user = "admin:%s"\n' "$password")
  if [ -n "${3:-}" ]; then
    data=$(printf '%s' "$3" | sed 's/"/\\"/g')
    curl_cfg=$(printf '%s\ndata = "%s"\n' "$curl_cfg" "$data")
  fi
  status=$(
    printf '%s\n' "$curl_cfg" | curl -sS -m 30 -K - -X "$1" -H 'Content-Type: application/json' \
      -o "$response" -w '%{http_code}' "http://grafana:3000$2"
  ) || fail
  [ "$status" = 200 ] || [ "$status" = "${4:-200}" ] || fail
}
# Creating an existing login returns 412. Both paths then look up its id.
request POST /api/admin/users "{\"login\":\"$login\",\"email\":\"$login\",\"password\":\"$throwaway\"}" 412
lookup_user() {
  status=$(
    printf 'user = "admin:%s"\n' "$password" |
      curl -sS -m 30 -K - -G --data-urlencode "loginOrEmail=$login" \
        -o "$response" -w '%{http_code}' http://grafana:3000/api/users/lookup
  ) || fail
  [ "$status" = 200 ] || fail
  id=$(sed -n 's/.*"id":\([0-9][0-9]*\).*/\1/p' "$response")
  [ -n "$id" ] || fail
}
lookup_user
request PATCH "/api/org/users/$id" '{"role":"Admin"}'
echo 'grafana-owner: org Admin reconciled'
# The image has no JSON tool. Split the flat org-user objects with tr and
# read their scalar fields with sed, using the same API format as the lookup.
request GET /api/org/users
viewers=$(awk 'BEGIN { RS="}" } { gsub(/\n/, "") } /"role"[[:space:]]*:[[:space:]]*"Viewer"/ { print }' "$response")
printf '%s\n' "$viewers" | while IFS= read -r user; do
  [ -n "$user" ] || continue
  user_login=$(printf '%s' "$user" | sed -n 's/.*"login"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')
  [ "$user_login" != "$login" ] || continue
  user_id=$(printf '%s' "$user" | sed -n 's/.*"userId"[[:space:]]*:[[:space:]]*\([0-9][0-9]*\).*/\1/p')
  [ -n "$user_id" ] || fail
  if ! (request GET "/api/users/$user_id") 2>/dev/null; then
    echo "grafana-owner: user lookup failed for id $user_id; skipping" >&2
    continue
  fi
  server_admin=$(awk '{ lines = lines $0 } END { if (match(lines, /"isGrafanaAdmin"[[:space:]]*:[[:space:]]*true/)) print "true" }' "$response")
  [ "$server_admin" != true ] || continue
  request PATCH "/api/org/users/$user_id" '{"role":"Editor"}'
done
echo 'grafana-owner: org Viewers promoted to Editor'

# The generated 1Password password contains only letters and digits.
agents_password=$(cat /run/o11y/grafana_agents_password)
login=agents
request POST /api/admin/users "{\"login\":\"agents\",\"name\":\"agents\",\"password\":\"$agents_password\"}" 412
created_status=$status
lookup_user
if [ "$created_status" = 412 ]; then
  request PUT "/api/admin/users/$id/password" "{\"password\":\"$agents_password\"}"
fi
request PATCH "/api/org/users/$id" '{"role":"Editor"}'
echo 'grafana-owner: agents Editor reconciled'
