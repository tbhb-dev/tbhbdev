// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"reflect"
	"testing"
)

// The fixture module holds one interface that passes with a hand fake and one
// fixture for each violation.
func TestInterfaceViolations(t *testing.T) {
	t.Parallel()

	got, err := interfaceViolations("testdata/ifaces")
	if err != nil {
		t.Fatal(err)
	}

	want := []string{
		"big.Wide has 6 methods, at most 5",
		"generated.Sender has a generated fake: generated fakes cover only third-party interfaces",
		"nofake.Reader has one implementation and no hand-written fake",
	}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("violations = %q, want %q", got, want)
	}
}
