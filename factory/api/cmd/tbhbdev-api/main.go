// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-api serves the factory API.
package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"time"

	"go.tbhb.dev/tbhbdev/factory/api/internal/gen"
)

var (
	version  = "dev"
	errUsage = errors.New("usage: tbhbdev-api serve|version")
)

func main() {
	if err := run(os.Args[1:], os.Stdout); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func run(args []string, stdout io.Writer) error {
	if len(args) != 1 {
		return errUsage
	}

	switch args[0] {
	case "serve":
		return fmt.Errorf("serve API: %w", newServer().ListenAndServe())
	case "version":
		if _, err := fmt.Fprintln(stdout, version); err != nil {
			return fmt.Errorf("print version: %w", err)
		}

		return nil
	default:
		return errUsage
	}
}

func newServer() *http.Server {
	return &http.Server{
		Addr:              ":8080",
		Handler:           gen.Handler(gen.NewStrictHandler(api{}, nil)),
		ReadHeaderTimeout: 5 * time.Second,
	}
}

type api struct{}

func (api) GetVersion(context.Context, gen.GetVersionRequestObject) (gen.GetVersionResponseObject, error) {
	return gen.GetVersion200JSONResponse{Version: version}, nil
}

func (api) GetHealth(context.Context, gen.GetHealthRequestObject) (gen.GetHealthResponseObject, error) {
	return gen.GetHealth200Response{}, nil
}

func (api) GetReadiness(context.Context, gen.GetReadinessRequestObject) (gen.GetReadinessResponseObject, error) {
	return gen.GetReadiness200Response{}, nil
}
