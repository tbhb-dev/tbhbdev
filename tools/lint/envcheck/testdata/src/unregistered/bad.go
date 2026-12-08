package unregistered

import "os"

const unknownKey = "TBHBDEV_UNKNOWN"

func bad(dynamic string) {
	_ = os.Getenv("HOMEE")       // want "unregistered environment variable \"HOMEE\""
	_, _ = os.LookupEnv(unknownKey) // want "unregistered environment variable \"TBHBDEV_UNKNOWN\""
	_ = os.Getenv(dynamic)       // want "environment read requires a registered constant key"
	_ = os.Getenv("TBHB_RUN_ID") // want "unregistered environment variable \"TBHB_RUN_ID\""
	_ = os.Environ()             // want "bulk environment read os.Environ is forbidden"
	_ = os.ExpandEnv("$HOME")    // want "bulk environment read os.ExpandEnv is forbidden"
}
