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

	"github.com/nats-io/nats-server/v2/server"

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
	check(err)

	n.srv, err = server.NewServer(opts)
	check(err)

	go n.srv.Start()

	if !n.srv.ReadyForConnections(10 * time.Second) {
		tb.Fatal("server not ready")
	}
}

// cluster starts three servers whose EVENTS account has the production limit.
func cluster(t *testing.T) ([]*node, Credentials) {
	t.Helper()

	settings, creds := newOperator()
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
max_payload: %[7]d
%[6]s
jetstream { store_dir: %[3]q, max_file_store: 100GB }
cluster { name: test, no_advertise: true, host: 127.0.0.1, port: %[4]d, routes: [%[5]s] }
`, index, client[index], t.TempDir(), route[index], strings.Join(routes, ", "),
			settings, envelope.MaxMessage)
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

	return nodes, creds
}

func (n *node) url() string {
	return "nats://127.0.0.1:" + strconv.Itoa(n.client)
}

func event(delivery, body string) envelope.Envelope {
	return envelope.Envelope{
		Provider:   "github",
		Event:      "push",
		Delivery:   delivery,
		ReceivedAt: "2026-12-10T00:00:00Z",
		Payload:    []byte(body),
	}
}

// provisioned starts the cluster, connects to its first server alone, so that
// stopping that server drops the connection, and creates the three objects.
func provisioned(t *testing.T, run func([]*node, *health.State, natsjs.JetStream)) {
	t.Helper()

	nodes, creds := cluster(t)
	state := new(health.State)

	conn, err := Connect(nodes[0].url(), creds, state)
	check(err)

	t.Cleanup(conn.Close)

	bus, err := natsjs.New(conn)
	check(err)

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

func TestStorePublishesBodyUnchanged(t *testing.T) {
	t.Parallel()

	provisioned(t, func(_ []*node, _ *health.State, bus natsjs.JetStream) {
		store := Store(bus)

		// A signed 25 MB request, whose bytes no JSON encoder would keep.
		body := `{ "z" : 1 }` + strings.Repeat(" ", 25_000_000)

		err := store(t.Context(), event("big", body))
		if err != nil {
			t.Fatal(err)
		}

		stream, err := bus.Stream(t.Context(), "EVENTS")
		if err != nil {
			t.Fatal(err)
		}

		// Reading 25 MB takes longer than the client's default request timeout.
		ctx, cancel := context.WithTimeout(t.Context(), time.Minute)
		defer cancel()

		var stored *natsjs.RawStreamMsg

		// A direct get may reach a replica that has not applied the message yet.
		waitFor(t, "the stored message", func() bool {
			stored, err = stream.GetLastMsgForSubject(ctx, "events.github.push")

			return err == nil
		})

		want := map[string]string{
			"Event-Provider": "github", "Event-Name": "push", "Event-Delivery": "big",
			"Event-Received-At": "2026-12-10T00:00:00Z", "Event-Signature-Verified": "true",
			envelope.BodyHashHeader: envelope.BodyHash([]byte(body)), "Nats-Msg-Id": "github:big",
		}
		for name, value := range want {
			if got := stored.Header.Get(name); got != value {
				t.Errorf("header %s = %q, want %q", name, got, value)
			}
		}

		if string(stored.Data) != body {
			t.Error("stored body differs from the request bytes")
		}

		err = store(t.Context(), event("huge", strings.Repeat("x", envelope.MaxBody+1)))
		if !errors.Is(err, intake.ErrStoreLimit) {
			t.Fatalf("oversize body: %v", err)
		}
	})
}

func TestNewestReadsTheLatestMessage(t *testing.T) {
	t.Parallel()

	provisioned(t, func(_ []*node, _ *health.State, bus natsjs.JetStream) {
		_, found, err := Newest(t.Context(), bus, "events.github.push")
		if err != nil || found {
			t.Fatalf("empty subject: found %v, err %v", found, err)
		}

		check(Store(bus)(t.Context(), event("d1", `{"n":1}`)))

		var got Message

		waitFor(t, "the newest message", func() bool {
			got, found, err = Newest(t.Context(), bus, "events.github.push")

			return err == nil && found
		})

		if got.Header["Event-Delivery"] != "d1" || string(got.Body) != `{"n":1}` {
			t.Fatalf("newest message %+v", got)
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
	check(err)

	for _, got := range []string{
		fmt.Sprintf("%v %+v %#v %s", creds, creds, creds, creds.Seed),
		string(text),
		creds.Seed.LogValue().String(),
	} {
		if strings.Contains(got, value) {
			t.Fatalf("a secret leaked: %s", got)
		}
	}
}
