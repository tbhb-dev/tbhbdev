// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"database/sql"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/fergusstrange/embedded-postgres/v2/eptest"
	"github.com/lib/pq"
	"github.com/nats-io/nats-server/v2/server"
	"github.com/nats-io/nats.go"
	"github.com/nats-io/nats.go/jetstream"

	"go.tbhb.dev/tbhbdev/factory/events/internal/cli"
)

const archiveWait = 20 * time.Second

func TestServeArchivesGitHubDelivery(t *testing.T) {
	t.Parallel()

	busURL := eventStream(t)
	adminURL := eptest.Start(t).ConnectionURL()
	admin := openPostgres(t, adminURL)
	executeSQL(t, admin, "CREATE ROLE gateway_app LOGIN PASSWORD 'archive-test'")
	executeSQL(t, admin, "CREATE DATABASE gateway")

	dsn, err := url.Parse(adminURL)
	if err != nil {
		t.Fatal(err)

		return
	}

	dsn.Path, dsn.RawPath = "/gateway", ""
	owner := openPostgres(t, dsn.String())
	executeSQL(t, owner, "ALTER DEFAULT PRIVILEGES GRANT SELECT, INSERT ON TABLES TO gateway_app")

	dsn.User = url.UserPassword("gateway_app", "archive-test")
	dbFile := filepath.Join(t.TempDir(), "database-url")

	err = os.WriteFile(dbFile, []byte(dsn.String()+"\n"), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	const secret = "archive-webhook-test"

	address := freeAddr(t)
	base := "http://" + address
	env := map[string]string{
		"TBHBDEV_EVENTS_NATS_URL":          busURL,
		"TBHBDEV_EVENTS_GITHUB_SECRET":     secret,
		"TBHBDEV_EVENTS_DATABASE_URL_FILE": dbFile,
	}

	ctx, cancel := context.WithCancel(t.Context())
	done := make(chan int, 1)

	var stdout, stderr strings.Builder
	go func() {
		done <- cli.Run(ctx, []string{serveLeaf, listenFlag, address}, &stdout, &stderr, func(key string) string {
			return env[key]
		})
	}()

	t.Cleanup(func() {
		cancel()

		if code := <-done; code != 0 {
			t.Errorf("serve exited %d: %s", code, stderr.String())
		}
	})

	waitForHealth(t, address)

	const body = "{ \"zen\": \"keep the signed bytes\" }"
	postGitHub(t, base, secret, body)
	postGitHub(t, base, secret, body)

	// Intake still accepts requests while Postgres cannot store them.
	migration, err := os.ReadFile("../adapters/archive/0001_events.sql")
	if err != nil {
		t.Fatal(err)
	}

	executeSQL(t, owner, string(migration))

	deadline := time.Now().Add(archiveWait)

	for {
		var (
			count int
			got   string
		)

		queryErr := owner.QueryRowContext(t.Context(), `
			SELECT count(*), max(convert_from(payload, 'UTF8')) FROM events
			WHERE provider = 'github' AND delivery_id = 'archive-test' AND event_name = 'ping'
		`).Scan(&count, &got)
		if queryErr == nil && count == 1 && got == body {
			break
		}

		if time.Now().After(deadline) {
			t.Fatalf("archived count %d, body %q, query error %v", count, got, queryErr)
		}

		time.Sleep(50 * time.Millisecond)
	}
}

func eventStream(t *testing.T) string {
	t.Helper()

	opts := new(server.Options)
	opts.Host, opts.Port, opts.JetStream, opts.StoreDir = "127.0.0.1", -1, true, t.TempDir()

	node, err := server.NewServer(opts)
	if err != nil {
		t.Fatal(err)
	}

	go node.Start()

	t.Cleanup(node.Shutdown)

	if !node.ReadyForConnections(archiveWait) {
		t.Fatal("NATS server not ready")
	}

	conn, err := nats.Connect(node.ClientURL())
	if err != nil {
		t.Fatal(err)
	}

	t.Cleanup(conn.Close)

	bus, err := jetstream.New(conn)
	if err != nil {
		t.Fatal(err)

		return ""
	}

	config := new(jetstream.StreamConfig)
	config.Name, config.Subjects = "EVENTS", []string{"events.>"}

	_, err = bus.CreateStream(t.Context(), *config)
	if err != nil {
		t.Fatal(err)
	}

	return node.ClientURL()
}

func openPostgres(t *testing.T, dsn string) *sql.DB {
	t.Helper()

	connector, err := pq.NewConnector(dsn)
	if err != nil {
		t.Fatal(err)
	}

	db := sql.OpenDB(connector)

	t.Cleanup(func() { _ = db.Close() })

	return db
}

func executeSQL(t *testing.T, db *sql.DB, query string) {
	t.Helper()

	_, err := db.ExecContext(t.Context(), query)
	if err != nil {
		t.Fatal(err)
	}
}

func postGitHub(t *testing.T, base, secret, body string) {
	t.Helper()

	mac := hmac.New(sha256.New, []byte(secret))
	_, _ = mac.Write([]byte(body))

	req, err := http.NewRequestWithContext(
		t.Context(),
		http.MethodPost,
		base+"/webhooks/github",
		strings.NewReader(body),
	)
	if err != nil {
		t.Fatal(err)

		return
	}

	req.Header.Set("X-Hub-Signature-256", fmt.Sprintf("sha256=%x", mac.Sum(nil)))
	req.Header.Set("X-Github-Event", "ping")
	req.Header.Set("X-Github-Delivery", "archive-test")

	res, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)

		return
	}
	defer res.Body.Close()

	if res.StatusCode != http.StatusAccepted {
		t.Fatalf("POST status = %d, want 202", res.StatusCode)
	}
}
