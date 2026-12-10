// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package audit appends metadata about successful content writes.
package audit

import (
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"time"

	"go.tbhb.dev/tbhbdev/factory/content/ref"
)

// Sink appends to a JSON Lines audit log inside a caller-owned directory.
type Sink struct {
	Root *os.Root
	Name string
}

const logMode os.FileMode = 0o600

// Append writes a single entry in UTC.
func (s Sink) Append(target ref.Ref, verb, caller, scan string, digest [32]byte) error {
	file, err := s.Root.OpenFile(s.Name, os.O_CREATE|os.O_WRONLY|os.O_APPEND, logMode)
	if err != nil {
		return fmt.Errorf("open audit log: %w", err)
	}

	err = json.NewEncoder(file).Encode(struct {
		Time   time.Time    `json:"time"`
		Verb   string       `json:"verb"`
		Caller string       `json:"caller"`
		Repo   string       `json:"repo"`
		Scan   string       `json:"scan"`
		Kind   ref.KindName `json:"kind"`
		Digest string       `json:"digest"`
		Number int          `json:"number"`
	}{
		Time: time.Now().UTC(), Verb: verb, Caller: caller, Scan: scan,
		Repo: target.Repo.Owner + "/" + target.Repo.Name, Number: target.Number,
		Kind: target.Kind, Digest: hex.EncodeToString(digest[:]),
	})

	return errors.Join(err, file.Close())
}
