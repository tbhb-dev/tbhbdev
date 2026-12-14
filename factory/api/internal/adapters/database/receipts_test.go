// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package database_test

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"sync"
	"testing"

	"github.com/fergusstrange/embedded-postgres/v2/eptest"
	_ "github.com/lib/pq"

	"go.tbhb.dev/tbhbdev/factory/api/internal/adapters/database"
)

const fixtureUUID = "abcdef12-1234-4234-8234-123456789abc"

type requestID struct{}

var errRevoked = errors.New("principal revoked")

// receiptFixture opens the API's pool on a database with the receipt migrations and an items table.
func receiptFixture(t *testing.T) (*database.DB, *sql.DB) {
	t.Helper()

	postgres := eptest.Start(t)
	conn, err := sql.Open("postgres", postgres.ConnectionURL())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = conn.Close() })

	for _, name := range []string{"0004_write_receipts", "0005_write_receipt_responses"} {
		migration, err := os.ReadFile("../../../../db/internal/schema/migrations/" + name + ".up.sql")
		if err != nil {
			t.Fatal(err)
		}
		if _, err := conn.ExecContext(t.Context(), string(migration)); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := conn.ExecContext(t.Context(), "CREATE TABLE items (name text NOT NULL)"); err != nil {
		t.Fatal(err)
	}

	urlFile := filepath.Join(t.TempDir(), "database_url")
	if err := os.WriteFile(urlFile, []byte(postgres.ConnectionURL()+"\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	db, err := database.OpenFile(urlFile)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { db.Close() })

	return db, conn
}

func receipt(input string) database.Receipt {
	return database.Receipt{
		Env: "test", Principal: "cli", Operation: "create-item", Target: "/items", Key: fixtureUUID,
		Hash: sha256.Sum256([]byte(input)),
	}
}

func count(t *testing.T, conn *sql.DB, table string) int {
	t.Helper()
	var n int
	if err := conn.QueryRowContext(t.Context(), "SELECT count(*) FROM "+table).Scan(&n); err != nil {
		t.Fatal(err)
	}

	return n
}

func insertItem(ctx context.Context, tx *sql.Tx) (database.Response, error) {
	if _, err := tx.ExecContext(ctx, "INSERT INTO items VALUES ('one')"); err != nil {
		return database.Response{}, err
	}

	return database.Response{
		Status: 201, Body: []byte(`{"name":"one"}`), Header: map[string][]string{"Location": {"/items/one"}},
	}, nil
}

func allow(context.Context) error { return nil }

func TestWriteOnce(t *testing.T) {
	db, conn := receiptFixture(t)

	t.Run("a race commits one mutation and replays the response", func(t *testing.T) {
		var (
			wg        sync.WaitGroup
			responses [2]database.Response
			replayed  [2]bool
			errs      [2]error
		)
		ready := make(chan struct{})
		for i := range responses {
			wg.Go(func() {
				<-ready
				responses[i], replayed[i], errs[i] = db.WriteOnce(t.Context(), receipt("race"), allow, insertItem)
			})
		}
		close(ready)
		wg.Wait()

		for _, err := range errs {
			if err != nil {
				t.Fatal(err)
			}
		}
		if replayed[0] == replayed[1] {
			t.Fatalf("replayed = %v, want exactly one replay", replayed)
		}
		if !reflect.DeepEqual(responses[0], responses[1]) || responses[0].Status != 201 {
			t.Fatalf("responses = %+v, want the same saved response", responses)
		}
		if n := count(t, conn, "items"); n != 1 {
			t.Fatalf("items = %d, want 1", n)
		}
		var status int
		var body, headers string
		if err := conn.QueryRowContext(t.Context(),
			"SELECT response_status, response_body::text, response_headers::text FROM write_receipts",
		).Scan(&status, &body, &headers); err != nil {
			t.Fatal(err)
		}
		if status != 201 || body != `\x7b226e616d65223a226f6e65227d` || headers != `{"Location": ["/items/one"]}` {
			t.Fatalf("saved %d %q %q", status, body, headers)
		}
	})

	t.Run("a changed input reuses the key", func(t *testing.T) {
		revoked := func(context.Context) error { return errRevoked }
		if _, _, err := db.WriteOnce(t.Context(), receipt("changed"), allow, insertItem); !errors.Is(err, database.ErrKeyReused) {
			t.Fatalf("error = %v, want %v", err, database.ErrKeyReused)
		}
		// The caller check comes first, so a revoked caller learns nothing about the key.
		if _, _, err := db.WriteOnce(t.Context(), receipt("changed"), revoked, insertItem); !errors.Is(err, errRevoked) {
			t.Fatalf("error = %v, want %v", err, errRevoked)
		}
		if n := count(t, conn, "items"); n != 1 {
			t.Fatalf("items = %d, want 1", n)
		}
	})

	t.Run("a replay reauthorizes with the retry's metadata", func(t *testing.T) {
		var seen string
		check := func(ctx context.Context) error {
			seen, _ = ctx.Value(requestID{}).(string)

			return nil
		}
		ctx := context.WithValue(t.Context(), requestID{}, "retry-2")
		response, replayed, err := db.WriteOnce(ctx, receipt("race"), check, insertItem)
		if err != nil || !replayed || response.Status != 201 || seen != "retry-2" {
			t.Fatalf("replay = %+v, %t, %v with request %q", response, replayed, err, seen)
		}

		denied, replayed, err := db.WriteOnce(ctx, receipt("race"), func(context.Context) error { return errRevoked }, insertItem)
		if !errors.Is(err, errRevoked) || replayed || denied.Body != nil {
			t.Fatalf("revoked replay = %+v, %t, %v, want an error and no body", denied, replayed, err)
		}
	})

	t.Run("a rollback leaves neither the change nor the receipt", func(t *testing.T) {
		const key = "11111111-1234-4234-8234-123456789abc"
		failing := receipt("rollback")
		failing.Key = key
		boom := errors.New("boom")
		_, _, err := db.WriteOnce(t.Context(), failing, allow, func(ctx context.Context, tx *sql.Tx) (database.Response, error) {
			if _, err := insertItem(ctx, tx); err != nil {
				return database.Response{}, err
			}

			return database.Response{}, boom
		})
		if !errors.Is(err, boom) {
			t.Fatalf("error = %v, want %v", err, boom)
		}
		if items, receipts := count(t, conn, "items"), count(t, conn, "write_receipts"); items != 1 || receipts != 1 {
			t.Fatalf("items = %d, receipts = %d, want only the earlier committed write", items, receipts)
		}
		// The key stays free for a retry.
		if _, replayed, err := db.WriteOnce(t.Context(), failing, allow, insertItem); err != nil || replayed {
			t.Fatalf("retry = %t, %v, want a fresh write", replayed, err)
		}
	})

	t.Run("a busy claim asks for a retry", func(t *testing.T) {
		busy := receipt("busy")
		busy.Key = "22222222-1234-4234-8234-123456789abc"
		held, release := make(chan struct{}), make(chan struct{})
		done := make(chan error, 1)
		go func() {
			_, _, err := db.WriteOnce(t.Context(), busy, allow, func(ctx context.Context, tx *sql.Tx) (database.Response, error) {
				close(held)
				<-release

				return insertItem(ctx, tx)
			})
			done <- err
		}()
		<-held

		_, _, err := db.WriteOnce(t.Context(), busy, allow, insertItem)
		close(release)
		if !errors.Is(err, database.ErrInProgress) {
			t.Fatalf("error = %v, want %v", err, database.ErrInProgress)
		}
		if err := <-done; err != nil {
			t.Fatal(err)
		}
	})
}
