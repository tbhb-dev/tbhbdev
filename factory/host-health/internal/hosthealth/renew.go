// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"os"
	"path/filepath"
	"time"
)

const (
	// renewRetry is the wait after a renewal that failed.
	renewRetry = 10 * time.Minute
	// renewTimeout bounds one call to the renew endpoint.
	renewTimeout = time.Minute
	// maxChain bounds the renewed chain that the worker reads.
	maxChain = 64 << 10
)

var errRenewStatus = errors.New("the renew endpoint refused the request")

// renewalTime is the point at two-thirds of the lifetime of the leaf.
func renewalTime(leaf *x509.Certificate) time.Time {
	return leaf.NotBefore.Add(leaf.NotAfter.Sub(leaf.NotBefore) * 2 / 3)
}

// renewLoop renews the leaf at two-thirds of its lifetime until ctx ends. A
// leaf that is already past that point renews at once. A failed renewal
// retries after renewRetry and keeps the old leaf in place.
func renewLoop(ctx context.Context, logger *slog.Logger, cfg config) {
	wait := renewDelay(ctx, logger, cfg)

	for {
		timer := time.NewTimer(wait)

		select {
		case <-ctx.Done():
			timer.Stop()

			return
		case <-timer.C:
		}

		err := renewOnce(ctx, logger, cfg, time.Now())
		if err != nil {
			logger.WarnContext(ctx, "renewing the client certificate failed", "error", err)

			wait = renewRetry

			continue
		}

		wait = renewDelay(ctx, logger, cfg)
	}
}

// renewDelay logs the expiry of the leaf in the file and returns the wait until its renewal.
func renewDelay(ctx context.Context, logger *slog.Logger, cfg config) time.Duration {
	data, err := os.ReadFile(cfg.tlsCert)
	if err == nil {
		var chain []*x509.Certificate

		chain, err = parseChain(data)
		if err == nil {
			due := renewalTime(chain[0])
			logger.InfoContext(ctx, "client certificate loaded", "expires", chain[0].NotAfter, "renewal", due)

			return max(time.Until(due), 0)
		}
	}

	logger.WarnContext(ctx, "reading the client certificate failed", "error", err)

	return renewRetry
}

// renewOnce asks the renew endpoint for a new chain, authenticated with the
// current leaf. It writes the chain over the leaf file only when the chain
// verifies against the root alone and matches the key.
func renewOnce(ctx context.Context, logger *slog.Logger, cfg config, now time.Time) error {
	roots, err := loadRoots(certConfig{root: cfg.renewRoot})
	if err != nil {
		return err
	}

	pair, err := tls.LoadX509KeyPair(cfg.tlsCert, cfg.tlsKey)
	if err != nil {
		return fmt.Errorf("load the client key pair: %w", err)
	}

	body, err := requestChain(ctx, cfg.renewURL, roots, pair)
	if err != nil {
		return err
	}

	chain, err := parseChain(body)
	if err == nil {
		err = verifyChain(chain, roots, cfg.host, now)
	}

	if err != nil {
		return fmt.Errorf("discard the renewed chain: %w", err)
	}

	err = matchKey(body, cfg.tlsKey)
	if err != nil {
		return fmt.Errorf("discard the renewed chain: %w", err)
	}

	err = replaceFile(cfg.tlsCert, body)
	if err != nil {
		return err
	}

	logger.InfoContext(ctx, "client certificate renewed", "expires", chain[0].NotAfter)

	return nil
}

// requestChain posts to the renew endpoint with pair as the client certificate
// and returns the PEM chain that it answers with.
func requestChain(ctx context.Context, endpoint string, roots *x509.CertPool, pair tls.Certificate) ([]byte, error) {
	ctx, cancel := context.WithTimeout(ctx, renewTimeout)
	defer cancel()

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, http.NoBody)
	if err != nil {
		return nil, fmt.Errorf("build the renew request: %w", err)
	}

	transport := http.DefaultTransport.(*http.Transport).Clone() //nolint:forcetypeassert // The default is a *http.Transport.
	transport.TLSClientConfig = &tls.Config{
		MinVersion: tls.VersionTLS12, RootCAs: roots, Certificates: []tls.Certificate{pair},
	}

	defer transport.CloseIdleConnections()

	client := http.Client{Transport: transport}

	resp, err := client.Do(req)
	if err != nil {
		return nil, fmt.Errorf("call the renew endpoint: %w", err)
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("%w: status %d", errRenewStatus, resp.StatusCode)
	}

	body, err := io.ReadAll(io.LimitReader(resp.Body, maxChain))
	if err != nil {
		return nil, fmt.Errorf("read the renewed chain: %w", err)
	}

	return body, nil
}

// matchKey checks that the chain belongs to the key in keyFile.
func matchKey(chainPEM []byte, keyPath string) error {
	keyPEM, err := os.ReadFile(keyPath)
	if err != nil {
		return fmt.Errorf("read the client key: %w", err)
	}

	_, err = tls.X509KeyPair(chainPEM, keyPEM)
	if err != nil {
		return fmt.Errorf("match the client key: %w", err)
	}

	return nil
}

// replaceFile swaps the content of path in one rename, so a reader sees the old file or the new one.
func replaceFile(path string, data []byte) error {
	tmp, err := os.CreateTemp(filepath.Dir(path), filepath.Base(path)+".*")
	if err != nil {
		return fmt.Errorf("create the new leaf file: %w", err)
	}

	_, err = tmp.Write(data)
	if err == nil {
		err = tmp.Sync()
	}

	closeErr := tmp.Close()

	if err == nil {
		err = closeErr
	}

	if err == nil {
		err = os.Rename(tmp.Name(), path)
	}

	if err != nil {
		_ = os.Remove(tmp.Name())

		return fmt.Errorf("replace the leaf file: %w", err)
	}

	return nil
}
