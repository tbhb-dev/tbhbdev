// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"fmt"
	"net"
	"net/http"
	"os"
	"strconv"
	"testing"
	"time"

	"github.com/rogpeppe/go-internal/testscript"
)

const getTimeout = 10 * time.Second

// TestMain runs the binary as a script command that reports its exit code on
// stderr, because a script can only tell success from failure.
func TestMain(m *testing.M) {
	os.Exit(testscript.RunMain(m, map[string]func() int{"host-health": func() int {
		code := run()

		_, _ = fmt.Fprintf(os.Stderr, "exit %d\n", code)

		return code
	}}))
}

func TestScripts(t *testing.T) {
	t.Parallel()

	var params testscript.Params

	params.Dir = "testdata"
	params.Cmds = map[string]func(*testscript.TestScript, bool, []string){"httpget": httpGet}
	params.Setup = func(env *testscript.Env) error {
		var listen net.ListenConfig

		listener, err := listen.Listen(context.Background(), "tcp", "127.0.0.1:0")
		if err != nil || listener == nil {
			return fmt.Errorf("pick a health address: %w", err)
		}

		defer listener.Close()

		env.Setenv("HEALTH", listener.Addr().String())

		return nil
	}

	testscript.Run(t, params)
}

// httpGet is `httpget ADDRESS/PATH STATUS`. It waits for the endpoint to come
// up, then checks the status of a GET.
func httpGet(script *testscript.TestScript, _ bool, args []string) {
	if len(args) != 2 {
		script.Fatalf("usage: httpget ADDRESS/PATH STATUS")
	}

	want, err := strconv.Atoi(args[1])
	script.Check(err)

	deadline := time.Now().Add(getTimeout)

	for {
		request, reqErr := http.NewRequestWithContext(context.Background(), http.MethodGet, "http://"+args[0], nil)
		script.Check(reqErr)

		response, getErr := http.DefaultClient.Do(request)
		if getErr == nil {
			_ = response.Body.Close()

			if response.StatusCode != want {
				script.Fatalf("GET %s = %d, want %d", args[0], response.StatusCode, want)
			}

			return
		}

		if time.Now().After(deadline) {
			script.Fatalf("GET %s: %v", args[0], getErr)
		}

		time.Sleep(50 * time.Millisecond)
	}
}
