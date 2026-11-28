#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

shim=$1
config=$2
shift 2

if [[ -f $shim && -x $shim ]]; then
  exec "$shim" "$@" --config "$config"
fi

if mise=$(type -P mise); then
  pin=
  if [[ -f mise.toml ]]; then
    in_tools=0
    section_re='^[[:space:]]*\[([^]]+)\][[:space:]]*(#.*)?$'
    pin_re='^[[:space:]]*gitleaks[[:space:]]*=[[:space:]]*["'\'']([^"'\'']+)["'\''][[:space:]]*(#.*)?$'
    while IFS= read -r line || [[ -n $line ]]; do
      line=${line%$'\r'}
      if [[ $line =~ $section_re ]]; then
        if [[ ${BASH_REMATCH[1]} == tools ]]; then
          in_tools=1
        else
          in_tools=0
        fi
      elif ((in_tools)) && [[ $line =~ $pin_re ]]; then
        pin=${BASH_REMATCH[1]}
        break
      fi
    done <mise.toml
  fi
  if [[ -z $pin ]]; then
    printf 'gitleaks: need gitleaks pinned in mise.toml.\n' >&2
    exit 1
  fi
  exec "$mise" exec "gitleaks@$pin" -- gitleaks "$@" --config "$config"
fi

printf 'gitleaks: need executable %s or mise on PATH.\n' "$shim" >&2
exit 1
