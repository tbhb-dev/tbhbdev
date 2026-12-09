// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package doc

import (
	"regexp"
	"strings"
)

// markerLine matches a whole line "<!-- tbhbdev-<kind>:<id> -->".
var markerLine = regexp.MustCompile(`^<!-- tbhbdev-([a-z]+(?:-[a-z]+)*):([0-9A-Za-z_-]+) -->$`)

// Marker is a hidden HTML comment line that tags a body with an id.
type Marker struct {
	Kind string
	ID   string
}

// Markers returns the markers in text in order. A marker owns its line: text
// before or after it on the line, or a different shape, does not count.
func Markers(text string) []Marker {
	var found []Marker

	for line := range strings.SplitSeq(text, "\n") {
		if m := markerLine.FindStringSubmatch(strings.TrimSuffix(line, "\r")); m != nil {
			found = append(found, Marker{Kind: m[1], ID: m[2]})
		}
	}

	return found
}
