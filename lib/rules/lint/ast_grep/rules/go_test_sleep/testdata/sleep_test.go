// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package fixture

import (
	"testing"
	"testing/synctest"
	"time"
)

func TestSleep(t *testing.T) {
	time.Sleep(time.Second)
	synctest.Test(t, func(t *testing.T) {
		go func() {
			time.Sleep(time.Second)
		}()
	})
	time.Sleep(time.Second) // ast-grep-ignore: go-testing-024 -- A child process uses the wall clock.
	time.Sleep(time.Second) // ast-grep-ignore: go-testing-024
}

func TestSleepBeforeBubble(t *testing.T) {
	synctest.Test(func() *testing.T {
		time.Sleep(time.Second)
		return t
	}(), func(t *testing.T) {})
}

func TestBlanketIgnore(t *testing.T) {
	time.Sleep(time.Second) // ast-grep-ignore
}
