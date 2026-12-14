// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package database

import (
	"bytes"
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"

	"github.com/lib/pq"
)

var (
	// ErrInProgress reports a claim that another request still holds.
	ErrInProgress = errors.New("request in progress")
	// ErrKeyReused reports a key that an earlier request used with different input.
	ErrKeyReused = errors.New("idempotency key reused with different input")
)

// claimWait is how long a retry waits for the request that holds the claim.
const claimWait = "1s"

// lockNotAvailable is the Postgres error code for a lock that outlasted lock_timeout.
const lockNotAvailable = "55P03"

// Receipt scopes one idempotency key. An empty Subject stores no subject.
type Receipt struct {
	Env, Principal, Subject, Operation, Target, Key string
	Hash                                            [sha256.Size]byte
}

// Response is the status, safe body, and headers a retry replays.
type Response struct {
	Status int
	Body   []byte
	Header map[string][]string
}

// WriteOnce claims the receipt, runs mutate, and saves the response in one transaction.
// A retry with the same input calls authorize and then returns the saved response with true.
// An error from mutate rolls back both the change and the receipt.
func (d *DB) WriteOnce(
	ctx context.Context,
	receipt Receipt,
	authorize func(context.Context) error,
	mutate func(context.Context, *sql.Tx) (Response, error),
) (Response, bool, error) {
	tx, err := d.pool.BeginTx(ctx, nil)
	if err != nil {
		return Response{}, false, fmt.Errorf("begin write: %w", err)
	}

	defer func() { _ = tx.Rollback() }()

	if _, err := tx.ExecContext(ctx, "SET LOCAL lock_timeout = '"+claimWait+"'"); err != nil {
		return Response{}, false, fmt.Errorf("set claim wait: %w", err)
	}

	subject := sql.NullString{String: receipt.Subject, Valid: receipt.Subject != ""}

	// A concurrent claim for the same key waits here until the first transaction ends.
	var id string
	err = tx.QueryRowContext(ctx, `
		INSERT INTO write_receipts (env, principal, subject, operation, target, key, request_hash)
		VALUES ($1, $2, $3, $4, $5, $6, $7)
		ON CONFLICT ON CONSTRAINT write_receipts_env_principal_subject_operation_target_key_key DO NOTHING
		RETURNING id`,
		receipt.Env, receipt.Principal, subject, receipt.Operation, receipt.Target, receipt.Key, receipt.Hash[:],
	).Scan(&id)

	var pgErr *pq.Error

	switch {
	case errors.As(err, &pgErr) && pgErr.Code == lockNotAvailable:
		return Response{}, false, ErrInProgress
	case errors.Is(err, sql.ErrNoRows):
		return replay(ctx, tx, receipt, subject, authorize)
	case err != nil:
		return Response{}, false, fmt.Errorf("claim receipt: %w", err)
	}

	response, err := mutate(ctx, tx)
	if err != nil {
		return Response{}, false, err
	}

	headers, err := json.Marshal(response.Header)
	if err != nil {
		return Response{}, false, fmt.Errorf("encode response headers: %w", err)
	}

	if _, err := tx.ExecContext(ctx, `
		UPDATE write_receipts SET response_status = $2, response_body = $3, response_headers = $4
		WHERE id = $1`, id, response.Status, response.Body, string(headers)); err != nil {
		return Response{}, false, fmt.Errorf("save response: %w", err)
	}

	if err := tx.Commit(); err != nil {
		return Response{}, false, fmt.Errorf("commit write: %w", err)
	}

	return response, false, nil
}

// replay reauthorizes the caller, then returns the response an earlier request saved.
func replay(
	ctx context.Context,
	tx *sql.Tx,
	receipt Receipt,
	subject sql.NullString,
	authorize func(context.Context) error,
) (Response, bool, error) {
	var (
		hash, headers []byte
		response      Response
	)

	err := tx.QueryRowContext(ctx, `
		SELECT request_hash, response_status, response_body, response_headers FROM write_receipts
		WHERE env = $1 AND principal = $2 AND subject IS NOT DISTINCT FROM $3::text
			AND operation = $4 AND target = $5 AND key = $6::uuid`,
		receipt.Env, receipt.Principal, subject, receipt.Operation, receipt.Target, receipt.Key,
	).Scan(&hash, &response.Status, &response.Body, &headers)
	if err != nil {
		return Response{}, false, fmt.Errorf("read receipt: %w", err)
	}

	// Check the caller before the receipt reveals anything about the earlier request.
	if err := authorize(ctx); err != nil {
		return Response{}, false, err
	}

	if !bytes.Equal(hash, receipt.Hash[:]) {
		return Response{}, false, ErrKeyReused
	}

	if err := json.Unmarshal(headers, &response.Header); err != nil {
		return Response{}, false, fmt.Errorf("decode response headers: %w", err)
	}

	return response, true, nil
}
