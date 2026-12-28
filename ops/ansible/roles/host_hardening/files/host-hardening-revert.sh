#!/bin/sh
set -eu

# Where arm saves the firewall as it stood. The table.absent and host.absent
# markers mean that the table or the persisted file was positively found absent.
# A saved copy that is missing or empty, without its marker, is never read as
# absence: revert then changes nothing.
state=${HOST_HARDENING_STATE:-/var/lib/host-hardening}
persisted=${HOST_HARDENING_PERSISTED:-/etc/nftables.d/host.nft}
unit=host-hardening-nft.service

# True when the checked listing in $tables names the table on a line of its own. No grep: its exit 2 (an error) must not read as "absent".
has_host_table() {
  case "
$tables
" in
  *"
table inet host
"*) return 0 ;;
  *) return 1 ;;
  esac
}

cancel_revert() {
  # Either transient unit may be absent on a first or completed run.
  for u in host-hardening-revert.timer host-hardening-revert.service; do
    unit_state=$(systemctl show --property=LoadState --value "$u")
    if [ "$unit_state" != not-found ]; then
      systemctl stop "$u"
      # --collect may unload the unit as soon as it stops.
      unit_state=$(systemctl show --property=LoadState --value "$u")
      if [ "$unit_state" = loaded ]; then
        systemctl reset-failed "$u"
      fi
    fi
  done
}

case ${1:-revert} in
arm)
  for u in host-hardening-revert.timer host-hardening-revert.service; do
    unit_state=$(systemctl show --property=LoadState --value "$u")
    if [ "$unit_state" != not-found ]; then
      echo 'Interrupted hardening run detected; reverting before rearming.' >&2
      "$0" revert
      break
    fi
  done
  cancel_revert
  install -d -m 0700 "$state"
  rm -f "$state/table.nft" "$state/host.nft" "$state/table.absent" "$state/host.absent"
  # A failed read must not look like an absent table: only a positive listing of the other tables counts as absence.
  tables=$(nft list tables)
  if has_host_table; then
    nft list table inet host >"$state/table.nft.new"
    test -s "$state/table.nft.new"
    mv "$state/table.nft.new" "$state/table.nft"
  else
    : >"$state/table.absent"
  fi
  if [ -f "$persisted" ]; then
    cp -p "$persisted" "$state/host.nft.new"
    test -s "$state/host.nft.new"
    mv "$state/host.nft.new" "$state/host.nft"
  else
    : >"$state/host.absent"
  fi
  systemd-run --unit=host-hardening-revert --on-active=3min --collect \
    /usr/local/sbin/host-hardening-revert
  ;;
cancel)
  cancel_revert
  ;;
revert)
  # No state folder means that arm never ran: change nothing, and say so.
  if [ ! -d "$state" ]; then
    echo 'No saved firewall state, or it is empty; changing nothing.' >&2
    exit 1
  fi
  # One revert at a time: the timer and a manual restore wait for each other.
  exec 9>"$state/revert.lock"
  flock -w 60 9
  # A failed recovery step must not prevent the remaining recovery steps.
  status=0
  # The timer must not fire a second revert over this one.
  timer_state=$(systemctl show --property=LoadState --value host-hardening-revert.timer)
  if [ "$timer_state" != not-found ]; then
    systemctl stop host-hardening-revert.timer || true
  fi
  # Stage the persisted file first: a missing or empty saved copy is found before the table is touched.
  staged=''
  if [ -s "$state/host.nft" ]; then
    staged="$persisted.restore.$$"
    trap 'rm -f "$staged"' EXIT
    cp -p "$state/host.nft" "$staged"
    cmp "$state/host.nft" "$staged"
  elif [ ! -f "$state/host.absent" ]; then
    echo 'No saved persisted firewall file, or it is empty; changing nothing.' >&2
    exit 1
  fi
  # Only table inet host: Docker's and libvirt's tables stay as they are.
  if [ -s "$state/table.nft" ]; then
    # One transaction: the old table replaces the current one, or nothing changes. A host never sits between the two.
    tmp="$state/restore.nft.$$"
    {
      printf '%s\n' 'table inet host' 'delete table inet host'
      cat "$state/table.nft"
    } >"$tmp" || status=1
    if [ "$status" = 0 ]; then
      nft -c -f "$tmp" && nft -f "$tmp" || status=1
    fi
    rm -f "$tmp"
  elif [ -f "$state/table.absent" ]; then
    if tables=$(nft list tables); then
      if has_host_table; then
        nft delete table inet host || status=1
      fi
    else
      status=1
    fi
  else
    echo 'No saved firewall state, or it is empty; changing nothing.' >&2
    exit 1
  fi
  # The persisted file follows the table: it is not touched when the table could not be restored.
  if [ "$status" = 0 ]; then
    if [ -n "$staged" ]; then
      mv -f "$staged" "$persisted" || status=1
    else
      rm -f "$persisted" || status=1
      systemctl disable "$unit" 2>/dev/null || true
    fi
  fi
  unit_state=$(systemctl show --property=LoadState --value host-hardening-revert.timer) || status=1
  if [ "$unit_state" != not-found ]; then
    systemctl stop host-hardening-revert.timer || status=1
  fi
  exit "$status"
  ;;
*)
  echo 'usage: host-hardening-revert [arm|cancel|revert]' >&2
  exit 2
  ;;
esac
