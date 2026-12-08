package bad

import "os"

func readInDomain() string {
	return os.Getenv("HOME") // want "environment read in domain package is forbidden"
}
