#!/bin/sh
set -eu

# Where arm saves the firewall as it stood. A missing table.nft means the
# table was absent, and a missing host.nft means no persisted file existed.
state=${HOST_HARDENING_STATE:-/var/lib/host-hardening}
persisted=${HOST_HARDENING_PERSISTED:-/etc/nftables.d/host.nft}
unit=host-hardening-nft.service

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
  rm -f "$state/table.nft" "$state/host.nft" "$state/table.absent"
  # A failed read must not look like an absent table: only a positive listing of the other tables counts as absence.
  tables=$(nft list tables)
  if printf '%s\n' "$tables" | grep -qx 'table inet host'; then
    nft list table inet host >"$state/table.nft.new"
    test -s "$state/table.nft.new"
    mv "$state/table.nft.new" "$state/table.nft"
  else
    : >"$state/table.absent"
  fi
  if [ -f "$persisted" ]; then
    cp -p "$persisted" "$state/host.nft"
  fi
  systemd-run --unit=host-hardening-revert --on-active=3min --collect \
    /usr/local/sbin/host-hardening-revert
  ;;
cancel)
  cancel_revert
  ;;
revert)
  # A failed recovery step must not prevent the remaining recovery steps.
  status=0
  # Only table inet host: Docker's and libvirt's tables stay as they are.
  if [ -s "$state/table.nft" ]; then
    # One transaction: the old table replaces the current one, or nothing changes. A host never sits between the two.
    {
      printf '%s\n' 'table inet host' 'delete table inet host'
      cat "$state/table.nft"
    } >"$state/restore.nft" || status=1
    if [ "$status" = 0 ]; then
      nft -c -f "$state/restore.nft" && nft -f "$state/restore.nft" || status=1
    fi
  elif [ -f "$state/table.absent" ]; then
    nft delete table inet host 2>/dev/null || true
  else
    echo 'No saved firewall state, or it is empty; changing nothing.' >&2
    exit 1
  fi
  if [ -f "$state/host.nft" ]; then
    cp -p "$state/host.nft" "$persisted" || status=1
  else
    rm -f "$persisted" || status=1
    systemctl disable "$unit" 2>/dev/null || true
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
