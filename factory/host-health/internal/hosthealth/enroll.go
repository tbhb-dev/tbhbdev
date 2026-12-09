// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"bytes"
	"context"
	"crypto"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"encoding/pem"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"time"
)

const (
	certFileName      = "cert.pem"
	keyFileName       = "key.pem"
	pemCertType       = "CERTIFICATE"
	signPath          = "/1.0/sign"
	enrollUsage       = "usage: host-health enroll --ca FILE --ca-url URL --state-dir DIR --token-file FILE --uri URI"
	minChainCerts     = 2
	maxResponseBytes  = 1 << 20
	enrollHTTPTimeout = 30 * time.Second
)

var (
	errEmptyToken     = errors.New("empty token")
	errInvalidURI     = errors.New("invalid URI")
	errInvalidCAURL   = errors.New("invalid CA URL")
	errNoChain        = errors.New("missing intermediate certificate in CA response")
	errKeyMismatch    = errors.New("enrolled certificate does not match generated key")
	errURIMismatch    = errors.New("enrolled certificate does not match requested URI")
	errSignHTTPStatus = errors.New("CA sign request failed")
)

type enrollConfig struct {
	ca        string
	caURL     string
	stateDir  string
	tokenFile string
	uri       string
}

type signRequest struct {
	CSR string `json:"csr"`
	OTT string `json:"ott"`
}

type signResponse struct {
	Cert      string   `json:"crt"`
	CA        string   `json:"ca"`
	CertChain []string `json:"certChain"`
}

func runEnroll(ctx context.Context, args []string, stderr io.Writer) int {
	var cfg enrollConfig

	flags := flag.NewFlagSet("enroll", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	flags.StringVar(&cfg.ca, "ca", "", "PEM file of the trusted root CA")
	flags.StringVar(&cfg.caURL, "ca-url", "", "base URL of the CA")
	flags.StringVar(&cfg.stateDir, "state-dir", "", "directory for the client key and certificate")
	flags.StringVar(&cfg.tokenFile, "token-file", "", "file containing the one-time enrollment token")
	flags.StringVar(&cfg.uri, "uri", "", "URI SAN for the host client certificate")

	err := flags.Parse(args)
	if err != nil || flags.NArg() != 0 ||
		cfg.ca == "" || cfg.caURL == "" || cfg.stateDir == "" || cfg.tokenFile == "" || cfg.uri == "" {
		_, _ = fmt.Fprintln(stderr, enrollUsage)

		return exitUsage
	}

	err = enroll(ctx, cfg)
	if err != nil {
		slog.New(slog.NewJSONHandler(stderr, nil)).ErrorContext(ctx, "enroll failed", "error", err)

		return exitFailure
	}

	return exitOK
}

func enroll(ctx context.Context, cfg enrollConfig) error {
	uri, err := parseURI(cfg.uri)
	if err != nil {
		return err
	}

	signEndpoint, err := parseCAURL(cfg.caURL)
	if err != nil {
		return err
	}

	rootPool, err := loadRootPool(cfg.ca)
	if err != nil {
		return err
	}

	token, err := readAndRemoveToken(cfg.tokenFile)
	if err != nil {
		return err
	}

	_, key, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		return fmt.Errorf("generate key: %w", err)
	}

	csrPEM, err := createCSR(uri, key)
	if err != nil {
		return err
	}

	rawChain, err := requestSignedChain(ctx, signEndpoint, rootPool, csrPEM, token)
	if err != nil {
		return err
	}

	certs, err := decodeChain(rawChain)
	if err != nil {
		return err
	}

	err = verifyClientChain(certs, rootPool)
	if err != nil {
		return err
	}

	if !samePublicKey(certs[0].PublicKey, key.Public()) {
		return errKeyMismatch
	}

	if !slices.ContainsFunc(certs[0].URIs, func(item *url.URL) bool { return item.String() == uri.String() }) {
		return errURIMismatch
	}

	return writeState(cfg.stateDir, key, certs)
}

func readFile(path string) ([]byte, error) {
	dir, name := filepath.Split(path)
	if dir == "" {
		dir = "."
	}

	file, err := os.OpenInRoot(dir, name)
	if err != nil {
		return nil, fmt.Errorf("open %s: %w", path, err)
	}
	defer file.Close()

	data, err := io.ReadAll(file)
	if err != nil {
		return nil, fmt.Errorf("read %s: %w", path, err)
	}

	return data, nil
}

func loadRootPool(path string) (*x509.CertPool, error) {
	data, err := readFile(path)
	if err != nil {
		return nil, err
	}

	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(data) {
		return nil, fmt.Errorf("%w: %s", errNoCertificate, path)
	}

	return pool, nil
}

func parseURI(raw string) (*url.URL, error) {
	parsed, err := url.Parse(raw)
	if err != nil || parsed.Scheme == "" || (parsed.Host == "" && parsed.Opaque == "") {
		return nil, fmt.Errorf("%w: %s", errInvalidURI, raw)
	}

	return parsed, nil
}

func parseCAURL(raw string) (string, error) {
	parsed, err := url.ParseRequestURI(raw)
	if err != nil || (parsed.Scheme != "https" && parsed.Scheme != "http") || parsed.Host == "" {
		return "", fmt.Errorf("%w: %s", errInvalidCAURL, raw)
	}

	if !strings.HasSuffix(parsed.Path, signPath) {
		parsed.Path = strings.TrimRight(parsed.Path, "/") + signPath
	}

	return parsed.String(), nil
}

func readAndRemoveToken(path string) (string, error) {
	data, err := readFile(path)
	if err != nil {
		return "", err
	}

	if removeErr := os.Remove(path); removeErr != nil {
		return "", fmt.Errorf("remove token file: %w", removeErr)
	}

	token := strings.TrimSpace(string(data))
	if token == "" {
		return "", errEmptyToken
	}

	return token, nil
}

func createCSR(uri *url.URL, key crypto.Signer) ([]byte, error) {
	var tmpl x509.CertificateRequest

	tmpl.URIs = []*url.URL{uri}

	der, err := x509.CreateCertificateRequest(rand.Reader, &tmpl, key)
	if err != nil {
		return nil, fmt.Errorf("create certificate request: %w", err)
	}

	return pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE REQUEST", Bytes: der, Headers: nil}), nil
}

func requestSignedChain(
	ctx context.Context,
	endpoint string,
	rootPool *x509.CertPool,
	csrPEM []byte,
	token string,
) ([]string, error) {
	payload, err := json.Marshal(signRequest{CSR: string(csrPEM), OTT: token})
	if err != nil {
		return nil, fmt.Errorf("marshal sign request: %w", err)
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(payload))
	if err != nil {
		return nil, fmt.Errorf("build sign request: %w", err)
	}

	req.Header.Set("Content-Type", "application/json")

	var tlsConf tls.Config

	tlsConf.MinVersion = tls.VersionTLS12
	tlsConf.RootCAs = rootPool

	var transport http.Transport

	transport.TLSClientConfig = &tlsConf

	var client http.Client

	client.Transport = &transport
	client.Timeout = enrollHTTPTimeout

	resp, err := client.Do(req)
	if err != nil {
		return nil, fmt.Errorf("post sign request: %w", err)
	}
	defer resp.Body.Close()

	if resp.StatusCode < http.StatusOK || resp.StatusCode >= http.StatusMultipleChoices {
		return nil, fmt.Errorf("%w: status %d", errSignHTTPStatus, resp.StatusCode)
	}

	var res signResponse

	err = json.NewDecoder(io.LimitReader(resp.Body, maxResponseBytes)).Decode(&res)
	if err != nil {
		return nil, fmt.Errorf("decode sign response: %w", err)
	}

	if len(res.CertChain) > 0 {
		return res.CertChain, nil
	}

	if res.Cert != "" && res.CA != "" {
		return []string{res.Cert, res.CA}, nil
	}

	return nil, errNoChain
}

func decodeChain(rawChain []string) ([]*x509.Certificate, error) {
	certs := make([]*x509.Certificate, 0, len(rawChain))

	for _, entry := range rawChain {
		for rest := []byte(entry); len(rest) > 0; {
			var block *pem.Block

			block, rest = pem.Decode(rest)
			if block == nil {
				break
			}

			if block.Type != pemCertType {
				continue
			}

			cert, err := x509.ParseCertificate(block.Bytes)
			if err != nil {
				return nil, fmt.Errorf("parse certificate: %w", err)
			}

			certs = append(certs, cert)
		}
	}

	return certs, nil
}

func verifyClientChain(certs []*x509.Certificate, rootPool *x509.CertPool) error {
	if len(certs) < minChainCerts {
		return errNoChain
	}

	interPool := x509.NewCertPool()
	for _, cert := range certs[1:] {
		interPool.AddCert(cert)
	}

	var opts x509.VerifyOptions

	opts.Roots = rootPool
	opts.Intermediates = interPool
	opts.KeyUsages = []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth}

	_, err := certs[0].Verify(opts)
	if err != nil {
		return fmt.Errorf("verify certificate chain: %w", err)
	}

	return nil
}

func samePublicKey(left, right crypto.PublicKey) bool {
	eq, ok := left.(interface {
		Equal(other crypto.PublicKey) bool
	})

	return ok && eq.Equal(right)
}

func writeState(stateDir string, key crypto.Signer, certs []*x509.Certificate) error {
	err := os.MkdirAll(stateDir, 0o700)
	if err != nil {
		return fmt.Errorf("create state directory: %w", err)
	}

	keyDER, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		return fmt.Errorf("marshal private key: %w", err)
	}

	keyPath := filepath.Join(stateDir, keyFileName)
	keyPEM := pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: keyDER, Headers: nil})

	err = os.WriteFile(keyPath, keyPEM, 0o600)
	if err != nil {
		return fmt.Errorf("write key file: %w", err)
	}

	err = os.Chmod(keyPath, 0o600)
	if err != nil {
		return fmt.Errorf("chmod key file: %w", err)
	}

	var chainBuf bytes.Buffer
	for _, cert := range certs {
		chainBuf.Write(pem.EncodeToMemory(&pem.Block{Type: pemCertType, Bytes: cert.Raw, Headers: nil}))
	}

	err = os.WriteFile(filepath.Join(stateDir, certFileName), chainBuf.Bytes(), 0o600)
	if err != nil {
		return fmt.Errorf("write certificate file: %w", err)
	}

	return nil
}
