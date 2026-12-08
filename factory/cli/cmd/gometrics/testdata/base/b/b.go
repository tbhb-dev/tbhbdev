package b

import "fixture/c"

func G() { c.F() }

type contract interface{ run() }

type implementation struct{}

type alias = implementation
