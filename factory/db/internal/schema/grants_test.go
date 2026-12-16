// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package schema_test

import (
	"database/sql"
	"errors"
	"fmt"
	"os"
	"strings"
	"testing"

	"github.com/lib/pq"

	"go.tbhb.dev/tbhbdev/factory/db/internal/schema"
)

func openRoleDB(t *testing.T, urlTemplate string) (string, *sql.DB) {
	t.Helper()

	url := fmt.Sprintf(urlTemplate, os.Getenv(portEnv), strings.ToLower(t.Name()))

	conn, err := sql.Open("postgres", url)
	if err != nil {
		t.Fatalf("open %s: %v", urlTemplate, err)
	}

	t.Cleanup(func() { warn("close connection", conn.Close()) })

	return url, conn
}

func mustExec(t *testing.T, conn *sql.DB, query string, args ...any) {
	t.Helper()

	_, err := conn.ExecContext(t.Context(), query, args...)
	if err != nil {
		t.Fatalf("%q: %v", query, err)
	}
}

func queryInt(t *testing.T, conn *sql.DB, query string) int64 {
	t.Helper()

	var value int64

	err := conn.QueryRowContext(t.Context(), query).Scan(&value)
	if err != nil {
		t.Fatalf("%q: %v", query, err)
	}

	return value
}

func assertDenied(t *testing.T, conn *sql.DB, query string, args ...any) {
	t.Helper()

	_, err := conn.ExecContext(t.Context(), query, args...)

	var pqErr *pq.Error
	if !errors.As(err, &pqErr) || pqErr.Code != "42501" {
		t.Fatalf("%q: error %v, want permission denied (42501)", query, err)
	}
}

// TestUpGrantsFactoryAppAndReadOnlyRoles verifies that Up grants public table privileges and default
// privileges to factory_app and factory_ro without superuser.
func TestUpGrantsFactoryAppAndReadOnlyRoles(t *testing.T) {
	t.Parallel()

	ownerConnURL, ownerConn := newDatabase(t)
	mustExec(t, ownerConn, "REVOKE USAGE, CREATE ON SCHEMA public FROM PUBLIC")

	err := schema.Up(t.Context(), ownerConnURL)
	if err != nil {
		t.Fatalf("up: %v", err)
	}

	appConnURL, appConn := openRoleDB(t, appURL)
	_, roConn := openRoleDB(t, roURL)

	state, err := schema.AppStatus(t.Context(), appConnURL)
	want := schema.State{Version: 5, Latest: 5, Dirty: false}

	if err != nil || state != want || state.Check() != nil {
		t.Fatalf("AppStatus = %+v, err %v, want %+v", state, err, want)
	}

	for _, conn := range []*sql.DB{appConn, roConn} {
		if version := queryInt(t, conn, "SELECT version FROM schema_migrations"); version != 5 {
			t.Fatalf("schema_migrations version = %d, want 5", version)
		}
	}

	if count := queryInt(t, roConn, "SELECT count(*) FROM schema_info"); count != 1 {
		t.Fatalf("ro read schema_info: count %d, want 1", count)
	}

	var userID string

	err = appConn.QueryRowContext(
		t.Context(),
		"INSERT INTO users (provider, provider_user_id, login) VALUES ('github', '101', 'appuser') RETURNING id",
	).Scan(&userID)
	if err != nil {
		t.Fatalf("app insert user: %v", err)
	}

	mustExec(t, appConn, "UPDATE users SET login = 'appuser2' WHERE id = $1", userID)
	mustExec(t, appConn, "DELETE FROM users WHERE id = $1", userID)
	assertDenied(t, appConn, "CREATE TABLE app_denied (id int)")
	assertDenied(t, roConn, "INSERT INTO users (provider, provider_user_id, login) VALUES ('github', 'ro', 'ro')")

	mustExec(t, ownerConn, "CREATE TABLE public.later_table (id int)")
	mustExec(t, appConn, "INSERT INTO public.later_table (id) VALUES (1)")
	mustExec(t, appConn, "UPDATE public.later_table SET id = 2")

	if got := queryInt(t, roConn, "SELECT id FROM public.later_table"); got != 2 {
		t.Fatalf("ro select later_table: got %d, want 2", got)
	}

	assertDenied(t, roConn, "INSERT INTO public.later_table (id) VALUES (3)")
	mustExec(t, appConn, "DELETE FROM public.later_table")
}

// TestUpReappliesGrantsAndAppStatusDetectsMissingGrants checks that AppStatus fails without grants
// and a repeat Up restores them even when no new migration runs.
func TestUpReappliesGrantsAndAppStatusDetectsMissingGrants(t *testing.T) {
	t.Parallel()

	ownerConnURL, ownerConn := newDatabase(t)

	err := schema.Up(t.Context(), ownerConnURL)
	if err != nil {
		t.Fatalf("initial up: %v", err)
	}

	mustExec(t, ownerConn, "REVOKE ALL ON schema_migrations FROM "+appRole+", "+roRole)

	appConnURL, _ := openRoleDB(t, appURL)
	_, roConn := openRoleDB(t, roURL)

	_, err = schema.AppStatus(t.Context(), appConnURL)

	var pqErr *pq.Error
	if !errors.As(err, &pqErr) || pqErr.Code != "42501" {
		t.Fatalf("AppStatus without grants: err %v, want permission denied (42501)", err)
	}

	err = schema.Up(t.Context(), ownerConnURL)
	if err != nil {
		t.Fatalf("repeat up: %v", err)
	}

	state, err := schema.AppStatus(t.Context(), appConnURL)
	if err != nil || state.Check() != nil {
		t.Fatalf("AppStatus after repeat up: state %+v, err %v", state, err)
	}

	if version := queryInt(t, roConn, "SELECT version FROM schema_migrations"); version != 5 {
		t.Fatalf("ro select schema_migrations after repeat up: version %d, want 5", version)
	}
}
