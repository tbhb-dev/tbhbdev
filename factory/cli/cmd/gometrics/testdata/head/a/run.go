package a

import (
	"fixture/b"
	"fixture/c"
)

// Run calls both dependencies.
func Run() {
	b.G()

	// This comment moves with the code.
	c.F()
}
