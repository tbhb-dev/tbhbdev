// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package artifacts

import "regexp"

// private matches what a fixture made from a real file must not keep: a host
// name, a token, or an internal path.
var private = map[string]*regexp.Regexp{
	"host name":     regexp.MustCompile(`(?i)\b[a-z0-9-]+(\.[a-z0-9-]+)*\.(internal|local|lan|corp|home)\b`),
	"token":         regexp.MustCompile(`\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|sk-[A-Za-z0-9]{20,}|xox[bp]-[\w-]{10,})|(?i)\bbearer [a-z0-9._-]{10,}`),
	"internal path": regexp.MustCompile(`(/home/|/Users/|\b(Plans|Reports|Issues|Decisions)/)`),
}

// Scan returns one finding for each kind of private value found in data.
func Scan(data []byte) []string {
	var hits []string
	for kind, pattern := range private {
		if match := pattern.Find(data); match != nil {
			hits = append(hits, kind+": "+string(match))
		}
	}
	return hits
}
