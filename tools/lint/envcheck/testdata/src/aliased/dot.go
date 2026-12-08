package aliased

import . "os"

func dotBad() {
	_ = Getenv("NOT_IN_REGISTRY") // want "unregistered environment variable \"NOT_IN_REGISTRY\""
}
