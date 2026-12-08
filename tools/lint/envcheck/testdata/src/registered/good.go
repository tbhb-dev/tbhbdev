package registered

import "os"

const configKey = "TBHBDEV_CONFIG"

type localEnv struct{}

func (localEnv) Getenv(key string) string {
	return key
}

func Getenv(key string) string {
	return key
}

func ok() (string, string, bool, string, string) {
	a := os.Getenv("HOME")
	b, ok := os.LookupEnv(configKey)
	c := localEnv{}.Getenv("UNREGISTERED_LOCAL")
	d := Getenv("UNREGISTERED_FUNC")
	return a, b, ok, c, d
}
