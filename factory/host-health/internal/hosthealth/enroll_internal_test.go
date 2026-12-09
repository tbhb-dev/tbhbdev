// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"bytes"
	"crypto"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"encoding/pem"
	"math/big"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
)

const (
	testURI   = "spiffe://example.org/host/build-1"
	modeChain = "certChain"
	modeCrtCA = "crtAndCA"
)

type testCA struct {
	rootCert  *x509.Certificate
	rootKey   crypto.Signer
	rootPEM   []byte
	interCert *x509.Certificate
	interKey  crypto.Signer
	interPEM  []byte
}

func newTestCA(t *testing.T) *testCA {
	t.Helper()

	_, rootKey, err := ed25519.GenerateKey(rand.Reader)
	require.NoError(t, err)

	var rootTmpl x509.Certificate

	rootTmpl.SerialNumber = big.NewInt(1)
	rootTmpl.NotBefore = time.Now().Add(-time.Hour)
	rootTmpl.NotAfter = time.Now().Add(24 * time.Hour)
	rootTmpl.KeyUsage = x509.KeyUsageCertSign | x509.KeyUsageCRLSign
	rootTmpl.BasicConstraintsValid = true
	rootTmpl.IsCA = true

	rootDER, err := x509.CreateCertificate(rand.Reader, &rootTmpl, &rootTmpl, rootKey.Public(), rootKey)
	require.NoError(t, err)

	rootCert, err := x509.ParseCertificate(rootDER)
	require.NoError(t, err)

	_, interKey, err := ed25519.GenerateKey(rand.Reader)
	require.NoError(t, err)

	var interTmpl x509.Certificate

	interTmpl.SerialNumber = big.NewInt(2)
	interTmpl.NotBefore = time.Now().Add(-time.Hour)
	interTmpl.NotAfter = time.Now().Add(24 * time.Hour)
	interTmpl.KeyUsage = x509.KeyUsageCertSign | x509.KeyUsageCRLSign
	interTmpl.BasicConstraintsValid = true
	interTmpl.IsCA = true

	interDER, err := x509.CreateCertificate(rand.Reader, &interTmpl, rootCert, interKey.Public(), rootKey)
	require.NoError(t, err)

	interCert, err := x509.ParseCertificate(interDER)
	require.NoError(t, err)

	return &testCA{
		rootCert:  rootCert,
		rootKey:   rootKey,
		rootPEM:   pem.EncodeToMemory(&pem.Block{Type: pemCertType, Bytes: rootDER, Headers: nil}),
		interCert: interCert,
		interKey:  interKey,
		interPEM:  pem.EncodeToMemory(&pem.Block{Type: pemCertType, Bytes: interDER, Headers: nil}),
	}
}

func (c *testCA) serverTLS(t *testing.T) tls.Certificate {
	t.Helper()

	_, key, err := ed25519.GenerateKey(rand.Reader)
	require.NoError(t, err)

	var tmpl x509.Certificate

	tmpl.SerialNumber = big.NewInt(3)
	tmpl.NotBefore = time.Now().Add(-time.Hour)
	tmpl.NotAfter = time.Now().Add(time.Hour)
	tmpl.KeyUsage = x509.KeyUsageDigitalSignature
	tmpl.ExtKeyUsage = []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}
	tmpl.IPAddresses = []net.IP{net.ParseIP("127.0.0.1")}

	der, err := x509.CreateCertificate(rand.Reader, &tmpl, c.rootCert, key.Public(), c.rootKey)
	require.NoError(t, err)

	var cert tls.Certificate

	cert.Certificate = [][]byte{der}
	cert.PrivateKey = key

	return cert
}

func (c *testCA) signLeaf(t *testing.T, pub crypto.PublicKey, uri *url.URL) []byte {
	t.Helper()

	var tmpl x509.Certificate

	tmpl.SerialNumber = big.NewInt(4)
	tmpl.NotBefore = time.Now().Add(-time.Minute)
	tmpl.NotAfter = time.Now().Add(time.Hour)
	tmpl.KeyUsage = x509.KeyUsageDigitalSignature
	tmpl.ExtKeyUsage = []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth}
	tmpl.URIs = []*url.URL{uri}

	der, err := x509.CreateCertificate(rand.Reader, &tmpl, c.interCert, pub, c.interKey)
	require.NoError(t, err)

	return pem.EncodeToMemory(&pem.Block{Type: pemCertType, Bytes: der, Headers: nil})
}

func startFakeCA(
	t *testing.T,
	authority *testCA,
	wantToken, responseMode string,
	includeIntermediate bool,
) *httptest.Server {
	t.Helper()

	server := httptest.NewUnstartedServer(http.HandlerFunc(func(writer http.ResponseWriter, req *http.Request) {
		handleSignRequest(t, authority, wantToken, responseMode, includeIntermediate, writer, req)
	}))

	var tlsConf tls.Config

	tlsConf.MinVersion = tls.VersionTLS12
	tlsConf.Certificates = []tls.Certificate{authority.serverTLS(t)}
	server.TLS = &tlsConf
	server.StartTLS()
	t.Cleanup(server.Close)

	return server
}

func handleSignRequest(
	t *testing.T,
	authority *testCA,
	wantToken, responseMode string,
	includeIntermediate bool,
	writer http.ResponseWriter,
	req *http.Request,
) {
	t.Helper()

	if req.Method != http.MethodPost || req.URL.Path != signPath {
		http.Error(writer, "unexpected request", http.StatusBadRequest)

		return
	}

	var body signRequest

	err := json.NewDecoder(req.Body).Decode(&body)
	if err != nil || body.OTT != wantToken {
		http.Error(writer, "bad sign body", http.StatusBadRequest)

		return
	}

	block, _ := pem.Decode([]byte(body.CSR))
	if block == nil {
		http.Error(writer, "missing CSR", http.StatusBadRequest)

		return
	}

	csr, err := x509.ParseCertificateRequest(block.Bytes)
	if err != nil || csr.CheckSignature() != nil || len(csr.URIs) != 1 {
		http.Error(writer, "invalid CSR", http.StatusBadRequest)

		return
	}

	leafPEM := authority.signLeaf(t, csr.PublicKey, csr.URIs[0])

	writer.Header().Set("Content-Type", "application/json")
	writer.WriteHeader(http.StatusCreated)

	var resp signResponse

	if responseMode == modeChain {
		resp.CertChain = []string{string(leafPEM)}
		if includeIntermediate {
			resp.CertChain = append(resp.CertChain, string(authority.interPEM))
		}
	} else {
		resp.Cert = string(leafPEM)
		if includeIntermediate {
			resp.CA = string(authority.interPEM)
		}
	}

	encodeErr := json.NewEncoder(writer).Encode(resp)
	if encodeErr != nil {
		http.Error(writer, encodeErr.Error(), http.StatusInternalServerError)
	}
}

func TestEnroll(t *testing.T) {
	t.Parallel()

	for _, responseMode := range []string{modeChain, modeCrtCA} {
		t.Run("success/"+responseMode, func(t *testing.T) {
			t.Parallel()
			runEnrollCase(t, responseMode, true)
		})
		t.Run("missing-intermediate/"+responseMode, func(t *testing.T) {
			t.Parallel()
			runEnrollCase(t, responseMode, false)
		})
	}
}

func runEnrollCase(t *testing.T, responseMode string, includeIntermediate bool) {
	t.Helper()

	authority := newTestCA(t)
	token := "one-time-secret-token"
	caServer := startFakeCA(t, authority, token, responseMode, includeIntermediate)

	dir := t.TempDir()
	caPath := write(t, filepath.Join(dir, "ca.pem"), authority.rootPEM)
	tokenPath := write(t, filepath.Join(dir, "token"), []byte(token+"\n"))
	stateDir := filepath.Join(dir, "state")

	var stderr bytes.Buffer

	code := Run(t.Context(), []string{
		"enroll",
		"--ca", caPath,
		"--ca-url", caServer.URL,
		"--state-dir", stateDir,
		"--token-file", tokenPath,
		"--uri", testURI,
	}, &stderr)

	_, err := os.Stat(tokenPath)
	require.ErrorIs(t, err, os.ErrNotExist)
	require.NotContains(t, stderr.String(), token)
	require.NotContains(t, stderr.String(), "PRIVATE KEY")

	certPath := filepath.Join(stateDir, certFileName)
	if !includeIntermediate {
		require.Equal(t, exitFailure, code)
		_, err = os.Stat(certPath)
		require.ErrorIs(t, err, os.ErrNotExist)

		return
	}

	require.Equal(t, exitOK, code, "stderr: %s", stderr.String())

	keyPath := filepath.Join(stateDir, keyFileName)

	info, err := os.Stat(keyPath)
	require.NoError(t, err)
	require.Equal(t, os.FileMode(0o600), info.Mode().Perm())

	certBytes, err := readFile(certPath)
	require.NoError(t, err)

	first, rest := pem.Decode(certBytes)
	require.NotNil(t, first)

	second, _ := pem.Decode(rest)
	require.NotNil(t, second)

	assertRootOnlyMutualTLS(t, authority, caPath, certPath, keyPath)
}

func assertRootOnlyMutualTLS(t *testing.T, authority *testCA, caPath, certPath, keyPath string) {
	t.Helper()

	rootPool := x509.NewCertPool()
	rootPool.AddCert(authority.rootCert)

	var gotURI string

	srv := httptest.NewUnstartedServer(http.HandlerFunc(func(writer http.ResponseWriter, req *http.Request) {
		if req.TLS == nil || len(req.TLS.PeerCertificates) == 0 || len(req.TLS.PeerCertificates[0].URIs) != 1 {
			http.Error(writer, "missing peer URI", http.StatusUnauthorized)

			return
		}

		gotURI = req.TLS.PeerCertificates[0].URIs[0].String()

		writer.WriteHeader(http.StatusOK)
	}))

	var srvTLS tls.Config

	srvTLS.MinVersion = tls.VersionTLS12
	srvTLS.Certificates = []tls.Certificate{authority.serverTLS(t)}
	srvTLS.ClientAuth = tls.RequireAndVerifyClientCert
	srvTLS.ClientCAs = rootPool
	srv.TLS = &srvTLS
	srv.StartTLS()
	t.Cleanup(srv.Close)

	var cfg config

	cfg.tlsCA = caPath
	cfg.tlsCert = certPath
	cfg.tlsKey = keyPath

	clientTLS, err := tlsConfig(cfg)
	require.NoError(t, err)

	var transport http.Transport

	transport.TLSClientConfig = clientTLS

	var client http.Client

	client.Transport = &transport

	req, err := http.NewRequestWithContext(t.Context(), http.MethodGet, srv.URL, nil)
	require.NoError(t, err)

	resp, err := client.Do(req)
	require.NoError(t, err)
	require.NoError(t, resp.Body.Close())
	require.Equal(t, http.StatusOK, resp.StatusCode)
	require.Equal(t, testURI, gotURI)
}
