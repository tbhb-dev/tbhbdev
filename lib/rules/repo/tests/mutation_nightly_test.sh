#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Exercise the workflow's actual commands without a runner or mutation tools.
set -euo pipefail
workflow=${1:-${TEST_SRCDIR:-.}/${WORKFLOW_RLOCATIONPATH:-.github/workflows/mutation-nightly.yml}}
dir=$(mktemp -d "${TMPDIR:-/tmp}/mutation-nightly-test.XXXXXX")
trap 'rm -rf "$dir"' EXIT

awk '
  /^      - name: Run mutation gates$/ { found = 1; next }
  found && /^        run: \|$/ { body = 1; next }
  body && /^          / { sub(/^          /, ""); print; next }
  body { exit }
' "$workflow" >"$dir/run.sh"
[[ -s $dir/run.sh ]] || {
  echo 'FAIL: missing mutation commands' >&2
  exit 1
}

cat >"$dir/bazelisk" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
case $1 in
query)
  if [[ $CASE == stress_* ]]; then
    query=$(<"${2#--query_file=}")
    [[ $query == *"kind('^go_test rule$'"* && $query == *'manual'* ]]
    if [[ $CASE == stress_empty ]]; then
      [[ $query == *'//:gazelle_test'* ]]
    else
      [[ $query == *'//example:go_test'* ]]
      echo '//example:go_test'
    fi
    exit 0
  fi
  [[ $CASE != query_failure ]] || exit 7
  [[ $CASE != empty ]] || exit 0
  echo '//example:mutation_test'
  ;;
test)
  if [[ $CASE == stress_* ]]; then
    [[ $CASE == stress_flake ]]
    [[ " $* " == *' --@rules_go//go/config:race '* ]]
    [[ " $* " == *' --runs_per_test=20 --nocache_test_results --flaky_test_attempts=1 '* ]]
    [[ " $* " == *' --test_output=errors '* ]]
    for arg in "$@"; do
      case $arg in
      --target_pattern_file=*) cmp "${arg#*=}" <(echo '//example:go_test') ;;
      --build_event_json_file=*) printf '{"run":2}\n' >"${arg#*=}" ;;
      esac
    done
    echo 'FAIL: //example:go_test (run 2): planted flake' >&2
    exit 3
  fi
  if [[ $* == 'test --config=ci //factory/agent-capacity:gomutants_test' ]]; then
    # Signal the workflow shell while it is still running the gate.
    [[ $CASE != interrupted ]] || kill -TERM "$PPID"
    [[ $CASE != gate_failure ]] || exit 3
    exit 0
  fi
  patterns=
  for arg in "$@"; do
    case $arg in
    --target_pattern_file=*) patterns=${arg#*=} ;;
    esac
  done
  [[ -n $patterns ]] || exit 9
  cmp "$patterns" <(echo '//example:mutation_test')
  touch "$RUNNER_TEMP/test-ran"
  [[ $CASE != test_failure ]] || exit 8
  ;;
*) exit 9 ;;
esac
SH
chmod +x "$dir/bazelisk"

for scenario in success query_failure empty test_failure; do
  rm -f "$dir/test-ran"
  status=0
  PATH="$dir:$PATH" RUNNER_TEMP="$dir" CASE="$scenario" bash -euo pipefail "$dir/run.sh" || status=$?
  case $scenario in
  success) [[ $status == 0 && -f $dir/test-ran ]] ;;
  query_failure) [[ $status == 7 && ! -f $dir/test-ran ]] ;;
  empty) [[ $status != 0 && ! -f $dir/test-ran ]] ;;
  test_failure) [[ $status == 8 && -f $dir/test-ran ]] ;;
  esac || {
    echo "FAIL: $scenario returned $status" >&2
    exit 1
  }
done
# The agent-capacity gate step must end with a result before its job is cut
# off, and leave its elapsed time behind: a job cancelled at its own limit
# records no conclusion for the step it was running.
job_minutes=$(awk '/^  agent-capacity-mutation:$/ { job = 1; next }
  job && /^  [a-z]/ { exit }
  job && /^    timeout-minutes: / { print $2; exit }' "$workflow")
step_minutes=$(awk '/^  agent-capacity-mutation:$/ { job = 1; next }
  job && /^  [a-z]/ { exit }
  job && /^      - name: Run the full mutation gate$/ { step = 1; next }
  step && /^      - name:/ { exit }
  step && /^        timeout-minutes: / { print $2; exit }' "$workflow")
[[ -n $job_minutes && -n $step_minutes && $step_minutes -le $((job_minutes - 10)) ]] || {
  echo "FAIL: gate step timeout '${step_minutes:-none}' leaves under 10 minutes of the job's '${job_minutes:-none}'" >&2
  exit 1
}
awk '/^  agent-capacity-mutation:$/ { job = 1 } job && /GITHUB_STEP_SUMMARY/ { found = 1 } END { exit !found }' "$workflow" || {
  echo 'FAIL: the agent-capacity gate records no timing' >&2
  exit 1
}

awk '
  /^  agent-capacity-mutation:$/ { job = 1; next }
  job && /^  [a-z]/ { exit }
  job && /^      - name: Run the full mutation gate$/ { step = 1; next }
  step && /^      - name:/ { exit }
  step && /^        run: \|$/ { body = 1; next }
  body && /^          / { sub(/^          /, ""); print }
' "$workflow" >"$dir/gate.sh"

for scenario in interrupted gate_failure success; do
  summary="$dir/$scenario.summary"
  : >"$summary"
  status=0
  PATH="$dir:$PATH" GITHUB_STEP_SUMMARY="$summary" CASE="$scenario" bash -e "$dir/gate.sh" || status=$?
  case $scenario in
  interrupted)
    expected_status=143
    expected_summary=unfinished
    ;;
  gate_failure)
    expected_status=3
    expected_summary=3
    ;;
  success)
    expected_status=0
    expected_summary=0
    ;;
  esac
  if [[ $status != "$expected_status" ]] ||
    ! grep -Eq "^agent-capacity gomutants_test: [0-9]+s, exit ${expected_summary}$" "$summary"; then
    recorded=$(<"$summary")
    echo "FAIL: gate $scenario returned $status and recorded '$recorded'" >&2
    exit 1
  fi
done

awk '
  /^on:$/ { triggers = 1; next }
  /^[^ ]/ { triggers = 0 }
  triggers && /^  schedule:/ { schedule = 1 }
  triggers && /^  pull_request(_target)?:/ { pull_request = 1 }
  /^  go-race-stress:$/ { job = 1; next }
  /^  [^ ]/ { job = 0 }
  job && /^    if: github.event_name == '\''schedule'\''$/ { nightly = 1 }
  END { exit !(schedule && nightly && !pull_request) }
' "$workflow" || {
  echo 'FAIL: Go race stress must run only on the schedule' >&2
  exit 1
}

awk '
  /^      - name: Repeat affected Go tests with race detection$/ { found = 1; next }
  found && /^        run: \|$/ { body = 1; next }
  body && /^          / { sub(/^          /, ""); print; next }
  body && /^$/ { print; next }
  body { exit }
' "$workflow" >"$dir/stress.sh"
[[ -s $dir/stress.sh ]]
for scenario in stress_empty stress_flake; do
  echo '//:gazelle_test' >"$dir/affected"
  [[ $scenario != stress_flake ]] || echo '//example:go_test' >>"$dir/affected"
  status=0
  PATH="$dir:$PATH" RUNNER_TEMP="$dir" CASE="$scenario" TARGETS="$dir/affected" \
    bash -euo pipefail "$dir/stress.sh" || status=$?
  if [[ $scenario == stress_empty ]]; then
    [[ $status == 0 && ! -e $dir/go-race-stress.log ]]
  else
    [[ $status == 3 ]]
    grep -q 'run 2): planted flake' "$dir/go-race-stress.log"
    grep -q '"run":2' "$dir/go-race-events.json"
  fi
done
grep -Fq 'if: failure() && steps.stress.outcome == '\''failure'\''' "$workflow"
grep -Fq "\${{ runner.temp }}/go-race-stress.log" "$workflow"
grep -Fq "\${{ runner.temp }}/go-race-events.json" "$workflow"
echo 'PASS: nightly mutation and Go race stress, including the planted flaky run and its logs'
