// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package tail_test

import (
	"fmt"
	"testing"
	"time"

	"github.com/nats-io/nats-server/v2/server"
	"github.com/nats-io/nats.go"
	"github.com/rogpeppe/go-internal/testscript"

	natsjs "github.com/nats-io/nats.go/jetstream"

	"go.tbhb.dev/tbhbdev/factory/events/envelope"
	"go.tbhb.dev/tbhbdev/factory/support/testkit"
)

// stream starts an in-process server with the EVENTS stream holding three
// events and returns its URL.
func stream(t *testing.T) string {
	t.Helper()

	srv, err := server.NewServer(&server.Options{Host: "127.0.0.1", Port: -1, JetStream: true, StoreDir: t.TempDir()})
	if err != nil {
		t.Fatal(err)

		return ""
	}

	go srv.Start()
	t.Cleanup(srv.Shutdown)

	if !srv.ReadyForConnections(10 * time.Second) {
		t.Fatal("server not ready")

		return ""
	}

	conn, err := nats.Connect(srv.ClientURL())
	if err != nil {
		t.Fatal(err)

		return ""
	}

	t.Cleanup(conn.Close)

	bus, err := natsjs.New(conn)
	if err != nil {
		t.Fatal(err)

		return ""
	}

	_, err = bus.CreateStream(t.Context(), natsjs.StreamConfig{Name: "EVENTS", Subjects: []string{"events.>"}})
	if err != nil {
		t.Fatal(err)

		return ""
	}

	for _, event := range []struct{ provider, name, delivery string }{
		{"github", "push", "d1"}, {"github", "push", "d2"}, {"grafana", "alert", "d3"},
	} {
		body := []byte(`{"n":"` + event.delivery + `"}`)
		msg := &nats.Msg{Subject: "events." + event.provider + "." + event.name, Data: body, Header: nats.Header{}}
		msg.Header.Set(envelope.BodyHashHeader, envelope.BodyHash(body))

		_, err = bus.PublishMsg(t.Context(), msg, natsjs.WithMsgID(event.provider+":"+event.delivery))
		if err != nil {
			t.Fatal(err)

			return ""
		}
	}

	return srv.ClientURL()
}

func TestTail(t *testing.T) {
	t.Parallel()

	url := stream(t)

	var params testscript.Params

	params.Dir = "testdata"
	params.Setup = func(env *testscript.Env) error {
		err := testkit.Setup(env)
		if err != nil {
			return fmt.Errorf("set up the shared environment: %w", err)
		}

		env.Setenv("BIN", testkit.LinkedBinary("TBHBDEV_EVENTS_BINARY"))
		env.Setenv("TBHBDEV_EVENTS_NATS_URL", url)
		env.Setenv("LATER", time.Now().Add(time.Hour).UTC().Format(time.RFC3339))

		return nil
	}

	testscript.Run(t, params)
}
