// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package siblingpin_test

import (
	"flag"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/siblingpin"
)

var (
	manifestFlag = flag.String("manifest", "", "path to sibling tag manifest")
	goModFlag    = flag.String("gomod", "", "path to go.mod")
	goSumFlag    = flag.String("gosum", "", "path to go.sum")
	releaseFlag  = flag.Bool("release", false, "require clean release sources")
)

func TestSiblingPins(t *testing.T) {
	t.Parallel()
	if *manifestFlag == "" || *goModFlag == "" || *goSumFlag == "" {
		t.Fatal("-manifest, -gomod, and -gosum are required")
	}
	if err := siblingpin.Check(*manifestFlag, *goModFlag, *goSumFlag, *releaseFlag); err != nil {
		t.Fatal(err)
	}
}
