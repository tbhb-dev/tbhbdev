// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/support/files"
)

const receiptSchemaVersion = 1

type lockPayload struct {
	Environment string                 `json:"environment"`
	Rehearsal   bool                   `json:"rehearsal,omitempty"`
	Attempt     int                    `json:"attempt,omitempty"`
	Images      map[string]string      `json:"images"`
	Rollouts    map[string]rolloutMeta `json:"rollouts,omitempty"`
}

type rolloutMeta struct {
	Commits      []string `json:"commits,omitempty"`
	Purpose      string   `json:"purpose,omitempty"`
	Intervention string   `json:"intervention,omitempty"`
	Incident     string   `json:"incident,omitempty"`
}

type rolloutReceipt struct {
	V                   int      `json:"v"`
	ID                  string   `json:"id"`
	Service             string   `json:"service"`
	Digest              string   `json:"digest"`
	Attempt             int      `json:"attempt"`
	IncludedCommits     []string `json:"included_commits"`
	StartedAt           string   `json:"started_at"`
	FinishedAt          string   `json:"finished_at"`
	RolloutTime         string   `json:"rollout_time,omitempty"`
	Outcome             string   `json:"outcome"`
	Purpose             string   `json:"purpose"`
	Intervention        string   `json:"intervention,omitempty"`
	Incident            string   `json:"incident,omitempty"`
	VerifiedRestoreTime string   `json:"verified_restore_time,omitempty"`
}

func normalizeAttempt(attempt int) (int, error) {
	if attempt < 0 {
		return 0, fmt.Errorf("attempt %d must not be negative", attempt)
	}
	if attempt == 0 {
		return 1, nil
	}
	return attempt, nil
}

func validateRolloutMeta(meta rolloutMeta) (rolloutMeta, error) {
	meta.Purpose, meta.Intervention, meta.Incident = strings.TrimSpace(meta.Purpose), strings.TrimSpace(meta.Intervention), strings.TrimSpace(meta.Incident)
	commits := make([]string, 0, len(meta.Commits))
	for _, c := range meta.Commits {
		if t := strings.TrimSpace(c); t != "" {
			commits = append(commits, t)
		}
	}
	slices.Sort(commits)
	meta.Commits = slices.Compact(commits)
	if meta.Purpose == "" {
		meta.Purpose = "rollout"
	}
	switch {
	case meta.Purpose == "rollout" && (meta.Intervention != "" || meta.Incident != ""):
		return rolloutMeta{}, errors.New("rollout purpose must not set intervention or incident")
	case meta.Purpose == "remedial" && (meta.Intervention == "" || meta.Incident == ""):
		return rolloutMeta{}, errors.New("remedial rollout requires intervention and incident")
	case meta.Purpose != "rollout" && meta.Purpose != "remedial":
		return rolloutMeta{}, fmt.Errorf("unknown rollout purpose %q", meta.Purpose)
	}
	return meta, nil
}

func receiptKey(rec rolloutReceipt) string {
	commits := rec.IncludedCommits
	if commits == nil {
		commits = []string{}
	}
	raw, _ := json.Marshal([]any{rec.V, rec.Service, rec.Digest, rec.Attempt, commits, rec.Purpose, rec.Intervention, rec.Incident, rec.Outcome})
	return files.Digest(raw)
}

func recordReceipt(dir string, step deployment, outcome, finishedAt string) (retErr error) {
	if step.Environment != "prd" || step.Rehearsal {
		return nil
	}
	attempt, err := normalizeAttempt(step.Attempt)
	if err != nil {
		return err
	}
	meta, err := validateRolloutMeta(step.Meta)
	if err != nil {
		return err
	}
	digest := step.Image
	if _, d, ok := strings.Cut(step.Image, "@"); ok {
		digest = d
	}
	if step.StartedAt == "" {
		step.StartedAt = finishedAt
	}
	rec := rolloutReceipt{
		V: receiptSchemaVersion, Service: step.Name, Digest: digest,
		Attempt: attempt, IncludedCommits: meta.Commits, StartedAt: step.StartedAt,
		FinishedAt: finishedAt, Outcome: outcome, Purpose: meta.Purpose,
		Intervention: meta.Intervention, Incident: meta.Incident,
	}
	if outcome == "succeeded" {
		rec.RolloutTime = finishedAt
		if meta.Purpose == "remedial" {
			rec.VerifiedRestoreTime = finishedAt
		}
	}
	lock, err := files.Acquire(filepath.Join(dir, "receipts.lock"))
	if err != nil {
		return err
	}
	defer func() { retErr = errors.Join(retErr, lock.Release()) }()
	path := filepath.Join(dir, "receipts.jsonl")
	existing, err := readReceipts(path)
	if err != nil {
		return err
	}
	key, lastKey, count := receiptKey(rec), "", 0
	for _, c := range existing {
		if c.Service == rec.Service {
			lastKey = receiptKey(c)
			if lastKey == key {
				count++
			}
		}
	}
	if lastKey == key {
		return nil
	}
	idRaw, _ := json.Marshal([]any{key, count})
	rec.ID = files.Digest(idRaw)
	line, err := json.Marshal(rec)
	if err != nil {
		return err
	}
	f, err := os.OpenFile(path, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	_, writeErr := f.Write(append(line, '\n'))
	return errors.Join(writeErr, f.Sync(), f.Close())
}

func readReceipts(path string) ([]rolloutReceipt, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		if os.IsNotExist(err) {
			return []rolloutReceipt{}, nil
		}
		return nil, err
	}
	out, seen := []rolloutReceipt{}, map[string]bool{}
	for line := range strings.SplitSeq(string(data), "\n") {
		if strings.TrimSpace(line) == "" {
			continue
		}
		var rec rolloutReceipt
		if err := json.Unmarshal([]byte(line), &rec); err != nil {
			return nil, err
		}
		if rec.V <= 0 || rec.V > receiptSchemaVersion {
			return nil, fmt.Errorf("receipt version %d exceeds supported %d", rec.V, receiptSchemaVersion)
		}
		if !seen[rec.ID] {
			seen[rec.ID] = true
			if rec.IncludedCommits == nil {
				rec.IncludedCommits = []string{}
			}
			out = append(out, rec)
		}
	}
	return out, nil
}
