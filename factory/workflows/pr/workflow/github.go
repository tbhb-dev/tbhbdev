// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package workflow

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"net/http"
	"net/url"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/contracts"
)

var (
	errGitHubStatus = errors.New("GitHub PR request failed")
	errRepository   = errors.New("invalid PR repository")
)

// GitHubReader reads pull requests using the worker's HTTP client.
type GitHubReader struct {
	Client *http.Client
}

// PRSnapshot contains the GitHub fields used to reconcile a pull request.
type PRSnapshot struct {
	HeadSHA string `json:"headSha"`
	Closed  bool   `json:"closed"`
	Merged  bool   `json:"merged"`
}

// ReadPR fetches the current head and state from GitHub.
func (r *GitHubReader) ReadPR(ctx context.Context, pullRequest contracts.PRID) (PRSnapshot, error) {
	var read PRSnapshot

	if strings.Count(pullRequest.Repository, "/") != 1 || !fs.ValidPath(pullRequest.Repository) {
		return read, fmt.Errorf("%w: %q", errRepository, pullRequest.Repository)
	}

	owner, repository, _ := strings.Cut(pullRequest.Repository, "/")
	endpoint := fmt.Sprintf(
		"https://api.github.com/repos/%s/%s/pulls/%d",
		url.PathEscape(owner), url.PathEscape(repository), pullRequest.Number,
	)

	request, err := http.NewRequestWithContext(ctx, http.MethodGet, endpoint, nil)
	if err != nil {
		return read, fmt.Errorf("prepare PR request: %w", err)
	}

	request.Header.Set("Accept", "application/vnd.github+json")

	response, err := r.Client.Do(request)
	if err != nil {
		return read, fmt.Errorf("request PR: %w", err)
	}

	var pull struct {
		State string `json:"state"`
		Head  struct {
			SHA string `json:"sha"`
		} `json:"head"`
		Merged bool `json:"merged"`
	}

	if response.StatusCode == http.StatusOK {
		err = json.NewDecoder(response.Body).Decode(&pull)
	} else {
		err = fmt.Errorf("%w: HTTP %d", errGitHubStatus, response.StatusCode)
	}

	err = errors.Join(err, response.Body.Close())
	if err != nil {
		return read, fmt.Errorf("read PR: %w", err)
	}

	return PRSnapshot{HeadSHA: pull.Head.SHA, Closed: pull.State == "closed", Merged: pull.Merged}, nil
}
