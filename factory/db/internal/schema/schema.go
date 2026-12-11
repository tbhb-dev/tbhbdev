// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package schema applies the embedded forward-only migrations to Postgres and reports the schema version.
package schema

import (
	"database/sql"
	"embed"
	"errors"
	"fmt"
	"os"

	"github.com/golang-migrate/migrate/v4"
	"github.com/golang-migrate/migrate/v4/database/postgres"
	"github.com/golang-migrate/migrate/v4/source"
	"github.com/golang-migrate/migrate/v4/source/iofs"
)

//go:embed migrations/*.sql
var files embed.FS

// ErrBehind reports a schema that is not at the embedded latest version.
var ErrBehind = errors.New("schema is not at the latest version")

// ErrDirty reports a schema that a failed migration left half applied.
var ErrDirty = errors.New("schema is dirty")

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

// Up applies every embedded migration the database has not applied.
func Up(url string) error {
	return withMigrate(url, func(migrator *migrate.Migrate, _ uint) error {
		err := migrator.Up()
		if err != nil && !errors.Is(err, migrate.ErrNoChange) {
			return fmt.Errorf("apply migrations: %w", err)
		}

		return nil
	})
}

// Status reads the schema version and the dirty flag. A database with no migration applied is at version 0.
func Status(url string) (State, error) {
	var state State

	err := withMigrate(url, func(migrator *migrate.Migrate, latest uint) error {
		version, dirty, err := migrator.Version()
		if err != nil && !errors.Is(err, migrate.ErrNilVersion) {
			return fmt.Errorf("read version: %w", err)
		}

		state = State{Version: version, Latest: latest, Dirty: dirty}

		return nil
	})

	return state, err
}

// withMigrate opens the database and the embedded source, runs run with the highest embedded version, and closes both.
func withMigrate(url string, run func(migrator *migrate.Migrate, latest uint) error) error {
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

	return run(migrator, latest)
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
