// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package jetstream

import (
	"testing"

	"github.com/nats-io/nats-server/v2/server"
	"github.com/nats-io/nats.go"

	natsjs "github.com/nats-io/nats.go/jetstream"

	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/domain/derive"
)

const notification = `{"receiver":"dispatcher",
"alerts":[{"fingerprint":"aa11"},{"fingerprint":"bb22"},{"fingerprint":"cc33"}]}`

func TestPublisherStoresEachAlertOnce(t *testing.T) {
	t.Parallel()

	srv, err := server.NewServer(&server.Options{
		Host: "127.0.0.1", Port: -1, JetStream: true, StoreDir: t.TempDir(), NoLog: true, NoSigs: true,
	})
	if err != nil {
		panic(err)
	}

	go srv.Start()

	t.Cleanup(srv.Shutdown)

	if !srv.ReadyForConnections(10e9) {
		t.Fatal("server not ready")
	}

	conn, err := nats.Connect(srv.ClientURL())
	if err != nil {
		panic(err)
	}

	t.Cleanup(conn.Close)

	bus, err := natsjs.New(conn)
	if err != nil {
		panic(err)
	}

	stream, err := bus.CreateStream(t.Context(), natsjs.StreamConfig{Name: "EVENTS", Subjects: []string{"events.>"}})
	if err != nil {
		panic(err)
	}

	parent := derive.Parent{
		Provider:    "grafana",
		Name:        "alert",
		Delivery:    "gf-1",
		Traceparent: "",
		Payload:     []byte(notification),
		Seq:         7,
	}

	// The second run is a repeat after a crash: every message is a duplicate.
	for range 2 {
		err = derive.Publish(t.Context(), parent, Publisher(bus))
		if err != nil {
			t.Fatal(err)
		}
	}

	info, err := stream.Info(t.Context())
	if err != nil {
		panic(err)
	}

	if info.State.Msgs != 3 {
		t.Fatalf("stream holds %d messages", info.State.Msgs)
	}

	stored, err := stream.GetLastMsgForSubject(t.Context(), "events.derived.grafana_alert")
	if err != nil {
		panic(err)
	}

	if got := stored.Header.Get("Event-Delivery"); got != "gf-1.cc33" {
		t.Fatalf("last message %q", got)
	}
}
