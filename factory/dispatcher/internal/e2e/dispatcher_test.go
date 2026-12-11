// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package e2e_test

import (
	"context"
	"fmt"
	"net/http"
	"testing"
	"time"

	"github.com/rogpeppe/go-internal/testscript"
	"go.tbhb.dev/tbhbdev/factory/support/testkit"
)

func TestDispatcher(t *testing.T) {
	t.Parallel()

	var params testscript.Params

	params.Dir = "testdata"
	params.Setup = func(env *testscript.Env) error {
		err := testkit.Setup(env)
		if err != nil {
			return fmt.Errorf("set up dispatcher script: %w", err)
		}

		env.Setenv("BIN", testkit.LinkedBinary("DISPATCHER_BINARY"))
		env.Setenv("LISTEN", testkit.FreeAddress(t))

		return nil
	}
	params.Cmds = map[string]func(*testscript.TestScript, bool, []string){
		"healthy": func(script *testscript.TestScript, _ bool, args []string) {
			ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
			defer cancel()

			req, err := http.NewRequestWithContext(ctx, http.MethodGet, args[0], nil)
			script.Check(err)

			for ctx.Err() == nil {
				resp, probeErr := http.DefaultClient.Do(req)
				if probeErr == nil {
					script.Check(resp.Body.Close())

					if resp.StatusCode == http.StatusOK {
						return
					}
				}

				time.Sleep(20 * time.Millisecond)
			}

			script.Fatalf("%s did not answer with HTTP 200", args[0])
		},
	}

	testscript.Run(t, params)
}
