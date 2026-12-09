// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package files

import "os"

// WriteAtomicSteps is WriteAtomic with a hook that runs before each step.
func WriteAtomicSteps(path string, data []byte, perm os.FileMode, step func(name string) error) error {
	return writeAtomic(path, data, perm, step)
}
