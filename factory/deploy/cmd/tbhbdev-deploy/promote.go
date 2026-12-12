// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/process"
)

const (
	defaultRepository     = "tbhb-dev/tbhbdev"
	defaultSignerWorkflow = "tbhb-dev/tbhbdev/.github/workflows/release-components.yml"
)

// releasesInterval spaces the releases-list requests. GitHub allows 60
// unauthenticated requests per hour, so one request every two minutes stays
// at half of that quota.
const releasesInterval = 2 * time.Minute

type promoteConfig struct {
	KeyFile        string            `json:"key_file"`
	Dir            string            `json:"dir"`
	Listen         string            `json:"listen"`
	ReleasesURL    string            `json:"releases_url"`
	AppliedURL     string            `json:"applied_url"`
	Components     map[string]string `json:"components"`
	Repository     string            `json:"repository,omitempty"`
	SignerWorkflow string            `json:"signer_workflow,omitempty"`
}

type promoter struct {
	promoteConfig
	key          ed25519.PrivateKey
	now          func() time.Time
	verifyDigest func(context.Context, string) error
	// lastReleases is when promoteDqt last requested the releases list.
	lastReleases time.Time
}

type release struct {
	Tag    string `json:"tag_name"`
	Assets []struct {
		Name string `json:"name"`
		URL  string `json:"browser_download_url"`
	}
}

// newPromoter reads the Base64 Ed25519 seed from the key file.
func newPromoter(c promoteConfig) (*promoter, error) {
	data, err := os.ReadFile(c.KeyFile)
	if err != nil {
		return nil, err
	}
	seed, err := base64.StdEncoding.DecodeString(strings.TrimSpace(string(data)))
	if err != nil || len(seed) != ed25519.SeedSize {
		return nil, fmt.Errorf("key file %s must hold a Base64 Ed25519 seed", c.KeyFile)
	}
	if c.Repository == "" {
		c.Repository = defaultRepository
	}
	if c.SignerWorkflow == "" {
		c.SignerWorkflow = defaultSignerWorkflow
	}
	p := &promoter{promoteConfig: c, key: ed25519.NewKeyFromSeed(seed), now: time.Now}
	p.verifyDigest = p.verifyAttestation
	return p, nil
}

func (p *promoter) verifyAttestation(ctx context.Context, image string) error {
	var stderr bytes.Buffer
	err := (process.Runner{}).Run(ctx, process.Command{
		Path: "gh",
		Args: []string{
			"attestation", "verify", "oci://" + image,
			"--repo", p.Repository,
			"--signer-workflow", p.SignerWorkflow,
			"--format", "json",
		},
		Stdout: io.Discard,
		Stderr: &stderr,
	})
	if err != nil {
		return fmt.Errorf("attestation for %s: %w (%s)", image, err, strings.TrimSpace(stderr.String()))
	}
	return nil
}

// promote writes the dqt lock from the newest releases, at most once per
// releasesInterval unless hold-dqt exists, then the prd lock when
// dqt applied every image of its lock and nobody holds prd.
func (p *promoter) promote(ctx context.Context) error {
	return errors.Join(p.promoteDqt(ctx), p.promotePrd(ctx))
}

func (p *promoter) promoteDqt(ctx context.Context) error {
	if held, err := p.held("dqt"); held {
		return err
	}
	if now := p.now(); !p.lastReleases.IsZero() && now.Sub(p.lastReleases) < releasesInterval {
		return nil
	}
	p.lastReleases = p.now()
	var releases []release // newest first
	if err := get(p.ReleasesURL, &releases); err != nil {
		return err
	}
	images := map[string]string{}
	for component, prefix := range p.Components {
		image, err := newestImage(releases, prefix)
		if err != nil {
			return fmt.Errorf("%s: %w", component, err)
		}
		if err := p.verifyDigest(ctx, image); err != nil {
			return fmt.Errorf("%s: %w", component, err)
		}
		images[component] = image
	}
	return p.writeLock("dqt", images)
}

func newestImage(releases []release, prefix string) (string, error) {
	for _, r := range releases {
		if !strings.HasPrefix(r.Tag, prefix+"/v") {
			continue
		}
		for _, asset := range r.Assets {
			if asset.Name != "release-image.json" {
				continue
			}
			var info struct{ Image string }
			if err := get(asset.URL, &info); err != nil {
				return "", err
			}
			if !pinnedImage.MatchString(info.Image) {
				return "", fmt.Errorf("release %s names an unpinned image %q", r.Tag, info.Image)
			}
			return info.Image, nil
		}
		return "", fmt.Errorf("release %s has no release-image.json", r.Tag)
	}
	return "", fmt.Errorf("no release with tag prefix %s/v", prefix)
}

// held reports whether the environment's hold file exists, or the error that
// kept the check from answering.
func (p *promoter) held(environment string) (bool, error) {
	_, err := os.Stat(filepath.Join(p.Dir, "hold-"+environment))
	if os.IsNotExist(err) {
		return false, nil
	}
	return true, err
}

func (p *promoter) promotePrd(ctx context.Context) error {
	if held, err := p.held("prd"); held {
		return err
	}
	data, err := os.ReadFile(filepath.Join(p.Dir, "dqt.json"))
	if err != nil {
		return err
	}
	var signed signedLock
	var lock struct{ Images map[string]string }
	if err := errors.Join(json.Unmarshal(data, &signed), json.Unmarshal(signed.Payload, &lock)); err != nil {
		return err
	}
	for component, image := range lock.Images {
		if err := p.verifyDigest(ctx, image); err != nil {
			return fmt.Errorf("%s: %w", component, err)
		}
	}
	var applied map[string]result
	if err := get(p.AppliedURL, &applied); err != nil {
		return err
	}
	for component, image := range lock.Images {
		if got := applied[component]; got.Image != image || got.Check != "passed" {
			return nil
		}
	}
	// The operator can create hold-prd while the applied request runs, so check
	// again right before publishing.
	if held, err := p.held("prd"); held {
		return err
	}
	return p.writeLock("prd", lock.Images)
}

func (p *promoter) writeLock(environment string, images map[string]string) error {
	payload, err := json.Marshal(map[string]any{"environment": environment, "images": images})
	if err != nil {
		return err
	}
	data, err := json.Marshal(signedLock{Payload: payload, Signature: ed25519.Sign(p.key, payload)})
	if err != nil {
		return err
	}
	path := filepath.Join(p.Dir, environment+".json")
	if err := os.WriteFile(path+".tmp", data, 0600); err != nil {
		return err
	}
	return os.Rename(path+".tmp", path)
}
