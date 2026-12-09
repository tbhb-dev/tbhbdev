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
	"crypto/x509/pkix"
	"encoding/pem"
	"log/slog"
	"math/big"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
)

const renewHost = "h1"

type authority struct {
	cert *x509.Certificate
	key  ed25519.PrivateKey
	pem  []byte
}

func newAuthority(t *testing.T, name string, parent *authority) *authority {
	t.Helper()

	pub, key, err := ed25519.GenerateKey(rand.Reader)
	require.NoError(t, err)

	tmpl := &x509.Certificate{
		SerialNumber:          big.NewInt(time.Now().UnixNano()),
		Subject:               pkix.Name{CommonName: name},
		NotBefore:             time.Now().Add(-time.Hour),
		NotAfter:              time.Now().Add(240 * time.Hour),
		IsCA:                  true,
		BasicConstraintsValid: true,
		KeyUsage:              x509.KeyUsageCertSign,
	}
	signer, signerKey := tmpl, key

	if parent != nil {
		signer, signerKey = parent.cert, parent.key
	}

	der, err := x509.CreateCertificate(rand.Reader, tmpl, signer, pub, signerKey)
	require.NoError(t, err)

	cert, err := x509.ParseCertificate(der)
	require.NoError(t, err)

	return &authority{cert: cert, key: key, pem: pem.EncodeToMemory(&pem.Block{Type: certBlock, Bytes: der})}
}

// issue signs a client leaf for pub that lives from start to start+life, and returns it followed by the issuer.
func (a *authority) issue(t *testing.T, pub any, start time.Time, life time.Duration) []byte {
	t.Helper()

	tmpl := &x509.Certificate{
		SerialNumber: big.NewInt(time.Now().UnixNano()),
		NotBefore:    start,
		NotAfter:     start.Add(life),
		KeyUsage:     x509.KeyUsageDigitalSignature,
		ExtKeyUsage:  []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth, x509.ExtKeyUsageServerAuth},
		URIs:         []*url.URL{hostURI(renewHost)},
		IPAddresses:  []net.IP{net.IPv4(127, 0, 0, 1)},
	}

	der, err := x509.CreateCertificate(rand.Reader, tmpl, a.cert, pub, a.key)
	require.NoError(t, err)

	leaf := pem.EncodeToMemory(&pem.Block{Type: certBlock, Bytes: der})

	return append(leaf, a.pem...)
}

type renewRig struct {
	cfg   config
	root  *authority
	ca    *authority
	count atomic.Int32
}

// newRenewRig starts a fake CA whose renew endpoint answers with chain, and
// writes a leaf of the given age and lifetime.
func newRenewRig(t *testing.T, age, life time.Duration, chain func(t *testing.T, rig *renewRig, pub any) []byte) *renewRig {
	t.Helper()

	rig := &renewRig{root: newAuthority(t, "root", nil)}
	rig.ca = newAuthority(t, "intermediate", rig.root)

	dir := t.TempDir()
	pub, key, err := ed25519.GenerateKey(rand.Reader)
	require.NoError(t, err)

	keyDER, err := x509.MarshalPKCS8PrivateKey(key)
	require.NoError(t, err)

	rig.cfg.host, rig.cfg.tlsKey = renewHost, write(t, filepath.Join(dir, keyFile), pem.EncodeToMemory(&pem.Block{
		Type: "PRIVATE KEY", Bytes: keyDER,
	}))
	rig.cfg.tlsCert = write(t, filepath.Join(dir, leafFile), rig.ca.issue(t, pub, time.Now().Add(-age), life))
	rig.cfg.renewRoot = write(t, filepath.Join(dir, "root.pem"), rig.root.pem)

	clients := x509.NewCertPool()
	clients.AddCert(rig.root.cert)

	srv := httptest.NewUnstartedServer(http.HandlerFunc(func(resp http.ResponseWriter, req *http.Request) {
		rig.count.Add(1)
		_, _ = resp.Write(chain(t, rig, req.TLS.PeerCertificates[0].PublicKey))
	}))
	srv.TLS = &tls.Config{ClientAuth: tls.RequireAndVerifyClientCert, ClientCAs: clients, MinVersion: tls.VersionTLS13}
	srv.TLS.Certificates = []tls.Certificate{rig.serverPair(t)}
	srv.StartTLS()
	t.Cleanup(srv.Close)

	rig.cfg.renewURL = srv.URL

	return rig
}

func (r *renewRig) serverPair(t *testing.T) tls.Certificate {
	t.Helper()

	pub, key, err := ed25519.GenerateKey(rand.Reader)
	require.NoError(t, err)

	chain := r.ca.issue(t, pub, time.Now().Add(-time.Hour), 24*time.Hour)
	keyDER, err := x509.MarshalPKCS8PrivateKey(key)
	require.NoError(t, err)

	pair, err := tls.X509KeyPair(chain, pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: keyDER}))
	require.NoError(t, err)

	return pair
}

func issueFresh(t *testing.T, rig *renewRig, pub any) []byte {
	t.Helper()

	return rig.ca.issue(t, pub, time.Now(), 72*time.Hour)
}

// handshake dials a server that trusts the root alone and returns the serial of the leaf that the client presented.
func handshake(t *testing.T, rig *renewRig) string {
	t.Helper()

	roots := x509.NewCertPool()
	roots.AddCert(rig.root.cert)

	srvConf := &tls.Config{
		Certificates: []tls.Certificate{rig.serverPair(t)}, ClientAuth: tls.RequireAndVerifyClientCert,
		ClientCAs: roots, MinVersion: tls.VersionTLS13,
	}

	listener, err := tls.Listen("tcp", "127.0.0.1:0", srvConf)
	require.NoError(t, err)

	t.Cleanup(func() { _ = listener.Close() })

	serial := make(chan string, 1)

	go func() {
		conn, acceptErr := listener.Accept()
		if acceptErr != nil {
			return
		}

		defer conn.Close()

		tlsConn, _ := conn.(*tls.Conn)
		if tlsConn.Handshake() == nil {
			serial <- tlsConn.ConnectionState().PeerCertificates[0].SerialNumber.String()
		}
	}()

	conf, err := tlsConfig(rig.cfg)
	require.NoError(t, err)

	conf.RootCAs = roots
	conn, err := tls.Dial("tcp", listener.Addr().String(), conf)
	require.NoError(t, err)

	// TLS 1.3 reports a refused client certificate on the first read, not on the handshake.
	require.NoError(t, conn.Close())

	select {
	case got := <-serial:
		return got
	case <-time.After(5 * time.Second):
		require.FailNow(t, "the server saw no handshake")

		return ""
	}
}

func TestRenewAtTwoThirds(t *testing.T) {
	t.Parallel()

	rig := newRenewRig(t, time.Hour, 72*time.Hour, issueFresh)
	leaf, err := parseChain(mustRead(t, rig.cfg.tlsCert))
	require.NoError(t, err)

	require.Equal(t, leaf[0].NotBefore.Add(48*time.Hour), renewalTime(leaf[0]))
}

func TestRenewReplacesLeafForNewConnections(t *testing.T) {
	t.Parallel()

	rig := newRenewRig(t, 60*time.Hour, 72*time.Hour, issueFresh)
	before := handshake(t, rig)

	var logs bytes.Buffer

	require.NoError(t, renewOnce(t.Context(), slog.New(slog.NewTextHandler(&logs, nil)), rig.cfg, time.Now()))

	after := handshake(t, rig)
	require.NotEqual(t, before, after)
	require.Contains(t, logs.String(), "expires")
	require.NotContains(t, logs.String(), "PRIVATE KEY")

	entries, err := os.ReadDir(filepath.Dir(rig.cfg.tlsCert))
	require.NoError(t, err)
	require.Len(t, entries, 3, "no temporary file stays behind")
}

func TestRenewLoopRenewsAtOnceWhenPastTwoThirds(t *testing.T) {
	t.Parallel()

	rig := newRenewRig(t, 60*time.Hour, 72*time.Hour, issueFresh)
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

	rogue := newAuthority(t, "rogue", nil)
	bad := map[string]func(*testing.T, *renewRig, any) []byte{
		"other root": func(t *testing.T, _ *renewRig, pub any) []byte {
			return rogue.issue(t, pub, time.Now(), time.Hour)
		},
		"empty body": func(*testing.T, *renewRig, any) []byte { return nil },
		"leaf alone": func(t *testing.T, rig *renewRig, pub any) []byte {
			block, _ := pem.Decode(rig.ca.issue(t, pub, time.Now(), time.Hour))

			return pem.EncodeToMemory(block)
		},
	}

	for name, chain := range bad {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			rig := newRenewRig(t, 60*time.Hour, 72*time.Hour, chain)
			before := mustRead(t, rig.cfg.tlsCert)

			require.Error(t, renewOnce(t.Context(), slog.New(slog.DiscardHandler), rig.cfg, time.Now()))
			require.Equal(t, before, mustRead(t, rig.cfg.tlsCert))
			require.Equal(t, int32(1), rig.count.Load())
		})
	}
}

func TestRunRejectsHalfARenewal(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{
		{hostFlag, "h", "-renew-url", "u"},
		{hostFlag, "h", "-renew-root", "r"},
		{hostFlag, "h", "-renew-url", "u", "-renew-root", "r"},
	} {
		require.Equal(t, exitUsage, Run(t.Context(), args, t.Output(), t.Output()), "Run(%q)", args)
	}
}

func mustRead(t *testing.T, path string) []byte {
	t.Helper()

	data, err := os.ReadFile(path)
	require.NoError(t, err)

	return data
}
