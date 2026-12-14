// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package ownership assigns pull requests to a stable rollout bucket.
package ownership

import (
	"crypto/sha256"
	"encoding/binary"
	"strconv"
)

const bucketCount = 100

// Bucket hashes repo#number with SHA-256 to a rollout bucket from 0 through 99.
func Bucket(repo string, number int) int {
	hash := sha256.Sum256([]byte(repo + "#" + strconv.Itoa(number)))

	return int(binary.BigEndian.Uint64(hash[:]) % bucketCount)
}
