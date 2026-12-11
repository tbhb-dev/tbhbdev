#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Checks the attest retry on a transparency-log 5xx and the rerun decision for
# a release run whose only failed step is the attestation.

set -euo pipefail

retry="$PWD/.github/attest-retry.sh"
only="$PWD/.github/attest-only-failed.sh"
work="$(mktemp -d "${TEST_TMPDIR:-${TMPDIR:-/tmp}}/attest.XXXXXX")"
trap 'rm -rf "$work"' EXIT
cd "$work"
export ATTEST_BACKOFF=0

# A stub attest that fails with the given message until the Nth call.
cat >stub.sh <<'STUB'
#!/usr/bin/env bash
n=$(($(cat calls 2>/dev/null || echo 0) + 1))
echo "$n" >calls
if ((n <= FAILS)); then
  echo "$MESSAGE" >&2
  exit 1
fi
echo attested
STUB
# Fails unless the stub ran the given number of times.
test_calls() {
  local calls
  calls="$(<calls)"
  [[ $calls == "$1" ]]
}
tlog='error creating tlog entry - (500) unexpected result from transparency log'

# V1: two 5xx failures, then success.
rm -f calls
FAILS=2 MESSAGE=$tlog bash "$retry" bash stub.sh
test_calls 3

# V2: three 5xx failures fail the step after three attempts.
rm -f calls
if FAILS=3 MESSAGE=$tlog bash "$retry" bash stub.sh; then
  echo 'Passed after three 5xx failures' >&2
  exit 1
fi
test_calls 3

# AC2: any other failure stops at the first attempt.
rm -f calls
if FAILS=3 MESSAGE='error: subject digest is invalid' bash "$retry" bash stub.sh; then
  echo 'Passed after a non-5xx failure' >&2
  exit 1
fi
test_calls 1

# AC3: rerun only when every failed step is the attestation.
attest='{"name":"Attest the pushed digest","conclusion":"failure"}'
skipped='{"name":"Add the version tags","conclusion":"skipped"}'
build='{"name":"Build the image index","conclusion":"failure"}'
job() { printf '{"conclusion":"%s","steps":[%s]}' "$1" "$2"; }
# Runs the decision script on a run with the given comma-joined jobs.
decide() { printf '{"jobs":[%s]}' "$1" | bash "$only"; }

attest_job="$(job failure "$attest,$skipped")"
ok_job="$(job success "$skipped")"
attest_only="$(job failure "$attest")"
mixed="$(job failure "$attest,$build")"
build_only="$(job failure "$build")"
no_step="$(job failure "$skipped")"

decide "$attest_job,$ok_job"
decide "$attest_only,$attest_only"
for jobs in "$mixed" "$build_only" "$no_step" "$ok_job" ""; do
  if decide "$jobs"; then
    echo "Rerun chosen for: $jobs" >&2
    exit 1
  fi
done
