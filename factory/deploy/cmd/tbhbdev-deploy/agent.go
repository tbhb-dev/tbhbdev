// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"crypto/ed25519"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/files"
)

var pinnedImage = regexp.MustCompile(`^[a-z0-9][a-z0-9._:/-]*@sha256:[a-f0-9]{64}$`)

var client = http.Client{Timeout: 10 * time.Second}

type config struct {
	Environment string            `json:"environment"`
	Key         ed25519.PublicKey `json:"key"`
	LockURL     string            `json:"lock_url"`
	Listen      string            `json:"listen"`
	Compose     map[string]string `json:"compose"`
	Checks      map[string]string `json:"checks"`
}

type signedLock struct {
	Payload   []byte `json:"payload"`
	Signature []byte `json:"signature"`
}

type agent struct {
	config
	docker      func(image string, args ...string) ([]byte, error)
	now         func() time.Time
	last        string
	rejectedDir string
}

type result struct {
	Image string `json:"image,omitempty"`
	Check string `json:"check"`
}

type rollout struct {
	Results  map[string]result
	Rejected map[string]bool
	Pending  *deployment
	Receipts []pendingReceipt
	Last     string `json:"last,omitempty"`
}

type pendingReceipt struct {
	Step                deployment
	Outcome, FinishedAt string
}

type deployment struct {
	Name, Image, Previous, Rejection, Failure string
	Environment, StartedAt                    string
	Rehearsal                                 bool
	Attempt                                   int
	Meta                                      rolloutMeta
}

func (a *agent) load() (rollout, error) {
	state := rollout{Results: map[string]result{}, Rejected: map[string]bool{}}
	data, err := os.ReadFile(filepath.Join(a.rejectedDir, "status.json"))
	if os.IsNotExist(err) {
		err = nil
	} else if err == nil {
		err = json.Unmarshal(data, &state)
	}
	return state, err
}

func (a *agent) save(state rollout) error {
	data, err := json.Marshal(state)
	if err != nil {
		return err
	}
	// Only the reconciliation loop writes. Status readers see the whole snapshot.
	return files.WriteAtomic(filepath.Join(a.rejectedDir, "status.json"), data, 0o600)
}

func (a *agent) clock() string {
	now := time.Now
	if a.now != nil {
		now = a.now
	}
	return now().UTC().Format(time.RFC3339)
}

func (a *agent) handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /v1/applied", a.serveApplied)
	mux.HandleFunc("GET /v1/receipts", a.serveReceipts)
	return mux
}

func (a *agent) serveApplied(w http.ResponseWriter, _ *http.Request) {
	state, err := a.load()
	if err != nil {
		http.Error(w, "read rollout status", http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(state.Results)
}

func (a *agent) serveReceipts(w http.ResponseWriter, _ *http.Request) {
	receipts, _, _, err := scanReceipts(filepath.Join(a.rejectedDir, "receipts.jsonl"))
	if err != nil {
		http.Error(w, "read rollout receipts", http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(receipts)
}

func (a *agent) validateLock(lock lockPayload) (int, map[string]rolloutMeta, error) {
	if lock.Environment != a.Environment {
		return 0, nil, fmt.Errorf("lock environment %q does not match %q", lock.Environment, a.Environment)
	}
	if lock.Attempt < 0 {
		return 0, nil, fmt.Errorf("attempt %d must not be negative", lock.Attempt)
	}
	attempt := max(lock.Attempt, 1)
	metas := make(map[string]rolloutMeta, len(lock.Images))
	for _, component := range rolloutOrder(lock.Images) {
		switch {
		case !pinnedImage.MatchString(lock.Images[component]):
			return 0, nil, fmt.Errorf("component %q has an image not pinned by digest", component)
		case a.Compose[component] == "":
			return 0, nil, fmt.Errorf("component %q has no compose file in the agent configuration", component)
		case component != "db" && a.Checks[component] == "":
			return 0, nil, fmt.Errorf("component %q has no check URL in the agent configuration", component)
		}
		meta, err := validateRolloutMeta(lock.Rollouts[component])
		if err != nil {
			return 0, nil, fmt.Errorf("component %q: %w", component, err)
		}
		metas[component] = meta
	}
	return attempt, metas, nil
}

func (a *agent) flushReceipts(state *rollout) error {
	for _, r := range state.Receipts {
		if err := recordReceipt(a.rejectedDir, r.Step, r.Outcome, r.FinishedAt); err != nil {
			return fmt.Errorf("record receipt %s: %w", r.Step.Name, err)
		}
	}
	if len(state.Receipts) == 0 {
		return nil
	}
	state.Receipts = nil
	return a.save(*state)
}

func (a *agent) reconcile() error {
	state, err := a.load()
	if err != nil {
		return fmt.Errorf("read rollout state: %w", err)
	}
	if err := a.flushReceipts(&state); err != nil {
		return err
	}
	if state.Pending != nil {
		return a.rollback(state)
	}
	var signed signedLock
	if err := get(a.LockURL, &signed); err != nil {
		return err
	}
	if !ed25519.Verify(a.Key, signed.Payload, signed.Signature) {
		return fmt.Errorf("invalid lock signature")
	}
	lockDigest := files.Digest(signed.Payload)
	if a.last == lockDigest || state.Last == lockDigest {
		a.last = lockDigest
		return nil
	}
	var lock lockPayload
	if err := json.Unmarshal(signed.Payload, &lock); err != nil {
		return err
	}
	attempt, metas, err := a.validateLock(lock)
	if err != nil {
		return err
	}
	if state.Rejected[lockDigest] {
		return nil
	}
	// Empty directories from older agents still reject their locks.
	if _, err := os.Stat(filepath.Join(a.rejectedDir, lockDigest)); !os.IsNotExist(err) {
		return err
	}
	var plan []deployment
	for _, name := range rolloutOrder(lock.Images) {
		image := lock.Images[name]
		ref, err := a.currentImage(name, image)
		if err != nil {
			return fmt.Errorf("discover %s: %w", name, err)
		}
		plan = append(plan, deployment{
			Name: name, Image: image, Previous: ref, Rejection: lockDigest, Failure: "rollout interrupted",
			Environment: lock.Environment, Rehearsal: lock.Rehearsal, Attempt: attempt, Meta: metas[name],
		})
	}
	for _, step := range plan {
		step.StartedAt = a.clock()
		// Save the rollback target before Compose can replace the running image.
		a.last, state.Last, state.Pending = "", "", &step
		if err := a.save(state); err != nil {
			return err
		}
		if err := a.apply(step.Name, step.Image); err != nil {
			step.Failure = err.Error()
			state.Results[step.Name] = result{Check: step.Failure}
			saveErr := a.save(state)
			return fmt.Errorf("apply %s: %w", step.Name, errors.Join(err, saveErr, a.rollback(state)))
		}
		prevResult := state.Results[step.Name]
		state.Results[step.Name] = result{Image: step.Image, Check: "passed"}
		state.Pending = nil
		unchanged := step.Previous == step.Image || (step.Name == "db" && prevResult == result{Image: step.Image, Check: "passed"})
		if step.Environment == "prd" && !step.Rehearsal && !unchanged {
			state.Receipts = append(state.Receipts, pendingReceipt{Step: step, Outcome: "succeeded", FinishedAt: a.clock()})
		}
		if err := a.save(state); err != nil {
			return err
		}
		if err := a.flushReceipts(&state); err != nil {
			return err
		}
	}
	a.last = lockDigest
	state.Last = lockDigest
	return a.save(state)
}

// rolloutOrder lists every component of the lock: the dqt and prd components in
// dependency order, then any other component, such as an hzl service, by name.
func rolloutOrder(images map[string]string) []string {
	var order, others []string
	for _, name := range []string{"db", "api", "workflows", "events", "frontend", "web"} {
		if _, ok := images[name]; ok {
			order = append(order, name)
		}
	}
	for name := range images {
		if !slices.Contains(order, name) {
			others = append(others, name)
		}
	}
	slices.Sort(others)
	return append(order, others...)
}

func (a *agent) compose(name, image string, args ...string) ([]byte, error) {
	return a.docker(image, append([]string{"compose", "-f", a.Compose[name]}, args...)...)
}

func (a *agent) currentImage(name, image string) (string, error) {
	containers, err := a.compose(name, image, "ps", "--all", "--quiet", name)
	id := strings.TrimSpace(string(containers))
	if err != nil || id == "" {
		return "", err
	}
	ref, err := a.docker(image, "inspect", "--format", "{{.Config.Image}}", id)
	return strings.TrimSpace(string(ref)), err
}

func (a *agent) up(name, image string) error {
	args := []string{"up", "--wait"}
	// Web publishes the selected image's files before starting its server.
	if name != "web" {
		args = append(args, "--no-deps")
	}
	_, err := a.compose(name, image, append(args, name)...)
	return err
}

func (a *agent) apply(name, image string) error {
	if name == "db" {
		// Compose starts db as a dependency and waits for its successful exit before check.
		_, err := a.compose(name, image, "run", "--rm", "check")
		return err
	}
	if err := a.up(name, image); err != nil {
		return err
	}
	return get(a.Checks[name], nil)
}

func (a *agent) rollback(state rollout) error {
	step := state.Pending
	previous := step.Previous
	if step.Name == "db" {
		previous = ""
	}
	var err error
	if previous == "" {
		_, err = a.compose(step.Name, step.Image, "rm", "--stop", "--force", step.Name)
	} else {
		err = a.up(step.Name, previous)
	}
	if err != nil {
		err = fmt.Errorf("restore %s: %w", step.Name, err)
	}
	if recErr := recordReceipt(a.rejectedDir, *step, "failed", a.clock()); recErr != nil {
		err = errors.Join(err, fmt.Errorf("record receipt %s: %w", step.Name, recErr))
	}
	if err == nil {
		state.Results[step.Name] = result{Image: previous, Check: step.Failure}
		state.Rejected[step.Rejection], state.Pending = true, nil
	} else {
		state.Results[step.Name] = result{Check: step.Failure + "; " + err.Error()}
	}
	return errors.Join(err, a.save(state))
}

func get(url string, target any) error {
	resp, err := client.Get(url)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode < http.StatusOK || resp.StatusCode >= http.StatusMultipleChoices {
		return fmt.Errorf("GET %s: %s", url, resp.Status)
	}
	if target != nil {
		return json.NewDecoder(io.LimitReader(resp.Body, 1<<20)).Decode(target)
	}
	return nil
}
