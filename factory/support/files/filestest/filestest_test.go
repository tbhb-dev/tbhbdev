// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package filestest_test

import (
	"errors"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/support/files/filestest"
)

var errBoom = errors.New("boom")

func TestFakeKeepsOldContentOnFailure(t *testing.T) {
	t.Parallel()

	var fake filestest.Fake

	err := fake.WriteAtomic("a", []byte("old"), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	fake.FailNext(errBoom)

	err = fake.WriteAtomic("a", []byte("new"), 0o600)
	if !errors.Is(err, errBoom) {
		t.Fatalf("err = %v, want boom", err)
	}

	got, _ := fake.Read("a")
	if string(got) != "old" {
		t.Fatalf("content = %q, want old", got)
	}

	err = fake.WriteAtomic("a", []byte("new"), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	got, found := fake.Read("a")
	if !found || string(got) != "new" {
		t.Fatalf("content = %q, %v, want new", got, found)
	}

	_, found = fake.Read("missing")
	if found {
		t.Fatal("missing file reported present")
	}
}
