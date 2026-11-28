// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package redelivery supports GitHub webhook redelivery.
package redelivery

import (
	"bytes"
	"cmp"
	"crypto/rsa"
	"crypto/x509"
	"encoding/pem"
	"errors"
	"fmt"
	"io/fs"
	"log/slog"
	"net/http"
	"os"
	"strings"
	"time"
)

const redacted = "[redacted]"

// Options configures GitHub App authentication. An empty BaseURL uses
// https://api.github.com. A nil HTTPClient uses http.DefaultClient, and a nil
// Now uses time.Now.
type Options struct {
	HTTPClient     *http.Client
	Now            func() time.Time
	AppID          string
	KeyFile        string
	BaseURL        string
	InstallationID int64
}

// Client exchanges GitHub App credentials for installation tokens.
type Client struct {
	key     *rsa.PrivateKey
	cache   *tokenCache
	path    string
	options Options
}

type tokenCache struct {
	token installationToken
}

type installationToken struct {
	ExpiresAt time.Time `json:"expires_at"` //nolint:tagliatelle // GitHub names this field expires_at.
	Token     string    `json:"token"`
}

func (installationToken) String() string       { return redacted }
func (installationToken) GoString() string     { return redacted }
func (installationToken) LogValue() slog.Value { return slog.StringValue(redacted) }

// NewClient loads the RSA private key from disk once.
//
//nolint:err113 // Key diagnostics report the configured path and discard parser and system details.
func NewClient(options Options) (*Client, error) {
	data, err := os.ReadFile(options.KeyFile)
	if errors.Is(err, fs.ErrNotExist) {
		return nil, fmt.Errorf("read GitHub App key %s: %w", options.KeyFile, fs.ErrNotExist)
	}

	if err != nil {
		return nil, fmt.Errorf("read GitHub App key %s", options.KeyFile)
	}

	key := parseKey(data)
	if key == nil {
		return nil, fmt.Errorf("parse GitHub App RSA key %s", options.KeyFile)
	}

	if options.Now == nil {
		options.Now = time.Now
	}

	client := *cmp.Or(options.HTTPClient, http.DefaultClient)
	// An installation JWT is only sent to the configured token endpoint.
	client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }

	options.HTTPClient = &client
	options.BaseURL = strings.TrimRight(cmp.Or(options.BaseURL, "https://api.github.com"), "/")

	return &Client{
		key: key, cache: new(tokenCache), options: options,
		path: fmt.Sprintf("/app/installations/%d/access_tokens", options.InstallationID),
	}, nil
}

// String redacts credentials in formatted output.
func (Client) String() string { return redacted }

// GoString redacts credentials in Go-syntax output.
func (Client) GoString() string { return redacted }

// LogValue redacts credentials in structured logs.
func (Client) LogValue() slog.Value { return slog.StringValue(redacted) }

func parseKey(data []byte) *rsa.PrivateKey {
	block, rest := pem.Decode(data)
	if block == nil || len(bytes.TrimSpace(rest)) != 0 || len(block.Headers) != 0 {
		return nil
	}

	switch block.Type {
	case "RSA PRIVATE KEY":
		//nolint:errcheck // The parser returns a nil key on failure, and the error may include key details.
		key, _ := x509.ParsePKCS1PrivateKey(block.Bytes)

		return key
	case "PRIVATE KEY":
		//nolint:errcheck // A failed parse or a non-RSA key produces a nil RSA key below.
		key, _ := x509.ParsePKCS8PrivateKey(block.Bytes)
		//nolint:errcheck // A non-RSA key is rejected by returning nil.
		rsaKey, _ := key.(*rsa.PrivateKey)

		return rsaKey
	}

	return nil
}
