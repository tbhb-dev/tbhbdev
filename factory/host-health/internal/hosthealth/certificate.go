// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"errors"
	"flag"
	"fmt"
	"io"
	"io/fs"
	"net/url"
	"os"
	"path/filepath"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/output"
)

const (
	keyFile   = "client.key"
	leafFile  = "client.crt"
	certBlock = "CERTIFICATE"

	// States that certificate status prints.
	stateValid   = "valid"
	stateMissing = "missing"
	stateExpired = "expired"
	stateWrong   = "wrong"

	certUsage = "usage: host-health certificate status -host NAME -state-dir DIR -root FILE"
)

var (
	errNoChain   = errors.New("the file carries no certificate")
	errWrongHost = errors.New("the leaf does not carry the URI of the host")
)

type certConfig struct {
	host     string
	stateDir string
	root     string
}

// runStatus runs the certificate status leaf: it prints one state word.
func runStatus(args []string, writer output.Writer) int {
	var cfg certConfig

	flags := flag.NewFlagSet("host-health", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	flags.StringVar(&cfg.host, "host", "", "host name in the URI of the leaf")
	flags.StringVar(&cfg.stateDir, "state-dir", "", "folder of the client key and leaf")
	flags.StringVar(&cfg.root, "root", "", "PEM file of the only root that the chain verifies against")

	err := flags.Parse(args)
	if err != nil || flags.NArg() != 0 || cfg.host == "" || cfg.stateDir == "" || cfg.root == "" {
		_ = writer.Progress(certUsage) //nolint:errcheck // The usage exit code takes precedence.

		return exitUsage
	}

	roots, err := loadRoots(cfg.root)
	if err == nil {
		var state string

		state, err = leafState(cfg, roots, time.Now())
		_ = writer.Result(state, nil) //nolint:errcheck // The exit code reflects certificate status.
	}

	if err != nil {
		//nolint:errcheck // The underlying failure determines the exit code.
		_ = writer.Diagnostic(fmt.Errorf("host-health: %w", err))

		return exitFailure
	}

	return exitOK
}

func loadRoots(path string) (*x509.CertPool, error) {
	data, err := os.ReadFile(filepath.Clean(path))
	if err != nil {
		return nil, fmt.Errorf("read the root: %w", err)
	}

	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(data) {
		return nil, fmt.Errorf("%w: %s", errNoCertificate, path)
	}

	return roots, nil
}

// leafState names the state of the leaf in the state folder.
func leafState(cfg certConfig, roots *x509.CertPool, now time.Time) (string, error) {
	leafPEM, leafErr := os.ReadFile(filepath.Join(cfg.stateDir, leafFile))
	keyPEM, keyErr := os.ReadFile(filepath.Join(cfg.stateDir, keyFile))

	if errors.Is(leafErr, fs.ErrNotExist) || errors.Is(keyErr, fs.ErrNotExist) {
		return stateMissing, nil
	}

	err := errors.Join(leafErr, keyErr)
	if err != nil {
		return "", fmt.Errorf("read the key and leaf: %w", err)
	}

	return pairState(cfg, roots, leafPEM, keyPEM, now), nil
}

// pairState names the state of a leaf and key that both exist. Anything that
// stops the pair from verifying, except the end of its life, is wrong.
func pairState(cfg certConfig, roots *x509.CertPool, leafPEM, keyPEM []byte, now time.Time) string {
	_, err := tls.X509KeyPair(leafPEM, keyPEM)
	if err != nil {
		return stateWrong
	}

	chain, err := parseChain(leafPEM)
	if err == nil {
		err = verifyChain(chain, roots, cfg.host, now)
	}

	var invalid x509.CertificateInvalidError

	switch {
	case err == nil:
		return stateValid
	case errors.As(err, &invalid) && invalid.Reason == x509.Expired:
		return stateExpired
	default:
		return stateWrong
	}
}

// hostURI is the one URI of a host.
func hostURI(host string) *url.URL {
	var uri url.URL

	uri.Scheme, uri.Host, uri.Path = "spiffe", taskQueue, "/host/"+host

	return &uri
}

func parseChain(data []byte) ([]*x509.Certificate, error) {
	var chain []*x509.Certificate

	for block, rest := pem.Decode(data); block != nil; block, rest = pem.Decode(rest) {
		if block.Type != certBlock {
			continue
		}

		cert, err := x509.ParseCertificate(block.Bytes)
		if err != nil {
			return nil, fmt.Errorf("parse a certificate: %w", err)
		}

		chain = append(chain, cert)
	}

	if len(chain) == 0 {
		return nil, errNoChain
	}

	return chain, nil
}

// verifyChain checks the leaf, then its intermediates, against the roots alone
// and checks that the leaf carries the URI of the host.
func verifyChain(chain []*x509.Certificate, roots *x509.CertPool, host string, now time.Time) error {
	var options x509.VerifyOptions

	options.Roots, options.Intermediates, options.CurrentTime = roots, x509.NewCertPool(), now
	options.KeyUsages = []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth}

	for _, cert := range chain[1:] {
		options.Intermediates.AddCert(cert)
	}

	_, err := chain[0].Verify(options)
	if err != nil {
		return fmt.Errorf("verify the chain against the root: %w", err)
	}

	if len(chain[0].URIs) != 1 || chain[0].URIs[0].String() != hostURI(host).String() {
		return errWrongHost
	}

	return nil
}
