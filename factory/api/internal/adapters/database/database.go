// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package database connects the API to the factory database through PgBouncer.
package database

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"github.com/lib/pq"
)

// ErrDirty reports a schema that a failed migration left half applied.
var ErrDirty = errors.New("schema is dirty")

// DB is a lazy connection pool to the factory database.
type DB struct{ pool *sql.DB }

// OpenFile reads DATABASE_URL from the file at path and opens a pool for it.
// The pool connects on first use, so a database that is down does not stop the start.
func OpenFile(path string) (*DB, error) {
	data, err := os.ReadFile(filepath.Clean(path))
	if err != nil {
		return nil, fmt.Errorf("read DATABASE_URL file: %w", err)
	}

	config, err := pq.NewConfig(strings.TrimSpace(string(data)))
	if err != nil {
		return nil, fmt.Errorf("parse DATABASE_URL: %w", err)
	}

	// Send Parse and Bind together on an unnamed statement, so PgBouncer
	// cannot release the server connection between them in transaction mode.
	config.BinaryParameters = true
	connector, err := pq.NewConnectorConfig(config)
	if err != nil {
		return nil, fmt.Errorf("configure database connector: %w", err)
	}

	pool := sql.OpenDB(connector)

	return &DB{pool: pool}, nil
}

// Close releases every connection.
func (d *DB) Close() { _ = d.pool.Close() }

// Ping fails unless the database answers.
func (d *DB) Ping(ctx context.Context) error {
	if err := d.pool.PingContext(ctx); err != nil {
		return fmt.Errorf("ping database: %w", err)
	}

	return nil
}

// SchemaVersion returns the migration version in decimal and fails on a dirty schema.
func (d *DB) SchemaVersion(ctx context.Context) (string, error) {
	var (
		version int64
		dirty   bool
	)

	err := d.pool.QueryRowContext(ctx, "SELECT version, dirty FROM schema_migrations").Scan(&version, &dirty)
	if err != nil {
		return "", fmt.Errorf("read schema version: %w", err)
	}

	if dirty {
		return "", fmt.Errorf("version %d: %w", version, ErrDirty)
	}

	return strconv.FormatInt(version, 10), nil
}
