// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package schema_test

import (
	"database/sql"
	"errors"
	"net"
	"strconv"
	"testing"
	"time"

	// The test opens the database through the postgres driver.
	_ "github.com/lib/pq"

	embeddedpostgres "github.com/fergusstrange/embedded-postgres"

	"go.tbhb.dev/tbhbdev/factory/db/internal/schema"
)

const startTimeout = 3 * time.Minute

// startPostgres starts an embedded Postgres, which needs no Docker, and returns its address.
func startPostgres(t *testing.T) string {
	t.Helper()

	var lc net.ListenConfig

	listener, err := lc.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("reserve a port: %v", err)

		return ""
	}

	_, text, err := net.SplitHostPort(listener.Addr().String())
	if err != nil {
		t.Fatalf("read the port: %v", err)
	}

	err = listener.Close()
	if err != nil {
		t.Fatalf("release the port: %v", err)
	}

	port, err := strconv.ParseUint(text, 10, 32)
	if err != nil {
		t.Fatalf("parse the port: %v", err)
	}

	dir := t.TempDir()
	server := embeddedpostgres.NewDatabase(embeddedpostgres.DefaultConfig().
		Version(embeddedpostgres.V16).
		Port(uint32(port)).
		RuntimePath(dir + "/run").
		CachePath(dir + "/cache").
		StartTimeout(startTimeout))

	err = server.Start()
	if err != nil {
		t.Fatalf("start embedded postgres: %v", err)
	}

	t.Cleanup(func() {
		stopErr := server.Stop()
		if stopErr != nil {
			t.Errorf("stop embedded postgres: %v", stopErr)
		}
	})

	return "postgres://postgres:postgres@127.0.0.1:" + text + "/postgres?sslmode=disable"
}

// exec runs a statement against the database at url.
func exec(t *testing.T, url, statement string) {
	t.Helper()

	conn, err := sql.Open("postgres", url)
	if err != nil {
		t.Fatalf("open database: %v", err)
	}

	defer func() { _ = conn.Close() }()

	_, err = conn.ExecContext(t.Context(), statement)
	if err != nil {
		t.Fatalf("%s: %v", statement, err)
	}
}

// TestUpThenCheck expects an empty database to fail the check, then Up to create schema_info and the check
// to pass at the latest version, and a second Up to change nothing.
func TestUpThenCheck(t *testing.T) {
	t.Parallel()

	url := startPostgres(t)

	state, err := schema.Status(url)
	if err != nil || !errors.Is(state.Check(), schema.ErrBehind) {
		t.Fatalf("empty database: state %+v, error %v, want a behind schema", state, err)
	}

	for range 2 {
		err = schema.Up(url)
		if err != nil {
			t.Fatalf("up: %v", err)
		}
	}

	state, err = schema.Status(url)
	if err != nil || state.Version != 1 || state.Check() != nil {
		t.Fatalf("after up: state %+v, error %v, want version 1 and a passing check", state, err)
	}

	exec(t, url, "SELECT id FROM schema_info")
}

// TestCheckFailsWhenDirty marks the schema dirty and expects the check to fail while Status still reads it.
func TestCheckFailsWhenDirty(t *testing.T) {
	t.Parallel()

	url := startPostgres(t)

	err := schema.Up(url)
	if err != nil {
		t.Fatalf("up: %v", err)
	}

	exec(t, url, "UPDATE schema_migrations SET dirty = true")

	state, err := schema.Status(url)
	if err != nil || !state.Dirty || !errors.Is(state.Check(), schema.ErrDirty) {
		t.Fatalf("dirty schema: state %+v, error %v, want a dirty state that fails the check", state, err)
	}
}
