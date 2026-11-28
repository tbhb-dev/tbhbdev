#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Usage: model_check.sh JAVA JAR EXPECT VIOLATES CONFIG SPEC [MODULE...]
set -euo pipefail

java=$1 jar=$2 expect=$3 violates=$4 config=$5 spec=$6
shift 6

scratch=$(mktemp -d "${TEST_TMPDIR:-${TMPDIR:-/tmp}}/tla.XXXXXX")
trap 'rm -rf "$scratch"' EXIT

# TLC finds the modules a specification extends by file name, beside it. Copy
# every input into one directory, as real files.
mkdir "$scratch/src"
for file in "$spec" "$config" "$@"; do
  if [[ -e $scratch/src/${file##*/} ]]; then
    echo "tla_model_check_test: error: two inputs are named ${file##*/}" >&2
    exit 2
  fi
  cp -L "$file" "$scratch/src/"
done

case $expect in
ok) want=0 ;;
invariant) want=12 ;;
property) want=13 ;;
*)
  echo "tla_model_check_test: error: unknown expectation: $expect" >&2
  exit 2
  ;;
esac

status=0
(
  cd "$scratch/src"
  env -u JAVA_TOOL_OPTIONS -u _JAVA_OPTIONS -u JDK_JAVA_OPTIONS "$OLDPWD/$java" \
    -Djava.awt.headless=true -cp "$OLDPWD/$jar" tlc2.TLC \
    -deadlock -workers auto -metadir "$scratch/states" \
    -config "${config##*/}" "${spec##*/}"
) >"$scratch/tlc.log" 2>&1 || status=$?

if ((status != want)); then
  echo "tla_model_check_test: expected TLC to exit $want ($expect), but it exited $status"
  cat "$scratch/tlc.log"
  exit 1
fi

# The names a config lists under PROPERTY or PROPERTIES, one per line. Line
# comments (\*) are dropped; a name ends at the next config keyword.
properties() {
  sed -e 's/\\\*.*$//' "$1" | awk '
    BEGIN {
      n = split("SPECIFICATION INIT NEXT CONSTANT CONSTANTS INVARIANT INVARIANTS PROPERTY PROPERTIES SYMMETRY VIEW ALIAS CONSTRAINT CONSTRAINTS ACTION_CONSTRAINT ACTION_CONSTRAINTS POSTCONDITION CHECK_DEADLOCK TERMINAL", words)
      for (i = 1; i <= n; i++) keyword[words[i]] = 1
    }
    { for (i = 1; i <= NF; i++) if ($i in keyword) section = $i; else if (section ~ /^PROPERT/) print $i }'
}

if [[ -n $violates ]]; then
  if [[ $expect == invariant ]]; then
    said="Invariant $violates is violated"
    if ! grep -qF -- "$said" "$scratch/tlc.log"; then
      echo "tla_model_check_test: TLC output does not say: $said"
      cat "$scratch/tlc.log"
      exit 1
    fi
  else
    # TLC 1.7.4 says only "Temporal properties were violated", with no name.
    # A config that checks the one property is the only way to know which.
    listed=$(properties "$scratch/src/${config##*/}" | paste -sd' ' -)
    if [[ $listed != "$violates" ]]; then
      echo "tla_model_check_test: TLC does not name a violated property, so the config must list only PROPERTY $violates; it lists: ${listed:-nothing}"
      cat "$scratch/tlc.log"
      exit 1
    fi
  fi
fi

cat "$scratch/tlc.log"
