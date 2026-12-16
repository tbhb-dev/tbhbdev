// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
)

const (
	evalCommand      = "evaluation"
	evalFreeze       = "freeze"
	evalPending      = "pending"
	evalRerun        = "rerun"
	evalRecordRun    = "record-run"
	evalRecordRepeat = "record-repeat"
	evalJudge        = "judge"
	evalExport       = "export"
	evalPlan         = `{"suiteId":"s1","suiteVersion":"v1","frozenAt":"2026-01-15T00:00:00Z",` +
		`"calibration":{"judgeId":"j1","judgeVersion":"jv1","rubricDigest":"rsha",` +
		`"referenceId":"ref","referenceScore":0.7,"threshold":0.1,"repeats":2,"blinded":true},` +
		`"assignments":[{"id":"a1","taskId":"t1","taskVersion":"tv1","systemId":"sys","systemVersion":"sv1"},` +
		`{"id":"a2","taskId":"t2","taskVersion":"tv1","systemId":"sys","systemVersion":"sv1"}]}`
)

func runEval(t *testing.T, wantOK bool, args []string, stdin, want string) string {
	t.Helper()

	code, stdout, stderr := runCommand(t, append([]string{evalCommand}, args...), stdin)
	if wantOK && (code != 0 || stderr != "" || !strings.Contains(stdout, want)) {
		t.Fatalf("%v exit=%d stdout=%q stderr=%q want=%q", args, code, stdout, stderr, want)
	}

	if !wantOK && (code == 0 || stdout != "" || !strings.Contains(stderr, want)) {
		t.Fatalf("%v exit=%d stdout=%q stderr=%q wantErr=%q", args, code, stdout, stderr, want)
	}

	return stdout
}

func TestEvaluationLifecycleAndReset(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	stateDir := filepath.Join(dir, "sub")
	statePath := filepath.Join(stateDir, "state.json")

	runEval(t, true, []string{evalFreeze, statePath}, evalPlan, `"digest":"`)

	info, err := os.Stat(statePath)
	entries, dirErr := os.ReadDir(stateDir)

	if err != nil || info.Mode().Perm() != 0o600 || dirErr != nil ||
		len(entries) != 1 || entries[0].Name() != "state.json" {
		t.Fatalf("stat=(%v,%v) entries=(%v,%v)", info, err, entries, dirErr)
	}

	runEval(t, false, []string{evalFreeze, statePath}, evalPlan, "already frozen")
	runEval(t, true, []string{evalRecordRun, statePath},
		`{"runId":"r0","assignmentId":"a1","status":"aborted"}`, `"attempt":1`)
	runEval(t, true, []string{evalPending, statePath}, "", `"id":"a1"`)
	runEval(t, true, []string{evalRecordRun, statePath},
		`{"runId":"r1","assignmentId":"a1","status":"completed"}`, `"attempt":2`)

	pending := runEval(t, true, []string{evalPending, statePath}, "", `"id":"a2"`)
	if strings.Contains(pending, `"id":"a1"`) {
		t.Fatalf("pending after completion = %q", pending)
	}

	for _, rep := range []string{
		`{"assignmentId":"a1","runId":"r1","judgeVersion":"jv1","blindId":"b1","rawScore":0.9,"repeat":1,"blinded":true}`,
		`{"assignmentId":"a1","runId":"r1","judgeVersion":"jv1","blindId":"b1","rawScore":0.7,"repeat":2,"blinded":true}`,
	} {
		runEval(t, true, []string{"record-repeat", statePath}, rep, `"assignmentId":"a1"`)
	}

	runEval(t, true, []string{"judge", statePath, "r1"}, "", `"passed":true`)
	exported := runEval(t, true, []string{evalExport, statePath}, "", `"verdicts"`)

	exportPath := filepath.Join(dir, "export.json")
	tamperedPath := filepath.Join(dir, "tampered.json")
	blocker := filepath.Join(dir, "blocker")

	for path, body := range map[string][]byte{
		exportPath:   []byte(exported),
		tamperedPath: []byte(strings.Replace(exported, `"passed": true`, `"passed": false`, 1)),
		blocker:      nil,
	} {
		writeErr := os.WriteFile(path, body, 0o600)
		if writeErr != nil {
			t.Fatal(writeErr)
		}
	}

	runEval(t, true, []string{evalRerun, exportPath}, "", `"passed":true`)
	runEval(t, false, []string{evalRerun, tamperedPath}, "", "does not reproduce")
	runEval(t, false, []string{evalFreeze, filepath.Join(blocker, "state.json")}, evalPlan, "not a directory")
	runEval(t, false, []string{evalPending, filepath.Join(dir, "missing.json")}, "", "read evaluation state")
	runEval(t, false, []string{evalExport, filepath.Join(dir, "missing.json")}, "", "read evaluation state")
	runEval(t, false, []string{evalRerun, filepath.Join(dir, "missing.json")}, "", "read evaluation export")
}

func TestEvaluationKeepsConcurrentAttempts(t *testing.T) {
	t.Parallel()

	const attempts = 16

	statePath := filepath.Join(t.TempDir(), "state.json")
	runEval(t, true, []string{evalFreeze, statePath}, evalPlan, `"digest":"`)

	var workers sync.WaitGroup

	start := make(chan struct{})
	args := []string{evalCommand, evalRecordRun, statePath}

	for attempt := range attempts {
		workers.Go(func() {
			<-start

			body := fmt.Sprintf(`{"runId":"r%d","assignmentId":"a1","status":"aborted"}`, attempt)

			code, _, stderr := runCommand(t, args, body)
			if code != 0 {
				t.Errorf("record attempt %d: %s", attempt, stderr)
			}
		})
	}

	close(start)
	workers.Wait()

	exported := runEval(t, true, []string{evalExport, statePath}, "", `"runs"`)
	resumed := filepath.Join(t.TempDir(), "state.json")

	err := os.WriteFile(resumed, []byte(exported), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	runEval(t, true, []string{evalPending, resumed}, "", `"id":"a2"`)
	runEval(t, true, []string{evalRecordRun, resumed},
		`{"runId":"retry","assignmentId":"a1","status":"completed"}`,
		fmt.Sprintf(`"attempt":%d`, attempts+1))
}

func TestEvaluationRejectsBadInputAndTamperedState(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	statePath := filepath.Join(dir, "state.json")
	runEval(t, true, []string{evalFreeze, statePath}, evalPlan, `"digest":"`)

	runEval(t, false, []string{evalRecordRun, statePath},
		`{"runId":"r1","assignmentId":"a1","status":"completed","extra":1}`, "decode evaluation input")
	runEval(t, false, []string{evalRecordRun, statePath},
		`{"runId":"r1","assignmentId":"a1","status":"completed"}{}`, "decode evaluation input")

	runEval(t, true, []string{evalRecordRun, statePath},
		`{"runId":"r1","assignmentId":"a1","status":"completed"}`, `"attempt":1`)
	runEval(
		t,
		false,
		[]string{evalRecordRepeat, statePath},
		`{"assignmentId":"a1","runId":"r1","judgeVersion":"jv1","blindId":"b1","raw_score":0.9,"repeat":1,"blinded":true}`,
		"decode evaluation input",
	)

	root, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatal(err)
	}

	t.Cleanup(func() {
		closeErr := root.Close()
		if closeErr != nil {
			t.Fatal(closeErr)
		}
	})

	raw, err := root.ReadFile("state.json")
	if err != nil {
		t.Fatal(err)
	}

	tampered := strings.Replace(string(raw), `"threshold": 0.1`, `"threshold": 0.9`, 1)
	if tampered == string(raw) {
		t.Fatal("failed to tamper state threshold")
	}

	tamperedPath := filepath.Join(dir, "tampered.json")

	err = root.WriteFile("tampered.json", []byte(tampered), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	runEval(t, false, []string{evalPending, tamperedPath}, "", "does not reproduce")
	runEval(t, false, []string{evalExport, tamperedPath}, "", "does not reproduce")
	runEval(t, false, []string{evalRecordRun, tamperedPath},
		`{"runId":"r2","assignmentId":"a2","status":"completed"}`, "does not reproduce")
	runEval(
		t,
		false,
		[]string{evalRecordRepeat, tamperedPath},
		`{"assignmentId":"a1","runId":"r1","judgeVersion":"jv1","blindId":"b1","rawScore":0.9,"repeat":1,"blinded":true}`,
		"does not reproduce",
	)
	runEval(t, false, []string{evalJudge, tamperedPath, "r1"}, "", "does not reproduce")

	after, err := root.ReadFile("tampered.json")
	if err != nil {
		t.Fatal(err)
	}

	if string(after) != tampered {
		t.Fatal("tampered state file was modified")
	}
}
