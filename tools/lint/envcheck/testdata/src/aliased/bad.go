package aliased

import (
	myos "os"
)

var escaped = myos.Getenv // want "function-value escape of os.Getenv is forbidden"

func bad(accept func(string) string) {
	_ = myos.Getenv("UNREGISTERED") // want "unregistered environment variable \"UNREGISTERED\""
	fn := myos.LookupEnv            // want "function-value escape of os.LookupEnv is forbidden"
	_, _ = fn("HOME")
	_ = accept(myos.Getenv("HOME"))
	_ = accept(escaped("HOME"))
	passFn(myos.Getenv) // want "function-value escape of os.Getenv is forbidden"
}

func passFn(_ func(string) string) {}
