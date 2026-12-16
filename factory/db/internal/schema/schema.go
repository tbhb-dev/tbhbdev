// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package schema applies the embedded forward-only migrations to Postgres and reports the schema version.
package schema

import (
	"context"
	"database/sql"
	"embed"
	"errors"
	"fmt"
	"os"

	"github.com/golang-migrate/migrate/v4"
	"github.com/golang-migrate/migrate/v4/database/postgres"
	"github.com/golang-migrate/migrate/v4/source"
	"github.com/golang-migrate/migrate/v4/source/iofs"
	"github.com/lib/pq"
)

const (
	grantSchemaUsage = "GRANT USAGE ON SCHEMA public TO factory_app, factory_ro"
	grantAppTables   = "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO factory_app"
	grantROTables    = "GRANT SELECT ON ALL TABLES IN SCHEMA public TO factory_ro"
	defaultAppTables = "ALTER DEFAULT PRIVILEGES FOR ROLE factory_owner IN SCHEMA public " +
		"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO factory_app"
	defaultROTables = "ALTER DEFAULT PRIVILEGES FOR ROLE factory_owner IN SCHEMA public " +
		"GRANT SELECT ON TABLES TO factory_ro"
)

//go:embed migrations/*.sql
var files embed.FS

// ErrBehind reports a schema that is not at the embedded latest version.
var ErrBehind = errors.New("schema is not at the latest version")

// ErrDirty reports a schema that a failed migration left half applied.
var ErrDirty = errors.New("schema is dirty")

// ErrInvalidVersion reports a negative version number stored in schema_migrations.
var ErrInvalidVersion = errors.New("schema version is negative")

// State is the schema version of a database against the embedded latest version.
type State struct {
	Version uint
	Latest  uint
	Dirty   bool
}

// Check fails unless the schema is at the embedded latest version and not dirty.
func (s State) Check() error {
	if s.Dirty {
		return fmt.Errorf("version %d: %w", s.Version, ErrDirty)
	}

	if s.Version != s.Latest {
		return fmt.Errorf("version %d, latest %d: %w", s.Version, s.Latest, ErrBehind)
	}

	return nil
}

// Up applies every embedded migration the database has not applied and grants table privileges to the app and
// read-only roles.
func Up(ctx context.Context, url string) error {
	return withMigrate(url, func(migrator *migrate.Migrate, conn *sql.DB, _ uint) error {
		err := migrator.Up()
		if err != nil && !errors.Is(err, migrate.ErrNoChange) {
			return fmt.Errorf("apply migrations: %w", err)
		}

		return grantRoles(ctx, conn)
	})
}

// grantRoles grants table and default privileges on public tables to factory_app and factory_ro.
func grantRoles(ctx context.Context, conn *sql.DB) error {
	for _, stmt := range []string{
		grantSchemaUsage,
		grantAppTables,
		grantROTables,
		defaultAppTables,
		defaultROTables,
	} {
		_, err := conn.ExecContext(ctx, stmt)
		if err != nil {
			return fmt.Errorf("apply grants: %w", err)
		}
	}

	return nil
}

// Status reads the schema version and the dirty flag. A database with no migration applied is at version 0.
func Status(url string) (State, error) {
	var state State

	err := withMigrate(url, func(migrator *migrate.Migrate, _ *sql.DB, latest uint) error {
		version, dirty, err := migrator.Version()
		if err != nil && !errors.Is(err, migrate.ErrNilVersion) {
			return fmt.Errorf("read version: %w", err)
		}

		state = State{Version: version, Latest: latest, Dirty: dirty}

		return nil
	})

	return state, err
}

// AppStatus reads schema_migrations using the runtime connection (such as factory_app via PgBouncer).
func AppStatus(ctx context.Context, url string) (State, error) {
	latest, err := embeddedLatest()
	if err != nil {
		return State{}, err
	}

	config, err := pq.NewConfig(url)
	if err != nil {
		return State{}, fmt.Errorf("parse database url: %w", err)
	}

	// Send Parse and Bind together on an unnamed statement for PgBouncer transaction pooling.
	config.BinaryParameters = true

	connector, err := pq.NewConnectorConfig(config)
	if err != nil {
		return State{}, fmt.Errorf("configure database connector: %w", err)
	}

	conn := sql.OpenDB(connector)

	defer func() { _ = conn.Close() }()

	var (
		version int64
		dirty   bool
	)

	err = conn.QueryRowContext(ctx, "SELECT version, dirty FROM schema_migrations LIMIT 1").Scan(&version, &dirty)
	if errors.Is(err, sql.ErrNoRows) {
		return State{Version: 0, Latest: latest, Dirty: false}, nil
	}

	if err != nil {
		return State{}, fmt.Errorf("read schema_migrations as factory_app: %w", err)
	}

	if version < 0 {
		return State{}, fmt.Errorf("version %d: %w", version, ErrInvalidVersion)
	}

	return State{Version: uint(version), Latest: latest, Dirty: dirty}, nil
}

// embeddedLatest opens the embedded migration source, reads its highest version, and closes it.
func embeddedLatest() (uint, error) {
	src, err := iofs.New(files, "migrations")
	if err != nil {
		return 0, fmt.Errorf("open migrations: %w", err)
	}

	defer func() { _ = src.Close() }()

	return latestVersion(src)
}

// withMigrate opens the database and the embedded source, runs run with the highest embedded version, and closes both.
func withMigrate(url string, run func(migrator *migrate.Migrate, conn *sql.DB, latest uint) error) error {
	src, err := iofs.New(files, "migrations")
	if err != nil {
		return fmt.Errorf("open migrations: %w", err)
	}

	latest, err := latestVersion(src)
	if err != nil {
		_ = src.Close()

		return err
	}

	conn, err := sql.Open("postgres", url)
	if err != nil {
		_ = src.Close()

		return fmt.Errorf("open database: %w", err)
	}

	driver, err := postgres.WithInstance(conn, new(postgres.Config))
	if err != nil {
		_ = src.Close()
		_ = conn.Close()

		return fmt.Errorf("connect database: %w", err)
	}

	migrator, err := migrate.NewWithInstance("iofs", src, "postgres", driver)
	if err != nil {
		_ = src.Close()
		_ = driver.Close()

		return fmt.Errorf("start migrate: %w", err)
	}

	defer func() { _, _ = migrator.Close() }()

	return run(migrator, conn, latest)
}

// latestVersion returns the highest version in the source.
func latestVersion(src source.Driver) (uint, error) {
	version, err := src.First()
	if err != nil {
		return 0, fmt.Errorf("find first migration: %w", err)
	}

	for {
		next, nextErr := src.Next(version)
		if errors.Is(nextErr, os.ErrNotExist) {
			return version, nil
		}

		if nextErr != nil {
			return 0, fmt.Errorf("find migration after %d: %w", version, nextErr)
		}

		version = next
	}
}
