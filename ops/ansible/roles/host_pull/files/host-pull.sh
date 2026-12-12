#!/bin/sh
# Pull the signed ref, converge this host, and write one JSON line per run.
# The timer units serialize runs. The wrapper passes the host's own vars file
# and nothing else from the inventory.
set -u

start=$(date +%s)
out=$(mktemp)
trap 'rm -f "$out"' EXIT

# ansible-pull runs in the checkout root, where no ansible.cfg sits. Without
# this, Ansible finds neither the host_pull role nor the local plugins.
ANSIBLE_CONFIG="$HOST_PULL_CHECKOUT/ops/ansible/ansible.cfg"
export ANSIBLE_CONFIG

check=false
set -- ansible-pull -U "$HOST_PULL_REPO" -C "$HOST_PULL_REF" -d "$HOST_PULL_CHECKOUT" \
  -c local -i "$HOST_PULL_NAME," --full --verify-commit -e "@$HOST_PULL_VARS"
if [ "$HOST_PULL_CHECK" = 1 ]; then
  check=true
  set -- "$@" --check --diff
fi
"$@" "$HOST_PULL_PLAYBOOK" >"$out" 2>&1
status=$?
cat "$out"

recap=$(awk '/ok=[0-9]+ +changed=[0-9]+ +unreachable=[0-9]+ +failed=[0-9]+/ { recap = $0 } END { print recap }' "$out")
count() {
  printf '%s' "$recap" | sed -n "s/.* $1=\\([0-9][0-9]*\\).*/\\1/p"
}
changed=$(count changed)
failed=$(count failed)
unreachable=$(count unreachable)

reason=""
ok=true
if [ "$status" -ne 0 ]; then
  ok=false
  if grep -q 'Failed to verify GPG signature' "$out"; then
    reason=verify
  elif [ -n "$recap" ]; then
    reason=play
  else
    reason=fetch
  fi
fi
end=$(date +%s)
commit=$(git -C "$HOST_PULL_CHECKOUT" rev-parse HEAD 2>/dev/null || true)
prev_commit=""
if [ -s "$HOST_PULL_LOG" ]; then
  last_line=$(tail -n 1 "$HOST_PULL_LOG")
  prev_commit=$(printf '%s' "$last_line" | sed -n 's/.*"commit":"\([^"]*\)".*/\1/p')
fi
drift=false
if [ -n "$commit" ] && [ "$commit" = "$prev_commit" ] && [ "${changed:-0}" -gt 0 ]; then
  drift=true
fi

changes=""
if [ "$ok" = true ] && [ "$check" = false ]; then
  changes=$(awk '
    /^[[:space:]]*"msg": "host-pull change complete [a-z0-9][a-z0-9-]*"$/ {
      sub(/.* complete /, "")
      sub(/"$/, "")
      printf "%s\"%s\"", separator, $0
      separator = ","
    }
  ' "$out")
fi

printf '{"run":%s,"commit":"%s","ref":"%s","check":%s,"ok":%s,"changed":%s,"failed":%s,"unreachable":%s,"reason":"%s","duration":%s,"drift":%s,"changes":[%s]}\n' \
  "$start" "$commit" "$HOST_PULL_REF" "$check" "$ok" "${changed:-0}" "${failed:-0}" "${unreachable:-0}" \
  "$reason" "$((end - start))" "$drift" "$changes" >>"$HOST_PULL_LOG"
exit "$status"
