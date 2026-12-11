// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package schema_test

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"net"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"

	// The test opens the database through the postgres driver.
	_ "github.com/lib/pq"

	embeddedpostgres "github.com/fergusstrange/embedded-postgres"

	"go.tbhb.dev/tbhbdev/factory/db/internal/schema"
)

const (
	startTimeout = 3 * time.Minute
	portEnv      = "TBHBDEV_DB_TEST_PORT"
	databaseURL  = "postgres://postgres:postgres@127.0.0.1:%s/%s?sslmode=disable"
)

// TestMain starts the embedded Postgres. It needs no Docker.
func TestMain(m *testing.M) {
	os.Exit(runWithPostgres(m))
}

func runWithPostgres(m *testing.M) int {
	dir, err := os.MkdirTemp("", "tbhbdev-db-*")
	if err != nil {
		fmt.Fprintln(os.Stderr, "make a temporary folder:", err)

		return 1
	}

	defer func() { warn("remove the temporary folder", os.RemoveAll(dir)) }()

	var lc net.ListenConfig

	listener, err := lc.Listen(context.Background(), "tcp", "127.0.0.1:0")
	if err != nil {
		fmt.Fprintln(os.Stderr, "reserve a port:", err)

		return 1
	}

	_, text, err := net.SplitHostPort(listener.Addr().String())
	if err != nil {
		fmt.Fprintln(os.Stderr, "read the port:", err)

		return 1
	}

	port, err := strconv.ParseUint(text, 10, 32)
	if err != nil {
		fmt.Fprintln(os.Stderr, "parse the port:", err)

		return 1
	}

	warn("release the port", listener.Close())
	warn("share the port", os.Setenv(portEnv, text))

	server := embeddedpostgres.NewDatabase(embeddedpostgres.DefaultConfig().
		Version(embeddedpostgres.V16).
		Port(uint32(port)).
		RuntimePath(filepath.Join(dir, "run")).
		CachePath(filepath.Join(dir, "cache")).
		StartTimeout(startTimeout))

	err = server.Start()
	if err != nil {
		fmt.Fprintln(os.Stderr, "start embedded postgres:", err)

		return 1
	}

	defer func() { warn("stop embedded postgres", server.Stop()) }()

	return m.Run()
}

// warn prints a cleanup failure, which does not fail the run.
func warn(what string, err error) {
	if err != nil {
		fmt.Fprintf(os.Stderr, "%s: %v\n", what, err)
	}
}

// newDatabase creates an empty database and returns its address and a connection to it.
func newDatabase(t *testing.T) (string, *sql.DB) {
	t.Helper()

	admin, err := sql.Open("postgres", fmt.Sprintf(databaseURL, os.Getenv(portEnv), "postgres"))
	if err != nil {
		t.Fatalf("open admin connection: %v", err)
	}

	defer func() { warn("close admin connection", admin.Close()) }()

	name := strings.ToLower(t.Name())

	_, err = admin.ExecContext(t.Context(), "CREATE DATABASE "+name)
	if err != nil {
		t.Fatalf("create database: %v", err)
	}

	url := fmt.Sprintf(databaseURL, os.Getenv(portEnv), name)

	conn, err := sql.Open("postgres", url)
	if err != nil {
		t.Fatalf("open database: %v", err)
	}

	t.Cleanup(func() { warn("close database", conn.Close()) })

	return url, conn
}

// TestUpThenCheck expects an empty database to fail the check, then Up to create schema_info
// and the check to pass at the latest version, and a second Up to change nothing.
func TestUpThenCheck(t *testing.T) {
	t.Parallel()

	url, conn := newDatabase(t)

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
	if want := (schema.State{Version: 1, Latest: 1, Dirty: false}); err != nil || state != want ||
		state.Check() != nil {
		t.Fatalf(
			"after up: state %+v, error %v, check %v, want %+v and a passing check",
			state,
			err,
			state.Check(),
			want,
		)
	}

	var rows int

	err = conn.QueryRowContext(t.Context(), "SELECT count(*) FROM schema_info").Scan(&rows)
	if err != nil || rows != 1 {
		t.Fatalf("schema_info rows %d, error %v, want 1 row", rows, err)
	}
}

// TestCheckFailsWhenDirty marks the schema dirty and expects the check to fail while Status still reads it.
func TestCheckFailsWhenDirty(t *testing.T) {
	t.Parallel()

	url, conn := newDatabase(t)

	err := schema.Up(url)
	if err != nil {
		t.Fatalf("up: %v", err)
	}

	_, err = conn.ExecContext(t.Context(), "UPDATE schema_migrations SET dirty = true")
	if err != nil {
		t.Fatalf("mark dirty: %v", err)
	}

	state, err := schema.Status(url)
	if err != nil || !state.Dirty || !errors.Is(state.Check(), schema.ErrDirty) {
		t.Fatalf("dirty schema: state %+v, error %v, want a dirty state that fails the check", state, err)
	}
}
