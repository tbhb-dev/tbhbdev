// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package database connects the API to the factory database through PgBouncer.
package database

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

// ErrDirty reports a schema that a failed migration left half applied.
var ErrDirty = errors.New("schema is dirty")

// DB is a lazy connection pool to the factory database.
type DB struct{ pool *pgxpool.Pool }

// OpenFile reads DATABASE_URL from the file at path and opens a pool for it.
// The pool connects on first use, so a database that is down does not stop the start.
func OpenFile(ctx context.Context, path string) (*DB, error) {
	data, err := os.ReadFile(filepath.Clean(path))
	if err != nil {
		return nil, fmt.Errorf("read DATABASE_URL file: %w", err)
	}

	config, err := pgxpool.ParseConfig(strings.TrimSpace(string(data)))
	if err != nil {
		return nil, fmt.Errorf("parse DATABASE_URL: %w", err)
	}
	// PgBouncer in transaction mode can hand each statement to another server
	// connection, so keep prepared statements out of the session.
	config.ConnConfig.DefaultQueryExecMode = pgx.QueryExecModeCacheDescribe

	pool, err := pgxpool.NewWithConfig(ctx, config)
	if err != nil {
		return nil, fmt.Errorf("open database pool: %w", err)
	}

	return &DB{pool: pool}, nil
}

// Close releases every connection.
func (d *DB) Close() { d.pool.Close() }

// Ping fails unless the database answers.
func (d *DB) Ping(ctx context.Context) error {
	if err := d.pool.Ping(ctx); err != nil {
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

	err := d.pool.QueryRow(ctx, "SELECT version, dirty FROM schema_migrations").Scan(&version, &dirty)
	if err != nil {
		return "", fmt.Errorf("read schema version: %w", err)
	}

	if dirty {
		return "", fmt.Errorf("version %d: %w", version, ErrDirty)
	}

	return strconv.FormatInt(version, 10), nil
}
