// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package jetstream

import (
	"context"
	"errors"
	"fmt"
	"net"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/nats-io/jwt/v2"
	"github.com/nats-io/nats-server/v2/server"
	"github.com/nats-io/nkeys"

	natsjs "github.com/nats-io/nats.go/jetstream"

	"go.tbhb.dev/tbhbdev/factory/events/envelope"
	"go.tbhb.dev/tbhbdev/factory/events/internal/domain/health"
	"go.tbhb.dev/tbhbdev/factory/events/internal/domain/intake"
)

const (
	accountLimit = 28 << 30
	servers      = 3
)

// node is one server of the in-process cluster, restartable on its ports.
type node struct {
	srv    *server.Server
	conf   string
	client int
}

func freePort(tb testing.TB) int {
	tb.Helper()

	var lc net.ListenConfig

	listener, err := lc.Listen(tb.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		tb.Fatal(err)
	}

	defer func() { _ = listener.Close() }()

	tcp, ok := listener.Addr().(*net.TCPAddr)
	if !ok {
		tb.Fatal("listener is not TCP")
	}

	return tcp.Port
}

func (n *node) start(tb testing.TB) {
	tb.Helper()

	opts, err := server.ProcessConfigFile(n.conf)
	if err != nil {
		tb.Fatal(err)
	}

	n.srv, err = server.NewServer(opts)
	if err != nil {
		tb.Fatal(err)
	}

	go n.srv.Start()

	if !n.srv.ReadyForConnections(10 * time.Second) {
		tb.Fatal("server not ready")
	}
}

// operator is a generated operator, SYS and EVENTS accounts, and one EVENTS
// user, in the shape of the deployed servers: no connection without the
// user's JWT and a signature of the server's nonce.
type operator struct {
	jwt      string
	system   string
	accounts map[string]string
	creds    Credentials
}

// keys is the first error of a sequence of key and token operations.
type keys struct {
	tb  testing.TB
	err error
}

func (k *keys) pair(create func() (nkeys.KeyPair, error)) nkeys.KeyPair {
	pair, err := create()
	k.err = errors.Join(k.err, err)

	return pair
}

func (k *keys) text(value string, err error) string {
	k.err = errors.Join(k.err, err)

	return value
}

func newOperator(tb testing.TB) operator {
	tb.Helper()

	k := &keys{tb: tb, err: nil}
	signer, sys, events, user := k.pair(nkeys.CreateOperator), k.pair(nkeys.CreateAccount),
		k.pair(nkeys.CreateAccount), k.pair(nkeys.CreateUser)

	if k.err != nil {
		tb.Fatal(k.err)
	}

	operatorKey := k.text(signer.PublicKey())
	sysKey, eventsKey, userKey := k.text(sys.PublicKey()), k.text(events.PublicKey()), k.text(user.PublicKey())

	operatorClaims := jwt.NewOperatorClaims(operatorKey)
	if operatorClaims == nil {
		tb.Fatal("invalid operator key")
	}

	operatorClaims.Name = "NATS"
	operatorClaims.SystemAccount = sysKey

	eventsClaims := jwt.NewAccountClaims(eventsKey)
	sysClaims := jwt.NewAccountClaims(sysKey)

	if eventsClaims == nil || sysClaims == nil {
		tb.Fatal("invalid account key")
	}

	eventsClaims.Name = "EVENTS"
	eventsClaims.Limits.DiskStorage = accountLimit
	eventsClaims.Limits.Streams = -1
	eventsClaims.Limits.Consumer = -1

	userClaims := jwt.NewUserClaims(userKey)
	userClaims.Name = "events"

	operatorJWT := k.text(operatorClaims.Encode(signer))
	sysJWT := k.text(sysClaims.Encode(signer))
	eventsJWT := k.text(eventsClaims.Encode(signer))
	userJWT := k.text(userClaims.Encode(events))
	seedBytes, err := user.Seed()
	k.err = errors.Join(k.err, err)

	if k.err != nil {
		tb.Fatal(k.err)
	}

	return operator{
		jwt:      operatorJWT,
		system:   sysKey,
		accounts: map[string]string{sysKey: sysJWT, eventsKey: eventsJWT},
		creds:    Credentials{JWT: Secret(userJWT), Seed: Secret(seedBytes)},
	}
}

// cluster starts three servers whose EVENTS account has the production limit.
func cluster(t *testing.T) ([]*node, Credentials) {
	t.Helper()

	auth := newOperator(t)

	var preload strings.Builder

	for account, token := range auth.accounts {
		fmt.Fprintf(&preload, "\t%q: %q\n", account, token)
	}

	routes := make([]string, servers)

	client, route := make([]int, servers), make([]int, servers)

	for index := range servers {
		client[index], route[index] = freePort(t), freePort(t)
		routes[index] = fmt.Sprintf("nats-route://127.0.0.1:%d", route[index])
	}

	nodes := make([]*node, servers)

	for index := range servers {
		conf := fmt.Sprintf(`server_name: s%[1]d
host: 127.0.0.1
port: %[2]d
operator: %[6]q
system_account: %[7]q
resolver: MEMORY
resolver_preload: {
%[8]s}
jetstream { store_dir: %[3]q, max_file_store: 100GB }
cluster { name: test, no_advertise: true, host: 127.0.0.1, port: %[4]d, routes: [%[5]s] }
`, index, client[index], t.TempDir(), route[index], strings.Join(routes, ", "),
			auth.jwt, auth.system, preload.String())
		path := filepath.Join(t.TempDir(), "nats.conf")

		err := os.WriteFile(path, []byte(conf), 0o600)
		if err != nil {
			t.Fatal(err)
		}

		nodes[index] = &node{srv: nil, conf: path, client: client[index]}
		nodes[index].start(t)
	}

	t.Cleanup(func() {
		for _, n := range nodes {
			n.srv.Shutdown()
		}
	})

	return nodes, auth.creds
}

func (n *node) url() string {
	return "nats://127.0.0.1:" + strconv.Itoa(n.client)
}

func event(delivery, body string) envelope.Envelope {
	return envelope.Envelope{
		Type: envelope.Type, Provider: "github", Event: "push", Delivery: delivery, Repository: nil,
		ReceivedAt: "2026-12-10T00:00:00Z", Payload: []byte(body), Projected: nil,
	}
}

// provisioned starts the cluster, connects to its first server alone, so that
// stopping that server drops the connection, and creates the three objects.
func provisioned(t *testing.T, run func([]*node, *health.State, natsjs.JetStream)) {
	t.Helper()

	nodes, creds := cluster(t)
	state := new(health.State)

	conn, err := Connect(nodes[0].url(), creds, state)
	if err != nil {
		t.Fatal(err)
	}

	t.Cleanup(conn.Close)

	bus, err := natsjs.New(conn)
	if err != nil {
		t.Fatal(err)
	}

	waitFor(t, "cluster provisioning", func() bool {
		return Provision(t.Context(), bus) == nil
	})

	run(nodes, state, bus)
}

func TestProvisionUnderAccountLimit(t *testing.T) {
	t.Parallel()

	provisioned(t, func(_ []*node, _ *health.State, bus natsjs.JetStream) {
		stream, err := bus.Stream(t.Context(), "EVENTS")
		if err != nil || !stream.CachedInfo().Config.AllowDirect {
			t.Fatalf("EVENTS direct get: %v", err)
		}

		_, err = bus.CreateStream(t.Context(), natsjs.StreamConfig{
			Name: "OVER", Subjects: []string{"over.>"}, Replicas: servers, MaxBytes: accountLimit/servers + 1,
		})
		if err == nil {
			t.Fatal("a cap over the account limit was accepted")
		}
	})
}

func TestStoreRepeats(t *testing.T) {
	t.Parallel()

	provisioned(t, func(_ []*node, _ *health.State, bus natsjs.JetStream) {
		store := Store(bus)

		err := store(t.Context(), event("d1", `{"a":1}`))
		if err != nil {
			t.Fatal(err)
		}

		err = store(t.Context(), event("d1", `{"a":1}`))
		if err != nil {
			t.Fatalf("same body: %v", err)
		}

		err = store(t.Context(), event("d1", `{"a":2}`))
		if !errors.Is(err, intake.ErrBodyConflict) {
			t.Fatalf("other body: %v", err)
		}
	})
}

func TestStoreSurvivesOutage(t *testing.T) {
	t.Parallel()

	provisioned(t, func(nodes []*node, state *health.State, bus natsjs.JetStream) {
		store := Store(bus)

		if !state.Ready() {
			t.Fatal("not ready while connected")
		}

		nodes[0].srv.Shutdown()
		waitFor(t, "readiness to fail", func() bool { return !state.Ready() })

		started := time.Now()

		err := store(t.Context(), event("d2", `{"b":1}`))
		if !errors.Is(err, context.DeadlineExceeded) || time.Since(started) < publishTimeout {
			t.Fatalf("unacknowledged publish: %v after %s", err, time.Since(started))
		}

		nodes[0].start(t)
		waitFor(t, "readiness to return", state.Ready)
		waitFor(t, "publish to recover", func() bool {
			return store(t.Context(), event("d2", `{"b":1}`)) == nil
		})
	})
}

func waitFor(tb testing.TB, what string, done func() bool) {
	tb.Helper()

	deadline := time.Now().Add(30 * time.Second)
	for !done() {
		if time.Now().After(deadline) {
			tb.Fatalf("timed out waiting for %s", what)
		}

		time.Sleep(100 * time.Millisecond)
	}
}

func TestConnectNeedsCredentials(t *testing.T) {
	t.Parallel()

	nodes, _ := cluster(t)

	conn, err := Connect(nodes[0].url(), Credentials{JWT: "", Seed: ""}, new(health.State))
	if err == nil {
		conn.Close()
		t.Fatal("a connection without credentials was accepted")
	}
}

func TestSecretMasks(t *testing.T) {
	t.Parallel()

	const value = "sensitive"

	creds := Credentials{JWT: value, Seed: value}

	text, err := creds.Seed.MarshalText()
	if err != nil {
		t.Fatal(err)
	}

	for _, got := range []string{
		fmt.Sprintf("%v %+v %#v %s", creds, creds, creds, creds.Seed), string(text), creds.Seed.LogValue().String(),
	} {
		if strings.Contains(got, value) {
			t.Fatalf("a secret leaked: %s", got)
		}
	}
}
