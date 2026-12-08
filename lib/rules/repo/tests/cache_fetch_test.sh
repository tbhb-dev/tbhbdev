#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail
script=${TEST_SRCDIR:?}/${SCRIPT_RLOCATIONPATH:?}
scratch=${TEST_TMPDIR:?}/fetch
# On Windows TEST_TMPDIR is D:/..., and the drive colon would split PATH.
if command -v cygpath >/dev/null; then
  scratch=$(cygpath -u "$scratch")
fi
mkdir -p "$scratch/bin" "$scratch/root/go" "$scratch/root/typescript"
touch "$scratch/root/MODULE.bazel" "$scratch/root/go/MODULE.bazel" "$scratch/root/typescript/MODULE.bazel"
cat >"$scratch/bin/bazelisk" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
echo x >>"$COMMAND_LOG"
if [[ $1 == mod ]]; then
  if [[ ${FAIL_MAPPING:-false} == true ]]; then
    exit 1
  fi
  case "$PWD" in
    */go) echo '{"tbhb_rules_go":""}' ;;
    *) echo '{}' ;;
  esac
elif [[ $1 == query ]]; then
  case "$PWD" in
    */go) echo //:gazelle; echo //tests/self:govulncheck ;;
    */typescript) echo //:pnpm_audit ;;
    *) echo //:gitleaks_history; echo //tools:pip_audit ;;
  esac
else
  echo "${PWD##*/} $*" >>"$LOG"
  case ${FETCH_FAILURE:-} in
    target)
      echo "ERROR: no such target '//:gazelle': target 'gazelle' not declared in package ''"
      echo 'INFO: see https://example.com/help'
      exit 1
      ;;
    uv-timeout)
      cat <<'OUTPUT'
(03:03:23) INFO: repository @@tbhb_rules_python++python+tbhb_python' used the following cache hits instead of downloading the corresponding file.
 * Hash 'c5221ff41b7892bfc223543883600125f6a47fe845093e0f5bdff4f359196d83' for https://github.com/astral-sh/uv/releases/download/0.13.7/uv-x86_64-unknown-linux-gnu.tar.gz
(03:03:23) ERROR: runtime/private/repo.bzl:104:13: An error occurred during the fetch of repository 'tbhb_rules_python++python+tbhb_python':
Error in fail: tbhb_rules_python++python+tbhb_python: uv sync failed (256):
Timed out
(03:03:23) ERROR: no such package '@@tbhb_rules_python++python+tbhb_python//': tbhb_rules_python++python+tbhb_python: uv sync failed (256):
Timed out
OUTPUT
      exit 1
      ;;
    download-once)
      if [[ $(wc -l <"$LOG" | tr -d ' ') != 1 ]]; then
        exit 0
      fi
      ;;
    download-always) ;;
    *)
      [[ ${FAIL_FETCH:-false} != true ]]
      exit
      ;;
  esac
  echo "${DOWNLOAD_ERROR:-ERROR: Error downloading [https://example.com/archive.tar.gz]: GET returned 503 Service Unavailable}"
  echo 'INFO: see https://example.com/help'
  exit 1
fi
MOCK
cat >"$scratch/bin/sleep" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
echo "$*" >>"$SLEEP_LOG"
MOCK
chmod +x "$scratch/bin/bazelisk"
chmod +x "$scratch/bin/sleep"
export PATH="$scratch/bin:$PATH" LOG="$scratch/log" SLEEP_LOG="$scratch/sleep-log"
export TARGETS=@default BUDGET=0 WORKSPACES='. go typescript . go'
export GITHUB_OUTPUT="$scratch/output"
export COMMAND_LOG="$scratch/commands"
cd "$scratch/root"
# An exact cache hit skips the entire default prefetch, including selection.
WORKSPACES=. REPOSITORY_CACHE_HIT=true bash "$script"
[[ ! -e $COMMAND_LOG ]]
grep -qxF 'seconds=0' "$GITHUB_OUTPUT"
: >"$GITHUB_OUTPUT"
# Jobs that disable prefetch also report zero without invoking Bazel.
TARGETS='' bash "$script"
[[ ! -e $COMMAND_LOG ]]
grep -qxF 'seconds=0' "$GITHUB_OUTPUT"
: >"$GITHUB_OUTPUT"
# A fallback restore can supply downloads, but still needs prefetching.
export REPOSITORY_CACHE_HIT=false
bash "$script"
log_has() {
  awk -v ws="$1" -v needle="$2" '$0 ~ ("^(" ws ") ") && index($0, needle) { found = 1; exit } END { exit !found }' "$LOG"
}

for entry in 'root //:gitleaks_history' 'root //tools:pip_audit' 'go //:gazelle' 'go //tests/self:govulncheck' 'typescript //:pnpm_audit'; do
  workspace=${entry%% *}
  label=${entry#* }
  log_has "$workspace" "$label" || {
    echo "FAIL: missing $entry"
    exit 1
  }
done
if log_has 'root' '//:pnpm_audit'; then
  echo 'FAIL: selected a target from another workspace'
  exit 1
fi
fetch_count=$(wc -l <"$LOG" | tr -d ' ')
if [[ $fetch_count != 3 ]]; then
  echo "FAIL: expected 3 fetches, got $fetch_count"
  exit 1
fi
# Shared external tools must fetch in every workspace.
for workspace in root go typescript; do
  for tool in '@bazel_tools//tools:tools_for_bazel_subcommands' '@tbhb_rules//lint:zizmor'; do
    log_has "$workspace" "$tool"
  done
done
# The SDK checker is required only where the Go rules module is visible.
log_has 'go' '@tbhb_rules_go//tools:go_sdk_checksums'
if log_has 'root|typescript' '@tbhb_rules_go//'; then
  echo 'FAIL: selected Go tools without the Go rules module'
  exit 1
fi
grep -q '^seconds=[0-9][0-9]*$' "$GITHUB_OUTPUT"
# A mapping failure must stop selection rather than skip required Go tools.
: >"$GITHUB_OUTPUT"
if FAIL_MAPPING=true bash "$script"; then
  echo 'FAIL: failed mapping returned success'
  exit 1
fi
if [[ -s $GITHUB_OUTPUT ]]; then
  echo 'FAIL: failed command wrote success output'
  exit 1
fi
# A failed fetch must fail the composite, with no success output.
: >"$GITHUB_OUTPUT"
if FAIL_FETCH=true bash "$script"; then
  echo 'FAIL: failed fetch returned success'
  exit 1
fi
if [[ -s $GITHUB_OUTPUT ]]; then
  echo 'FAIL: failed command wrote success output'
  exit 1
fi
# Explicit targets preserve the existing input behavior.
TARGETS='//:custom //:other' WORKSPACES=. REPOSITORY_CACHE_HIT=true bash "$script"
grep -qF 'fetch --config=ci //:custom //:other' "$LOG"
# A target error must stop immediately, even with time left to retry.
# Fake sleep keeps the old script's 30-second retry observable without waiting.
export TARGETS=//:gazelle WORKSPACES=. RETRY_DELAY=1
: >"$LOG"
: >"$SLEEP_LOG"
: >"$GITHUB_OUTPUT"
now=$(date +%s)
if FETCH_FAILURE=target BUDGET=1 DEADLINE=$((now + 31)) bash "$script" >"$scratch/failure" 2>&1; then
  echo 'FAIL: target error returned success'
  exit 1
fi
cat "$scratch/failure"
fetch_count=$(wc -l <"$LOG" | tr -d ' ')
if [[ $fetch_count != 1 ]]; then
  echo "FAIL: target error made $fetch_count fetch calls; expected 1"
  exit 1
fi
[[ ! -s $SLEEP_LOG && ! -s $GITHUB_OUTPUT ]]
grep -qF "::error::ERROR: no such target '//:gazelle': target 'gazelle' not declared in package ''" "$scratch/failure"
if grep -qF 'kept failing' "$scratch/failure"; then
  echo 'FAIL: target error reported as a download failure'
  exit 1
fi
# A uv sync timeout is not a failed download of the cached uv release.
: >"$LOG"
: >"$SLEEP_LOG"
: >"$GITHUB_OUTPUT"
now=$(date +%s)
if FETCH_FAILURE=uv-timeout BUDGET=1 DEADLINE=$((now + 60)) bash "$script" >"$scratch/failure" 2>&1; then
  echo 'FAIL: uv sync timeout returned success'
  exit 1
fi
cat "$scratch/failure"
fetch_count=$(wc -l <"$LOG" | tr -d ' ')
[[ $fetch_count == 1 && ! -s $SLEEP_LOG && ! -s $GITHUB_OUTPUT ]]
annotation=$(grep '^::error::' "$scratch/failure")
if [[ $annotation != *"ERROR: runtime/private/repo.bzl:104:13:"* ||
  $annotation != *"repository 'tbhb_rules_python++python+tbhb_python'"* ||
  $annotation != *"%0AError in fail: tbhb_rules_python++python+tbhb_python: uv sync failed (256):%0ATimed out"* ]]; then
  echo "FAIL: uv sync annotation omitted the repository failure: $annotation"
  exit 1
fi
if [[ $annotation == *github.com/astral-sh/uv* || $annotation == *'kept failing'* ]]; then
  echo "FAIL: uv sync annotation blamed the cached release: $annotation"
  exit 1
fi
# A transient download failure still retries, with an injectable initial delay.
: >"$LOG"
: >"$SLEEP_LOG"
now=$(date +%s)
FETCH_FAILURE=download-once BUDGET=1 DEADLINE=$((now + 60)) bash "$script"
fetch_count=$(wc -l <"$LOG" | tr -d ' ')
[[ $fetch_count == 2 ]]
sleep_delays=$(cat "$SLEEP_LOG")
[[ $sleep_delays == 1 ]]
# A TLS handshake timeout from a Go repository fetch is also transient.
: >"$LOG"
: >"$SLEEP_LOG"
now=$(date +%s)
FETCH_FAILURE=download-once BUDGET=1 DEADLINE=$((now + 60)) \
  DOWNLOAD_ERROR='Error in fail: fetch_repo: Get "https://...": net/http: TLS handshake timeout' \
  bash "$script"
fetch_count=$(wc -l <"$LOG" | tr -d ' ')
sleep_delays=$(cat "$SLEEP_LOG")
[[ $fetch_count == 2 && $sleep_delays == 1 ]]
# Bazelisk can fail to download Bazel before the fetch command starts.
: >"$LOG"
: >"$SLEEP_LOG"
: >"$GITHUB_OUTPUT"
now=$(date +%s)
FETCH_FAILURE=download-once BUDGET=1 DEADLINE=$((now + 60)) \
  DOWNLOAD_ERROR='could not download Bazel: failed to download bazel: failed to download bazel: could not copy from https://releases.bazel.build/9.3.3/release/bazel-9.3.3-linux-x86_64 to ...' \
  bash "$script"
fetch_count=$(wc -l <"$LOG" | tr -d ' ')
[[ $fetch_count == 2 ]]
sleep_delays=$(cat "$SLEEP_LOG")
[[ $sleep_delays == 1 ]]
grep -q '^seconds=[0-9][0-9]*$' "$GITHUB_OUTPUT"
# A similar message about parsing a BUILD file must fail immediately.
: >"$LOG"
: >"$SLEEP_LOG"
: >"$GITHUB_OUTPUT"
now=$(date +%s)
if FETCH_FAILURE=download-once DOWNLOAD_ERROR='could not parse BUILD' \
  BUDGET=1 DEADLINE=$((now + 60)) bash "$script" >"$scratch/failure" 2>&1; then
  echo 'FAIL: BUILD parse error returned success'
  exit 1
fi
cat "$scratch/failure"
fetch_count=$(wc -l <"$LOG" | tr -d ' ')
[[ $fetch_count == 1 && ! -s $SLEEP_LOG && ! -s $GITHUB_OUTPUT ]]
grep -qxF '::error::command failed without a download error' "$scratch/failure"
# Exhausted download retries name only a URL on a matching failure line.
: >"$LOG"
: >"$SLEEP_LOG"
: >"$GITHUB_OUTPUT"
if FETCH_FAILURE=download-always DEADLINE=0 bash "$script" >"$scratch/failure" 2>&1; then
  echo 'FAIL: persistent download error returned success'
  exit 1
fi
fetch_count=$(wc -l <"$LOG" | tr -d ' ')
[[ $fetch_count == 1 ]]
[[ ! -s $SLEEP_LOG && ! -s $GITHUB_OUTPUT ]]
grep -qxF '::error::gave up after 0 min: https://example.com/archive.tar.gz kept failing' "$scratch/failure"
# A network failure without a URL must not borrow one from unrelated output.
if FETCH_FAILURE=download-always DOWNLOAD_ERROR='ERROR: Unknown host: example.com' DEADLINE=0 bash "$script" >"$scratch/failure" 2>&1; then
  echo 'FAIL: unknown host returned success'
  exit 1
fi
grep -qxF '::error::gave up after 0 min: no URL in the download failure kept failing' "$scratch/failure"
echo 'PASS: workspace selection, mandatory tools, custom targets, timing, fetch failure, and download retries'
