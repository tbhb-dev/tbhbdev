package d

import "fixture/c"

func H() {
	if a, b := 1, 2; a > 0 && a < b {
		c.F()
	}
}
