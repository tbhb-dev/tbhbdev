// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command fixture imports a module version its author retracted.
package main

import (
	"fmt"

	"github.com/fsnotify/fsnotify"
)

func main() {
	fmt.Println(fsnotify.Create)
}
