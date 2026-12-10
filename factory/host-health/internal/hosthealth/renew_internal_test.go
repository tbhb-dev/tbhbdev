// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"log/slog"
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
	renewHost = "h1"
	keyBlock  = "PRIVATE KEY"
)

type authority struct {
	t    *testing.T
	pem  []byte
	cert *x509.Certificate
	key  ed25519.PrivateKey
}

func newAuthority(t *testing.T, parent *authority) *authority {
	t.Helper()

	pub, key, err := ed25519.GenerateKey(rand.Reader)
	require.NoError(t, err)

	tmpl := new(x509.Certificate)
	now := time.Now()
	tmpl.SerialNumber, tmpl.NotBefore, tmpl.NotAfter = big.NewInt(1), now.Add(-time.Hour), now.Add(240*time.Hour)
	tmpl.IsCA, tmpl.BasicConstraintsValid, tmpl.KeyUsage = true, true, x509.KeyUsageCertSign
	signer, signerKey := tmpl, key

	if parent != nil {
		signer, signerKey = parent.cert, parent.key
	}

	der, err := x509.CreateCertificate(rand.Reader, tmpl, signer, pub, signerKey)
	require.NoError(t, err)

	cert, err := x509.ParseCertificate(der)
	require.NoError(t, err)

	return &authority{t: t, pem: pemBlock(certBlock, der), cert: cert, key: key}
}

// issue signs a leaf for pub from start for life and returns it followed by the issuer.
func (a *authority) issue(pub any, start time.Time, life time.Duration) []byte {
	a.t.Helper()

	tmpl := new(x509.Certificate)
	tmpl.SerialNumber, tmpl.NotBefore, tmpl.NotAfter = big.NewInt(time.Now().UnixNano()), start, start.Add(life)
	tmpl.ExtKeyUsage = []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth, x509.ExtKeyUsageServerAuth}
	tmpl.URIs, tmpl.IPAddresses = []*url.URL{hostURI(renewHost)}, []net.IP{net.IPv4(127, 0, 0, 1)}

	der, err := x509.CreateCertificate(rand.Reader, tmpl, a.cert, pub, a.key)
	require.NoError(a.t, err)

	return append(pemBlock(certBlock, der), a.pem...)
}

type renewRig struct {
	root, ca *authority
	answer   func(pub any) []byte
	cfg      config
}

// serverPair is a server leaf from the intermediate.
func (r *renewRig) serverPair(t *testing.T) tls.Certificate {
	t.Helper()

	pub, key, err := ed25519.GenerateKey(rand.Reader)
	require.NoError(t, err)

	der, err := x509.MarshalPKCS8PrivateKey(key)
	require.NoError(t, err)

	pair, err := tls.X509KeyPair(r.ca.issue(pub, time.Now().Add(-time.Hour), 24*time.Hour), pemBlock(keyBlock, der))
	require.NoError(t, err)

	return pair
}

// newRenewRig starts a fake CA whose renew endpoint, by default, answers with
// a fresh leaf, and writes a leaf of the given age and lifetime.
func newRenewRig(t *testing.T, age time.Duration) *renewRig {
	t.Helper()

	rig := new(renewRig)
	rig.root = newAuthority(t, nil)
	rig.ca = newAuthority(t, rig.root)
	rig.answer = func(pub any) []byte { return rig.ca.issue(pub, time.Now(), 72*time.Hour) }

	dir := t.TempDir()
	pub, key, err := ed25519.GenerateKey(rand.Reader)
	require.NoError(t, err)

	der, err := x509.MarshalPKCS8PrivateKey(key)
	require.NoError(t, err)

	rig.cfg.host = renewHost
	rig.cfg.tlsKey = write(t, filepath.Join(dir, keyFile), pemBlock(keyBlock, der))
	rig.cfg.tlsCert = write(t, filepath.Join(dir, leafFile), rig.ca.issue(pub, time.Now().Add(-age), 72*time.Hour))
	rig.cfg.renewRoot = write(t, filepath.Join(dir, "root.pem"), rig.root.pem)

	srv := httptest.NewUnstartedServer(http.HandlerFunc(func(resp http.ResponseWriter, req *http.Request) {
		_, writeErr := resp.Write(rig.answer(req.TLS.PeerCertificates[0].PublicKey))
		if writeErr != nil {
			resp.WriteHeader(http.StatusInternalServerError)
		}
	}))
	srv.TLS = rig.rootOnlyServer(t)
	srv.StartTLS()
	t.Cleanup(srv.Close)

	rig.cfg.renewURL = srv.URL

	return rig
}

// rootOnlyServer is a server configuration that verifies client chains against the root alone.
func (r *renewRig) rootOnlyServer(t *testing.T) *tls.Config {
	t.Helper()

	conf := new(tls.Config)
	conf.ClientAuth, conf.ClientCAs, conf.MinVersion = tls.RequireAndVerifyClientCert, x509.NewCertPool(), tls.VersionTLS13
	conf.ClientCAs.AddCert(r.root.cert)
	conf.Certificates = []tls.Certificate{r.serverPair(t)}

	return conf
}

// handshake dials a root-only server with the client configuration of the
// worker and returns the serial of the leaf that the server saw.
func handshake(t *testing.T, rig *renewRig) string {
	t.Helper()

	listener, err := new(net.ListenConfig).Listen(t.Context(), "tcp", "127.0.0.1:0")
	require.NoError(t, err)

	defer func() { _ = listener.Close() }()

	serial, server := make(chan string, 1), rig.rootOnlyServer(t)

	go func() {
		conn, acceptErr := listener.Accept()
		if acceptErr != nil {
			return
		}

		defer func() { _ = conn.Close() }()

		tlsConn := tls.Server(conn, server)
		if tlsConn.HandshakeContext(t.Context()) == nil {
			serial <- tlsConn.ConnectionState().PeerCertificates[0].SerialNumber.String()
		}
	}()

	conf, err := tlsConfig(rig.cfg)
	require.NoError(t, err)

	conf.RootCAs = x509.NewCertPool()
	conf.RootCAs.AddCert(rig.root.cert)

	dialer := tls.Dialer{Config: conf, NetDialer: nil}
	conn, err := dialer.DialContext(t.Context(), "tcp", listener.Addr().String())
	require.NoError(t, err)
	require.NoError(t, conn.Close())

	select {
	case got := <-serial:
		return got
	case <-time.After(5 * time.Second):
		require.FailNow(t, "the server saw no handshake")

		return ""
	}
}

func TestRenewReplacesLeafForNewConnections(t *testing.T) {
	t.Parallel()

	rig := newRenewRig(t, 60*time.Hour)
	before := handshake(t, rig)

	leaf, err := parseChain(mustRead(t, rig.cfg.tlsCert))
	require.NoError(t, err)
	require.Equal(t, leaf[0].NotBefore.Add(48*time.Hour), renewalTime(leaf[0]))

	var logs bytes.Buffer

	require.NoError(t, renewOnce(t.Context(), slog.New(slog.NewTextHandler(&logs, nil)), rig.cfg, time.Now()))
	require.NotEqual(t, before, handshake(t, rig))
	require.Contains(t, logs.String(), "expires")
	require.NotContains(t, logs.String(), keyBlock)

	entries, err := os.ReadDir(filepath.Dir(rig.cfg.tlsCert))
	require.NoError(t, err)
	require.Len(t, entries, 3, "no temporary file stays behind")

	info, err := os.Stat(rig.cfg.tlsCert)
	require.NoError(t, err)
	require.Equal(t, leafMode, info.Mode().Perm())
}

func TestRenewLoopRenewsAtOnceWhenPastTwoThirds(t *testing.T) {
	t.Parallel()

	rig := newRenewRig(t, 60*time.Hour)
	before := mustRead(t, rig.cfg.tlsCert)
	ctx, cancel := context.WithCancel(t.Context())
	done := make(chan struct{})

	go func() {
		defer close(done)

		renewLoop(ctx, slog.New(slog.DiscardHandler), rig.cfg)
	}()

	require.Eventually(t, func() bool {
		return !bytes.Equal(before, mustRead(t, rig.cfg.tlsCert))
	}, 10*time.Second, 10*time.Millisecond)
	cancel()
	<-done
}

func TestRenewKeepsOldLeafOnBadChain(t *testing.T) {
	t.Parallel()

	rogue := newAuthority(t, nil)
	bad := map[string]func(rig *renewRig, pub any) []byte{
		"other root": func(_ *renewRig, pub any) []byte { return rogue.issue(pub, time.Now(), time.Hour) },
		"empty body": func(*renewRig, any) []byte { return nil },
		"leaf alone": func(rig *renewRig, pub any) []byte {
			block, _ := pem.Decode(rig.ca.issue(pub, time.Now(), time.Hour))

			return pem.EncodeToMemory(block)
		},
	}

	for name, chain := range bad {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			rig := newRenewRig(t, 60*time.Hour)
			rig.answer = func(pub any) []byte { return chain(rig, pub) }
			before := mustRead(t, rig.cfg.tlsCert)

			require.Error(t, renewOnce(t.Context(), slog.New(slog.DiscardHandler), rig.cfg, time.Now()))
			require.Equal(t, before, mustRead(t, rig.cfg.tlsCert))
		})
	}
}

func mustRead(t *testing.T, path string) []byte {
	t.Helper()

	data, err := os.ReadFile(filepath.Clean(path))
	require.NoError(t, err)

	return data
}

func pemBlock(kind string, der []byte) []byte {
	return pem.EncodeToMemory(&pem.Block{Type: kind, Bytes: der, Headers: nil})
}
