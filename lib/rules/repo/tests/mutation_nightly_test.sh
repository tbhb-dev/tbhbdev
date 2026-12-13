#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# cspell:words benchstat fuzztime hyperfine rescans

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
  if [[ $* == "test --config=ci //factory/agent-capacity:${MUTATION_GATE:-}" ]]; then
    [[ $MUTATION_GATE == gomutants_test || $MUTATION_GATE == session_gomutants_test ]]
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
# Both gates must start independently, including when the other fails.
awk '
  /^  agent-capacity-mutation:$/ { job = 1; next }
  job && /^  [a-z]/ { exit }
  job && /^    (needs|if):/ { blocked = 1 }
  job && /^    runs-on: ubuntu-26.04$/ { runner = 1 }
  job && /^      fail-fast: false$/ { independent = 1 }
  job && /^          - gomutants_test$/ { rest++ }
  job && /^          - session_gomutants_test$/ { session++ }
  END { exit !(runner && independent && rest == 1 && session == 1 && !blocked) }
' "$workflow" || {
  echo 'FAIL: session and remaining mutation gates must run independently on the existing runner' >&2
  exit 1
}

# Each matrix entry must prepare and execute its own gate. No changed-file
# selection may shrink the full package runs.
grep -Fq "MUTATION_GATE: \${{ matrix.gate }}" "$workflow"
grep -Fq "targets: //factory/agent-capacity:\${{ matrix.gate }}" "$workflow"
grep -Fq "disk-cache: \${{ github.workflow }}-\${{ github.job }}-\${{ matrix.gate }}" "$workflow"

# Partition all Go tests, rather than enumerating the remaining packages. Both
# gates share the original fixtures, workers and flags through one rule call.
capacity_build=${2:-${TEST_SRCDIR:-.}/${CAPACITY_BUILD_RLOCATIONPATH:-factory/agent-capacity/BUILD.bazel}}
grep -Fq 'GO_TESTS = [target for target in GO_TARGETS if target.endswith("_test")]' "$capacity_build"
partition=$(tr '\n' ' ' <"$capacity_build")
grep -Eq '\([[:space:]]*"gomutants_test",[[:space:]]*\[test for test in GO_TESTS if test != "//factory/agent-capacity/internal/session:session_test"\],[[:space:]]*\),' <<<"$partition"
grep -Eq '\([[:space:]]*"session_gomutants_test",[[:space:]]*\["//factory/agent-capacity/internal/session:session_test"\],[[:space:]]*\),' <<<"$partition"
awk '
  /^    gomutants_test\($/ { rule = 1; calls++; next }
  rule && /^    \)$/ { rule = 0 }
  rule && /name = name,/ { name = 1 }
  rule && /tests = tests,/ { tests = 1 }
  rule && /cpus = 2,/ { workers = 1 }
  rule && /internal\/cli:testdata\/agy-usage.json/ { cli = 1 }
  rule && /internal\/session:session_testdata/ { session = 1 }
  rule && /internal\/source\/agy:testdata\/usage-data.json/ { agy = 1 }
  rule && /"--timeout-min=20s"/ { timeout = 1 }
  rule && /"--test-flags=-failfast"/ { failfast = 1 }
  rule && /changes =|advisory =|require_scope =|--(include|exclude|mutators)/ { weakened = 1 }
  END { exit !(calls == 1 && name && tests && workers && cli && session && agy && timeout && failfast && !weakened) }
' "$capacity_build" || {
  echo 'FAIL: the partitioned gates must retain full mutation coverage and policy' >&2
  exit 1
}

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

for gate in gomutants_test session_gomutants_test; do
  for scenario in interrupted gate_failure success; do
    summary="$dir/$scenario.summary"
    : >"$summary"
    status=0
    PATH="$dir:$PATH" GITHUB_STEP_SUMMARY="$summary" MUTATION_GATE="$gate" CASE="$scenario" bash -e "$dir/gate.sh" || status=$?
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
      ! grep -Eq "^agent-capacity ${gate}: [0-9]+s, exit ${expected_summary}$" "$summary"; then
      recorded=$(<"$summary")
      echo "FAIL: gate $scenario returned $status and recorded '$recorded'" >&2
      exit 1
    fi
  done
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

# The Go module checks run on the schedule and by hand. Pull requests and
# pushes to main skip them.
grep -Eq '^  schedule:$' "$workflow" || {
  echo 'FAIL: no schedule trigger' >&2
  exit 1
}
if grep -Eq '^  (pull_request|pull_request_target|merge_group):' "$workflow"; then
  echo 'FAIL: a pull request trigger would run the nightly checks' >&2
  exit 1
fi
for job in go-fuzz go-advisories; do
  awk -v job="  $job:" '$0 == job { found = 1; next }
    found && /^  [a-z]/ { exit }
    found && /^    if: github.event_name != .push.$/ { skipped = 1 }
    END { exit !skipped }' "$workflow" || {
    echo "FAIL: $job does not skip pushes" >&2
    exit 1
  }
done

step_body() {
  awk -v job="  $1:" -v step="      - name: $2" '
    $0 == job { in_job = 1; next }
    in_job && /^  [a-z]/ { exit }
    in_job && $0 == step { in_step = 1; next }
    in_step && /^      - name:/ { exit }
    in_step && /^        run: \|$/ { body = 1; next }
    body && /^          / { sub(/^          /, ""); print }' "$workflow"
}

# Live advisories: the cacheable scans must run again, over every module.
step_body go-advisories 'Scan the Go modules for live advisories' >"$dir/advisories.sh"
[[ -s $dir/advisories.sh ]] || {
  echo 'FAIL: missing advisory commands' >&2
  exit 1
}
cat >"$dir/bazelisk" <<'SH'
#!/usr/bin/env bash
echo "$*" >>"$RUNNER_TEMP/advisory-calls"
[[ $1 != query ]] || echo '//factory/x:govulncheck_test'
SH
: >"$dir/advisory-calls"
PATH="$dir:$PATH" RUNNER_TEMP="$dir" bash -euo pipefail "$dir/advisories.sh"
grep -Eq '^query .*govulncheck_test.* //factory/' "$dir/advisory-calls" || {
  echo 'FAIL: advisory scan does not select the module scans' >&2
  exit 1
}
grep -Eq '^test .*--nocache_test_results .*--target_pattern_file=' "$dir/advisory-calls" || {
  echo 'FAIL: advisory scan reuses cached results' >&2
  exit 1
}

# Timed fuzzing: one invocation per discovered target, run in its package.
step_body go-fuzz 'Fuzz each target' >"$dir/fuzz.sh"
[[ -s $dir/fuzz.sh ]] || {
  echo 'FAIL: missing fuzz commands' >&2
  exit 1
}
cat >"$dir/bazelisk" <<'SH'
#!/usr/bin/env bash
echo "${PWD##*/repo/} $*" >>"$RUNNER_TEMP/fuzz-calls"
[[ $CASE != fuzz_failure || $* != *'^FuzzA$'* ]] || exit 5
SH
mkdir -p "$dir/repo/factory/m/p" "$dir/empty/factory"
printf 'func FuzzA(f *testing.F) {}\nfunc FuzzB(f *testing.F) {}\nfunc TestC(t *testing.T) {}\n' >"$dir/repo/factory/m/p/p_test.go"
for scenario in success fuzz_failure no_targets; do
  : >"$dir/fuzz-calls"
  : >"$dir/summary"
  root=$dir/repo
  [[ $scenario != no_targets ]] || root=$dir/empty
  status=0
  (cd "$root" && PATH="$dir:$PATH" RUNNER_TEMP="$dir" GITHUB_STEP_SUMMARY="$dir/summary" FUZZTIME=30s CASE="$scenario" bash -euo pipefail "$dir/fuzz.sh") || status=$?
  calls=$(<"$dir/fuzz-calls")
  call_count=$(wc -l <"$dir/fuzz-calls")
  case $scenario in
  success) [[ $status == 0 && $call_count -eq 2 ]] && grep -Fq 'factory/m/p run --config=ci @rules_go//go -- test -run=^$ -fuzz=^FuzzA$ -fuzztime=30s .' <<<"$calls" ;;
  fuzz_failure) [[ $status != 0 ]] && grep -q 'FuzzB' <<<"$calls" && grep -q 'FuzzA.*FAIL' "$dir/summary" ;;
  no_targets) [[ $status != 0 && -z $calls ]] ;;
  esac || {
    echo "FAIL: fuzz $scenario returned $status with calls '$calls'" >&2
    exit 1
  }
done
# Startup timing: hyperfine at 20 samples for the version and hook commands,
# with telemetry off, on, and against a stalled collector.
step_body cli-startup-timing 'Time the commands' >"$dir/timing.sh"
[[ -s $dir/timing.sh ]] || {
  echo 'FAIL: missing startup timing commands' >&2
  exit 1
}
cat >"$dir/hyperfine" <<'SH'
#!/usr/bin/env bash
echo "$*" >>"$HOME/hyperfine-calls"
while (($#)); do
  [[ $1 != --export-json ]] || out=$2
  shift
done
jq -n '{results: [{times: [range(20) | (20 - .) / 1000]}]}' >"$out"
SH
cat >"$dir/benchstat" <<'SH'
#!/usr/bin/env bash
echo "$*" >>"$RUNNER_TEMP/benchstat-calls"
SH
printf '#!/usr/bin/env bash\nexit 0\n' >"$dir/python3"
chmod +x "$dir/hyperfine" "$dir/benchstat" "$dir/python3"
mkdir -p "$dir/bin"
printf 'release' >"$dir/bin/tbhbdev-next-release"
mkdir -p "$dir/home"
: >"$dir/home/hyperfine-calls"
PATH="$dir:$PATH" RUNNER_TEMP="$dir" bash -euo pipefail "$dir/timing.sh"
timed=$(wc -l <"$dir/home/hyperfine-calls")
if [[ $timed -ne 5 ]] || grep -qvE -- '--shell=none .*--runs 20' "$dir/home/hyperfine-calls"; then
  echo 'FAIL: startup timing is not 5 hyperfine runs of 20 samples without a shell' >&2
  exit 1
fi
jq -e '.size == 7 and (.commands | keys == ["hook.off", "hook.on", "hook.stalled", "version.off", "version.on"])
  and (.commands["version.off"].p50 - 10.5 | fabs) < 1e-6 and (.commands["version.off"].p95 - 19 | fabs) < 1e-6' "$dir/startup/report.json" >/dev/null || {
  echo 'FAIL: the timing report lacks its commands, size, p50 or p95' >&2
  exit 1
}
grep -q 'off.txt .*on.txt' "$dir/benchstat-calls" || {
  echo 'FAIL: benchstat does not compare telemetry off with on' >&2
  exit 1
}

# The comparison with the trailing medians, and the alert for an over-budget report.
step_body cli-startup-timing 'Compare with the trailing medians' >"$dir/compare.sh"
[[ -s $dir/compare.sh ]] || {
  echo 'FAIL: missing startup comparison commands' >&2
  exit 1
}
report() { # p95 size stalled_p95
  jq -n --argjson p "$1" --argjson s "$2" --argjson t "$3" \
    '{size: $s, commands: {"hook.off": {p50: 1, p95: 10}, "hook.stalled": {p50: 1, p95: $t}, "version.off": {p50: 1, p95: $p}}}'
}
for n in 1 2 3; do
  mkdir -p "$dir/history/$n"
  report 10 1000 100 >"$dir/history/$n/report.json"
done
for scenario in within slow bigger stalled; do
  case $scenario in
  within) report 11 1020 100 ;;
  slow) report 13 1000 100 ;;
  bigger) report 10 1100 100 ;;
  stalled) report 10 1000 120 ;;
  esac >"$dir/startup/report.json"
  status=0
  PATH="$dir:$PATH" RUNNER_TEMP="$dir" GITHUB_STEP_SUMMARY="$dir/summary" \
    bash -euo pipefail "$dir/compare.sh" || status=$?
  alerts=$(jq -r '.alerts | join(";")' "$dir/startup/report.json")
  case $scenario in
  within) [[ $status == 0 && -z $alerts ]] && jq -e '.trailing["version.off"] == 10 and .size_diff == 20' "$dir/startup/report.json" >/dev/null ;;
  slow) [[ $status != 0 && $alerts == 'version.off: p95 13 ms'* ]] ;;
  bigger) [[ $status != 0 && $alerts == size:* ]] ;;
  stalled) [[ $status != 0 && $alerts == hook.stalled:* ]] ;;
  esac || {
    echo "FAIL: startup comparison $scenario returned $status with alerts '$alerts'" >&2
    exit 1
  }
done

step_body cli-startup-timing 'Raise the nightly alert' >"$dir/alert.sh"
cat >"$dir/gh" <<'SH'
#!/usr/bin/env bash
echo "$*" >"$RUNNER_TEMP/gh-call"
SH
chmod +x "$dir/gh"
PATH="$dir:$PATH" RUNNER_TEMP="$dir" bash -euo pipefail "$dir/alert.sh"
grep -Eq '^issue create .*--body-file ' "$dir/gh-call" || {
  echo 'FAIL: an over-budget report raises no issue' >&2
  exit 1
}
grep -Fq 'github.event.inputs.replay-report' "$workflow" || grep -Fq 'inputs.replay-report' "$workflow" || {
  echo 'FAIL: no way to replay a report' >&2
  exit 1
}

echo 'PASS: mutation runs, query errors, empty selections, test failures, independent gates and package coverage, gate step limit, timing statuses, pull request skips, advisory rescans, timed fuzzing, and Go race stress with its planted flaky run and logs, startup timing, and its over-budget alert'
