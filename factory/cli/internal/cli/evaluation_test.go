// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

const (
	evalCommand   = "evaluation"
	evalFreeze    = "freeze"
	evalPending   = "pending"
	evalRerun     = "rerun"
	evalJudge     = "judge"
	evalRecordRun = "record-run"
)

func runEvalOK(t *testing.T, args []string, stdin string) string {
	t.Helper()

	code, stdout, stderr := runCommand(t, append([]string{evalCommand}, args...), stdin)
	if code != 0 || stderr != "" {
		t.Fatalf("%v exit = %d, stdout = %q, stderr = %q", args, code, stdout, stderr)
	}

	return stdout
}

func runEvalFail(t *testing.T, args []string, stdin, wantErr string) {
	t.Helper()

	code, stdout, stderr := runCommand(t, append([]string{evalCommand}, args...), stdin)
	if code == 0 || stdout != "" || !strings.Contains(stderr, wantErr) {
		t.Fatalf("%v exit = %d, stdout = %q, stderr = %q; want %q", args, code, stdout, stderr, wantErr)
	}
}

func assertStateFile(t *testing.T, stateDir, statePath string) {
	t.Helper()

	info, err := os.Stat(statePath)
	if err != nil || info.Mode().Perm() != 0o600 {
		t.Fatalf("state stat = %v, %v; want mode 0600", info, err)
	}

	entries, err := os.ReadDir(stateDir)
	if err != nil || len(entries) != 1 || entries[0].Name() != "state.json" {
		t.Fatalf("stateDir = %v, %v; want only state.json", entries, err)
	}
}

func assertEvalErrors(t *testing.T, dir, plan, exported string) {
	t.Helper()

	tamperedPath := filepath.Join(dir, "tampered.json")

	err := os.WriteFile(tamperedPath, []byte(strings.Replace(exported, `"passed": true`, `"passed": false`, 1)), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	runEvalFail(t, []string{evalRerun, tamperedPath}, "", "does not reproduce")

	blocker := filepath.Join(dir, "blocker")

	err = os.WriteFile(blocker, nil, 0o600)
	if err != nil {
		t.Fatal(err)
	}

	runEvalFail(t, []string{evalFreeze, filepath.Join(blocker, "state.json")}, plan, "not a directory")
	runEvalFail(t, []string{evalPending, filepath.Join(dir, "missing.json")}, "", "read evaluation state")
	runEvalFail(t, []string{"export", filepath.Join(dir, "missing.json")}, "", "read evaluation state")
	runEvalFail(t, []string{evalRerun, filepath.Join(dir, "missing.json")}, "", "read evaluation export")
}

func TestEvaluationLifecycleAndReset(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	stateDir := filepath.Join(dir, "sub")
	statePath := filepath.Join(stateDir, "state.json")

	plan := `{"suiteId":"s1","suiteVersion":"v1","frozenAt":"2026-01-15T00:00:00Z",` +
		`"calibration":{"judgeId":"j1","judgeVersion":"jv1","rubricDigest":"rsha",` +
		`"referenceId":"ref","referenceScore":0.7,"threshold":0.1,"repeats":2,"blinded":true},` +
		`"assignments":[{"id":"a1","taskId":"t1","taskVersion":"tv1","systemId":"sys","systemVersion":"sv1"},` +
		`{"id":"a2","taskId":"t2","taskVersion":"tv1","systemId":"sys","systemVersion":"sv1"}]}`

	frozenOut := runEvalOK(t, []string{evalFreeze, statePath}, plan)
	if !strings.Contains(frozenOut, `"digest":"`) {
		t.Fatalf("freeze output = %q, want digest", frozenOut)
	}

	assertStateFile(t, stateDir, statePath)
	runEvalFail(t, []string{evalFreeze, statePath}, plan, "already frozen")

	aborted := runEvalOK(t, []string{evalRecordRun, statePath},
		`{"runId":"r0","assignmentId":"a1","status":"aborted"}`)
	if !strings.Contains(aborted, `"attempt":1`) {
		t.Fatalf("aborted output = %q, want attempt 1", aborted)
	}

	pending := runEvalOK(t, []string{evalPending, statePath}, "")
	if !strings.Contains(pending, `"id":"a1"`) || !strings.Contains(pending, `"id":"a2"`) {
		t.Fatalf("pending = %q, want a1 and a2", pending)
	}

	retry := runEvalOK(t, []string{evalRecordRun, statePath},
		`{"runId":"r1","assignmentId":"a1","status":"completed"}`)
	if !strings.Contains(retry, `"attempt":2`) {
		t.Fatalf("retry output = %q, want attempt 2", retry)
	}

	pending = runEvalOK(t, []string{evalPending, statePath}, "")
	if strings.Contains(pending, `"id":"a1"`) || !strings.Contains(pending, `"id":"a2"`) {
		t.Fatalf("pending after retry = %q, want only a2", pending)
	}

	runEvalOK(
		t,
		[]string{"record-repeat", statePath},
		`{"assignmentId":"a1","runId":"r1","judgeVersion":"jv1","blindId":"b1","rawScore":0.9,"repeat":1,"blinded":true}`,
	)
	runEvalOK(
		t,
		[]string{"record-repeat", statePath},
		`{"assignmentId":"a1","runId":"r1","judgeVersion":"jv1","blindId":"b1","rawScore":0.7,"repeat":2,"blinded":true}`,
	)

	verdict := runEvalOK(t, []string{evalJudge, statePath, "r1"}, "")
	if !strings.Contains(verdict, `"assignmentId":"a1"`) || !strings.Contains(verdict, `"passed":true`) {
		t.Fatalf("verdict = %q, want passing verdict for a1", verdict)
	}

	exported := runEvalOK(t, []string{"export", statePath}, "")
	exportPath := filepath.Join(dir, "export.json")

	err := os.WriteFile(exportPath, []byte(exported), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	rerun := runEvalOK(t, []string{evalRerun, exportPath}, "")
	if !strings.Contains(rerun, `"assignmentId":"a1"`) || !strings.Contains(rerun, `"runId":"r1"`) ||
		!strings.Contains(rerun, `"passed":true`) {
		t.Fatalf("rerun = %q, want reproduced verdict", rerun)
	}

	assertEvalErrors(t, dir, plan, exported)
}
