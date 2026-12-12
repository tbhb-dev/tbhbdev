// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package digest computes SHA-256 checksums.
//
// # Production callers
//
// factory/cli/cmd/releaseverify, factory/cli/internal/cli,
// factory/support/files.
//
// # Test callers
//
// factory/support/files/digest.
//
// # Planned consumers
//
// The Go run-record and installer ports that need content checksums.
package digest

import (
	"crypto/sha256"
	"encoding/hex"
)

// SHA256 returns the lowercase hex SHA-256 of data.
func SHA256(data []byte) string {
	sum := sha256.Sum256(data)

	return hex.EncodeToString(sum[:])
}
