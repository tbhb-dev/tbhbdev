// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package write

import (
	"context"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"time"
)

// ScanClean is the audit line's scan field for a payload: it reached the
// transport only because the scan stage found nothing.
const ScanClean = "clean"

// Entry is what the audit line records about one send.
type Entry struct {
	Verb   string
	Kind   string
	Repo   string
	Digest string
	Number int
}

// Audit appends one line for each send.
type Audit interface {
	Append(ctx context.Context, e Entry) error
}

func entryOf(s Sealed) Entry {
	r := s.Ref()

	return Entry{
		Verb: s.Op().String(), Kind: string(r.Kind), Repo: r.Repo.Owner + "/" + r.Repo.Name,
		Digest: hex.EncodeToString(s.digest[:]), Number: r.Number,
	}
}

// JSONLines appends each entry to Out as one JSON line with the fields
// issue_client.audit writes today, plus kind and digest.
type JSONLines struct {
	Out    io.Writer
	Now    func() time.Time
	Caller string
}

type line struct {
	Time   string `json:"time"`
	Verb   string `json:"verb"`
	Caller string `json:"caller"`
	Repo   string `json:"repo"`
	Scan   string `json:"scan"`
	Kind   string `json:"kind"`
	Digest string `json:"digest"`
	Number int    `json:"number"`
}

// Append writes the entry as one line.
func (j JSONLines) Append(_ context.Context, e Entry) error {
	raw, err := json.Marshal(line{
		Time: j.Now().UTC().Format(time.RFC3339Nano), Verb: e.Verb, Caller: j.Caller, Repo: e.Repo,
		Scan: ScanClean, Kind: e.Kind, Digest: e.Digest, Number: e.Number,
	})
	if err != nil {
		return fmt.Errorf("write: encode the audit line: %w", err)
	}

	_, err = j.Out.Write(append(raw, '\n'))
	if err != nil {
		return fmt.Errorf("write: append the audit line: %w", err)
	}

	return nil
}
