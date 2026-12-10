// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"crypto/ed25519"
	"encoding/json"
	"expvar"
	"fmt"
	"io"
	"net/http"
	"regexp"
	"strings"
	"time"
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
	docker func(image string, args ...string) ([]byte, error)
	status expvar.Map
	last   string
}

type result struct {
	Image string `json:"image,omitempty"`
	Check string `json:"check"`
}

func (a *agent) serveStatus(w http.ResponseWriter, _ *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	_, _ = io.WriteString(w, a.status.String())
}

func (a *agent) reconcile() error {
	var signed signedLock
	if err := get(a.LockURL, &signed); err != nil {
		return err
	}
	if !ed25519.Verify(a.Key, signed.Payload, signed.Signature) {
		return fmt.Errorf("invalid lock signature")
	}
	if a.last == string(signed.Payload) {
		return nil
	}
	var lock struct {
		Environment string            `json:"environment"`
		Images      map[string]string `json:"images"`
	}
	if err := json.Unmarshal(signed.Payload, &lock); err != nil {
		return err
	}
	if lock.Environment != a.Environment {
		return fmt.Errorf("lock environment %q does not match %q", lock.Environment, a.Environment)
	}
	for component, image := range lock.Images {
		if !pinnedImage.MatchString(image) || a.Compose[component] == "" || (component != "db" && a.Checks[component] == "") {
			return fmt.Errorf("invalid image or missing configuration for %q", component)
		}
	}
	a.last = string(signed.Payload)
	for _, name := range []string{"db", "api", "workflows", "events", "frontend", "web"} {
		if image, ok := lock.Images[name]; ok {
			if err := a.apply(name, image); err != nil {
				return fmt.Errorf("apply %s: %w", name, err)
			}
		}
	}
	return nil
}

func (a *agent) apply(name, image string) error {
	compose := func(ref string, args ...string) ([]byte, error) {
		return a.docker(ref, append([]string{"compose", "-f", a.Compose[name]}, args...)...)
	}
	containers, err := compose(image, "ps", "--all", "--quiet", name)
	if err != nil {
		return err
	}
	previous := ""
	if id := strings.TrimSpace(string(containers)); id != "" {
		ref, err := a.docker(image, "inspect", "--format", "{{.Config.Image}}", id)
		if err != nil {
			return err
		}
		previous = strings.TrimSpace(string(ref))
	}
	up := []string{"up", "--wait", "--no-deps", name}
	_, err = compose(image, up...)
	if err == nil {
		if name == "db" {
			_, err = compose(image, "run", "--rm", "--no-deps", "check")
		} else {
			err = get(a.Checks[name], nil)
		}
	}
	if err == nil {
		a.status.Set(name, expvar.Func(func() any { return result{Image: image, Check: "passed"} }))
		return nil
	}
	var rollback error
	if previous == "" {
		_, rollback = compose(image, "rm", "--stop", "--force", name)
	} else {
		_, rollback = compose(previous, up...)
	}
	if rollback != nil {
		previous = ""
		err = fmt.Errorf("%w; restore previous image: %w", err, rollback)
	}
	a.status.Set(name, expvar.Func(func() any { return result{Image: previous, Check: err.Error()} }))
	return err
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
