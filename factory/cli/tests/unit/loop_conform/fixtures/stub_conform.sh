#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
#
# Stands in for `tbhbdev` in the fixture targets: it checks the arguments the
# macro passes, then fails when the kit lacks its README.
set -eu
[[ "$1 $2 $3" == "factory loop conform" ]] || {
  echo "bad command: $*" >&2
  exit 64
}
loop=$4
kit=
shift 4
args=" $* "
while [[ $# -gt 0 ]]; do
  [[ "$1" == "--kit" ]] && kit=$2
  shift
done
[[ -n "$loop" && -n "$kit" ]] || {
  echo "no loop or kit: $args" >&2
  exit 64
}
[[ "$args" == *" --running tool=1.2 "* ]] || {
  echo "no running version: $args" >&2
  exit 64
}
[[ "$args" == *" --allow-skip K3 "* ]] || {
  echo "no allowed skip: $args" >&2
  exit 64
}
[[ -f "$kit/README.md" ]] || {
  echo "K1 FAIL missing README.md"
  exit 1
}
echo "SUMMARY pass=1 fail=0 skip=0"
