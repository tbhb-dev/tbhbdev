// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package planted

import (
	"os/exec"
	"time"
)

func advance(items []string) {
	for _, item := range items {
		_ = exec.Command("gh", "pr", "view", item).Run()
		time.Sleep(time.Second)
	}
}
