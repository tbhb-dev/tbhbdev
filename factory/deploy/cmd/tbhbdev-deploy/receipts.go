// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"log"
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
	return max(attempt, 1), nil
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
	if rec.IncludedCommits == nil {
		rec.IncludedCommits = []string{}
	}
	raw, _ := json.Marshal([]any{rec.V, rec.Service, rec.Digest, rec.Attempt, rec.IncludedCommits, rec.Purpose, rec.Intervention, rec.Incident, rec.Outcome})
	return files.Digest(raw)
}

func recordReceipt(dir string, step deployment, outcome, finishedAt string) (retErr error) {
	if step.Environment != "prd" || step.Rehearsal {
		return nil
	}
	var err error
	if step.Attempt, err = normalizeAttempt(step.Attempt); err != nil {
		return err
	}
	if step.Meta, err = validateRolloutMeta(step.Meta); err != nil {
		return err
	}
	digest := step.Image
	if _, d, ok := strings.Cut(step.Image, "@"); ok {
		digest = d
	}
	if step.StartedAt == "" {
		step.StartedAt = finishedAt
	}
	rec := rolloutReceipt{V: receiptSchemaVersion, Service: step.Name, Digest: digest, Attempt: step.Attempt, IncludedCommits: step.Meta.Commits, StartedAt: step.StartedAt, FinishedAt: finishedAt, Outcome: outcome, Purpose: step.Meta.Purpose, Intervention: step.Meta.Intervention, Incident: step.Meta.Incident}
	if outcome == "succeeded" {
		rec.RolloutTime = finishedAt
		if step.Meta.Purpose == "remedial" {
			rec.VerifiedRestoreTime = finishedAt
		}
	}
	lock, err := files.Acquire(filepath.Join(dir, "receipts.lock"))
	if err != nil {
		return err
	}
	defer func() { retErr = errors.Join(retErr, lock.Release()) }()
	path := filepath.Join(dir, "receipts.jsonl")
	existing, truncateTo, needNL, err := scanReceipts(path)
	if err != nil {
		return err
	}
	key, lastKey, count := receiptKey(rec), "", 0
	for _, c := range existing {
		if c.Service == rec.Service {
			if lastKey = receiptKey(c); lastKey == key {
				count++
			}
		}
	}
	if lastKey == key {
		return nil
	}
	if truncateTo >= 0 {
		if err := os.Truncate(path, truncateTo); err != nil {
			return err
		}
	}
	idRaw, _ := json.Marshal([]any{key, count})
	rec.ID = files.Digest(idRaw)
	line, _ := json.Marshal(rec)
	payload := append(line, '\n')
	if needNL {
		payload = append([]byte{'\n'}, payload...)
	}
	f, err := os.OpenFile(path, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	_, writeErr := f.Write(payload)
	return errors.Join(writeErr, f.Sync(), f.Close())
}

func readReceipts(path string) ([]rolloutReceipt, error) {
	out, _, _, err := scanReceipts(path)
	return out, err
}

func scanReceipts(path string) ([]rolloutReceipt, int64, bool, error) {
	data, err := os.ReadFile(path)
	if os.IsNotExist(err) {
		return []rolloutReceipt{}, -1, false, nil
	}
	if err != nil {
		return nil, -1, false, err
	}
	out, seen, offset, truncateTo := []rolloutReceipt{}, map[string]bool{}, int64(0), int64(-1)
	for i := 0; i < len(data); {
		end := len(data)
		if nl := bytes.IndexByte(data[i:], '\n'); nl >= 0 {
			end = i + nl + 1
		}
		if line := strings.TrimSpace(string(data[i:end])); line != "" {
			var rec rolloutReceipt
			if err := json.Unmarshal([]byte(line), &rec); err != nil {
				if strings.TrimSpace(string(data[end:])) == "" {
					log.Printf("skip malformed final receipt line in %s: %v", path, err)
					truncateTo = offset
					break
				}
				return nil, -1, false, err
			}
			if rec.V <= 0 || rec.V > receiptSchemaVersion {
				return nil, -1, false, fmt.Errorf("receipt version %d exceeds supported %d", rec.V, receiptSchemaVersion)
			}
			if !seen[rec.ID] {
				seen[rec.ID] = true
				if rec.IncludedCommits == nil {
					rec.IncludedCommits = []string{}
				}
				out = append(out, rec)
			}
		}
		offset, i = int64(end), end
	}
	return out, truncateTo, truncateTo < 0 && len(data) > 0 && data[len(data)-1] != '\n', nil
}
