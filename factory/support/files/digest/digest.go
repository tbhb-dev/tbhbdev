// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package digest computes SHA-256 checksums.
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
