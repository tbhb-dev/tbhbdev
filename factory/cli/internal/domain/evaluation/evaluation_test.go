// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package evaluation_test

import (
	"encoding/json"
	"errors"
	"math"
	"strings"
	"testing"
	"time"

	"pgregory.net/rapid"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/evaluation"
)

const (
	assignOne   = "a1"
	assignTwo   = "a2"
	assignThree = "a3"
	sysID       = "sys-a"
)

func makeAssign(id string) evaluation.Assignment {
	return evaluation.Assignment{
		ID: id, TaskID: "t1", TaskVersion: "tv1", SystemID: sysID, SystemVersion: "sv1", SuiteVersion: "",
	}
}

func makeRun(runID, aid string, status evaluation.RunStatus) evaluation.Run {
	return evaluation.Run{RunID: runID, AssignmentID: aid, Status: status, Attempt: 0}
}

func makeRep(aid, runID, blindID string, rep int, score float64) evaluation.JudgeRepeat {
	return evaluation.JudgeRepeat{
		AssignmentID: aid, RunID: runID, JudgeVersion: "jv1",
		BlindID: blindID, RawScore: score, Repeat: rep, Blinded: true,
	}
}

func sampleCal(repeats int) evaluation.Calibration {
	return evaluation.Calibration{
		JudgeID: "j1", JudgeVersion: "jv1", RubricDigest: "rubric-sha",
		ReferenceID: "ref-1", ReferenceScore: 0.7, Threshold: 0.1, Repeats: repeats, Blinded: true,
	}
}

func assertErr(t *testing.T, err, want error) {
	t.Helper()

	if !errors.Is(err, want) {
		t.Fatalf("got %v, want %v", err, want)
	}
}

func TestFreezeAndReset(t *testing.T) {
	t.Parallel()

	var state evaluation.State

	now := time.Unix(1700000000, 0).UTC()

	_, err := state.RecordRun(makeRun("r1", assignOne, evaluation.RunCompleted))
	assertErr(t, err, evaluation.ErrNotFrozen)
	assertErr(t, state.RecordRepeat(makeRep(assignOne, "r1", "b1", 1, 0.8)), evaluation.ErrNotFrozen)

	_, err = state.Pending()
	assertErr(t, err, evaluation.ErrNotFrozen)

	badCal := sampleCal(3)
	badCal.Blinded = false

	assertErr(t, state.Freeze("suite", "v1", badCal, []evaluation.Assignment{makeAssign(assignOne)}, now),
		evaluation.ErrInvalid)

	badAssign := makeAssign(assignOne)
	badAssign.SuiteVersion = "v2"
	assertErr(t, state.Freeze("suite", "v1", sampleCal(3), []evaluation.Assignment{badAssign}, now),
		evaluation.ErrInvalid)

	assigns := []evaluation.Assignment{makeAssign(assignOne), makeAssign(assignTwo), makeAssign(assignThree)}
	assertErr(t, state.Freeze("suite", "v1", sampleCal(3), assigns, now), nil)
	assertErr(t, state.Freeze("suite", "v1", sampleCal(3), assigns[:1], now), evaluation.ErrAlreadyFrozen)

	freshExport, err := state.Export()
	assertErr(t, err, nil)

	if strings.Contains(string(freshExport), "null") {
		t.Fatalf("fresh export contains null: %s", freshExport)
	}

	_, err = state.RecordRun(makeRun("r1a", "missing", evaluation.RunCompleted))
	assertErr(t, err, evaluation.ErrUnknownAssignment)

	_, err = state.RecordRun(makeRun("r1a", assignOne, evaluation.RunFailed))
	assertErr(t, err, nil)

	saved, err := json.Marshal(state)
	assertErr(t, err, nil)

	var restored evaluation.State

	assertErr(t, json.Unmarshal(saved, &restored), nil)

	pending, err := restored.Pending()
	assertErr(t, err, nil)

	run1b, err := restored.RecordRun(makeRun("r1b", assignOne, evaluation.RunCompleted))
	assertErr(t, err, nil)

	if len(pending) != 3 || run1b.Attempt != 2 || restored.Frozen.Assignments[0].SuiteVersion != "v1" {
		t.Fatalf("pending=%d attempt=%d assign=%+v", len(pending), run1b.Attempt, restored.Frozen.Assignments[0])
	}

	assertErr(t, restored.RecordRepeat(makeRep(assignOne, "missing", "b1", 1, 0.8)), evaluation.ErrUnknownRun)
	assertErr(t, restored.RecordRepeat(makeRep(assignTwo, "r1b", "b1", 1, 0.8)), evaluation.ErrUnknownRun)
	assertErr(t, restored.RecordRepeat(makeRep(assignOne, "r1b", sysID, 1, math.NaN())), evaluation.ErrInvalid)

	for idx, score := range []float64{0.8, 0.7, 0.9} {
		assertErr(t, restored.RecordRepeat(makeRep(assignOne, "r1b", "c1", idx+1, score)), nil)
	}

	pending, err = restored.Pending()
	assertErr(t, err, nil)

	if len(pending) != 2 || pending[0].ID != assignTwo || pending[1].ID != assignThree {
		t.Fatalf("pending after completion = %+v", pending)
	}
}

func judgedSampleState(t *testing.T) (evaluation.Verdict, []byte) {
	t.Helper()

	var state evaluation.State

	_, err := state.Export()
	assertErr(t, err, evaluation.ErrNotFrozen)

	assigns := []evaluation.Assignment{makeAssign(assignOne), makeAssign(assignTwo)}
	assertErr(t, state.Freeze("suite", "v1", sampleCal(2), assigns, time.Unix(1700000000, 0).UTC()), nil)

	_, err = state.RecordRun(makeRun("r0", assignOne, evaluation.RunAborted))
	assertErr(t, err, nil)

	_, err = state.RecordRun(makeRun("r1", assignOne, evaluation.RunCompleted))
	assertErr(t, err, nil)

	_, err = state.Judge("r1")
	assertErr(t, err, evaluation.ErrInvalid)

	assertErr(t, state.RecordRepeat(makeRep(assignOne, "r1", "b1", 1, 0.9)), nil)
	assertErr(t, state.RecordRepeat(makeRep(assignOne, "r1", "b1", 2, 0.7)), nil)

	_, err = state.Judge("missing")
	assertErr(t, err, evaluation.ErrUnknownRun)

	verdict, err := state.Judge("r1")
	assertErr(t, err, nil)

	if verdict.AssignmentID != assignOne || !verdict.Passed || math.Abs(verdict.MeanScore-0.8) > 1e-9 {
		t.Fatalf("verdict = %+v", verdict)
	}

	_, err = state.Judge("r1")
	assertErr(t, err, evaluation.ErrInvalid)

	raw, err := state.Export()
	assertErr(t, err, nil)

	return verdict, raw
}

func TestExportRerun(t *testing.T) {
	t.Parallel()

	verdict, raw := judgedSampleState(t)

	verdicts, err := evaluation.Rerun(raw)
	assertErr(t, err, nil)

	if len(verdicts) != 1 || verdicts[0] != verdict {
		t.Fatalf("rerun = %+v, want %+v", verdicts, verdict)
	}

	var restored evaluation.State

	assertErr(t, json.Unmarshal(raw, &restored), nil)

	pending, err := restored.Pending()
	assertErr(t, err, nil)

	if len(restored.Runs) != 2 || restored.Runs[0].Status != evaluation.RunAborted || len(pending) != 1 ||
		pending[0].ID != assignTwo {
		t.Fatalf("runs=%+v pending=%+v", restored.Runs, pending)
	}

	for _, tamper := range []func(*evaluation.State){
		func(st *evaluation.State) { st.Verdicts[0].Passed = false },
		func(st *evaluation.State) { st.JudgeRepeats[0].RawScore = 0.1 },
		func(st *evaluation.State) { st.Frozen.Calibration.Threshold = 0.9 },
		func(st *evaluation.State) { st.Runs[1].AssignmentID = "gone" },
		func(st *evaluation.State) { st.JudgeRepeats[0].Blinded = false },
		func(st *evaluation.State) { st.JudgeRepeats[0].BlindID = sysID },
		func(st *evaluation.State) { st.JudgeRepeats[0].JudgeVersion = "jv2" },
		func(st *evaluation.State) { st.JudgeRepeats[1].Repeat = 1 },
		func(st *evaluation.State) {
			st.Runs = append(st.Runs, makeRun("r1", assignTwo, evaluation.RunAborted))
			st.Runs[2].Attempt = 1
		},
		func(st *evaluation.State) { st.Runs[0].Status = "bogus" },
		func(st *evaluation.State) { st.Runs[0].RunID = "" },
		func(st *evaluation.State) { st.Runs[1].Attempt = 1 },
		func(st *evaluation.State) { st.Verdicts = append(st.Verdicts, st.Verdicts[0]) },
		func(st *evaluation.State) { st.Verdicts[0].AssignmentID = assignTwo },
	} {
		var bad evaluation.State

		assertErr(t, json.Unmarshal(raw, &bad), nil)
		tamper(&bad)

		badRaw, marshalErr := json.Marshal(bad)
		assertErr(t, marshalErr, nil)

		_, err = evaluation.Rerun(badRaw)
		assertErr(t, err, evaluation.ErrMismatch)
	}

	_, err = evaluation.Rerun([]byte("not-json"))
	assertErr(t, err, evaluation.ErrInvalid)
}

func TestTamperedStateRejected(t *testing.T) {
	t.Parallel()

	_, raw := judgedSampleState(t)

	var tampered evaluation.State

	assertErr(t, json.Unmarshal(raw, &tampered), nil)
	tampered.Frozen.Calibration.Threshold = 0.9

	_, err := tampered.Pending()
	assertErr(t, err, evaluation.ErrMismatch)

	_, err = tampered.Export()
	assertErr(t, err, evaluation.ErrMismatch)

	_, err = tampered.RecordRun(makeRun("r2", assignTwo, evaluation.RunCompleted))
	assertErr(t, err, evaluation.ErrMismatch)
	assertErr(t, tampered.RecordRepeat(makeRep(assignTwo, "r2", "b2", 1, 0.8)), evaluation.ErrMismatch)

	_, err = tampered.Judge("r1")
	assertErr(t, err, evaluation.ErrMismatch)

	tampered.Frozen.Calibration.Threshold = 0.1
	tampered.Runs[1].Attempt = 1

	_, err = tampered.Pending()
	assertErr(t, err, evaluation.ErrMismatch)
}

func checkPropertyRun(draw *rapid.T, state *evaluation.State, repeats int, must func(error)) {
	_, err := state.RecordRun(makeRun("r-ok", assignOne, evaluation.RunCompleted))
	must(err)

	for rep := 1; rep <= repeats; rep++ {
		must(state.RecordRepeat(makeRep(assignOne, "r-ok", "blind", rep,
			float64(rapid.IntRange(0, 10).Draw(draw, "score"))/10)))
	}

	verdict, judgeErr := state.Judge("r-ok")
	must(judgeErr)

	if verdict.Passed != (verdict.MeanScore >= 0.7-0.1) {
		draw.Fatalf("unexpected verdict pass=%v for mean=%v", verdict.Passed, verdict.MeanScore)
	}

	exported, exportErr := state.Export()
	must(exportErr)

	got, rerunErr := evaluation.Rerun(exported)
	must(rerunErr)

	if len(got) != 1 || got[0] != verdict {
		draw.Fatalf("rerun=%+v, want %+v", got, verdict)
	}
}

func TestStateProperty(t *testing.T) {
	t.Parallel()

	rapid.Check(t, func(draw *rapid.T) {
		must := func(err error) {
			if err != nil {
				draw.Fatal(err)
			}
		}
		repeats := rapid.IntRange(1, 3).Draw(draw, "repeats")

		var state evaluation.State

		must(state.Freeze("suite", "v1", sampleCal(repeats), []evaluation.Assignment{makeAssign(assignOne)},
			time.Unix(1700000000, 0).UTC()))

		if rapid.Bool().Draw(draw, "didRun") {
			checkPropertyRun(draw, &state, repeats, must)
		}

		raw, err := json.Marshal(state)
		must(err)

		var restored evaluation.State

		must(json.Unmarshal(raw, &restored))

		pending, err := restored.Pending()
		must(err)

		if len(pending) > 1 {
			draw.Fatalf("unexpected pending count %d", len(pending))
		}
	})
}

func FuzzStateJSON(f *testing.F) {
	f.Add([]byte("{}"))
	f.Add([]byte("not-json"))
	f.Add([]byte(`{"frozen":{"digest":"d1","assignments":[]},"runs":[]}`))

	f.Fuzz(func(t *testing.T, data []byte) {
		var state evaluation.State

		err := json.Unmarshal(data, &state)
		if err == nil {
			_, pendErr := state.Pending()
			if pendErr == nil {
				_, exportErr := state.Export()
				if exportErr != nil {
					t.Fatalf("export succeeded pending but failed export: %v", exportErr)
				}
			}
		}

		_, rerunErr := evaluation.Rerun(data)
		if rerunErr != nil {
			return
		}
	})
}
