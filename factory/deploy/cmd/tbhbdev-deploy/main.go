// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-deploy reconciles a signed environment lock with Docker Compose, promotes releases into signed locks and signs break-glass locks.
package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"syscall"
	"time"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/support/command"
	"go.tbhb.dev/tbhbdev/factory/support/errs"
	"go.tbhb.dev/tbhbdev/factory/support/output"
	"go.tbhb.dev/tbhbdev/factory/support/process"
	"go.tbhb.dev/tbhbdev/factory/support/telemetry"
)

var version = "dev"

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	code := telemetry.NewExporter("tbhbdev-deploy").Observe(telemetry.ParentFromEnv(ctx), "tbhbdev-deploy", func(ctx context.Context) int {
		return run(ctx, os.Args[1:], os.Stdout, os.Stderr, os.Getenv)
	})
	stop()
	os.Exit(code)
}

func run(ctx context.Context, args []string, stdout, stderr io.Writer, getenv func(string) string) int {
	streams := output.Streams{Stdout: stdout, Stderr: stderr}
	writer, err := output.Resolve(nil, output.Plain, nil, streams)
	if err != nil {
		return report(writer, err, errs.ExitFailure.Int())
	}

	root := command.NewRoot(command.Options{
		Load: func(_ *cobra.Command, explicit []output.Mode) error {
			resolved, resolveErr := output.Resolve(explicit, output.Plain, nil, streams)
			if resolveErr != nil {
				return fmt.Errorf("select output: %w", resolveErr)
			}
			writer = resolved
			return nil
		},
		Name:    "tbhbdev-deploy",
		Short:   "Reconcile signed environment locks, promote releases and sign break-glass locks",
		Version: version,
	})
	root.SetFlagErrorFunc(func(_ *cobra.Command, err error) error { return &errs.FlagError{Err: err} })
	root.SetArgs(args)
	root.SetOut(stdout)
	root.SetErr(stderr)

	root.AddCommand(
		&cobra.Command{
			Use:   "agent CONFIG.json",
			Short: "Run the deploy agent",
			Args:  cobra.ExactArgs(1),
			RunE:  func(cmd *cobra.Command, args []string) error { return runAgent(cmd.Context(), args[0]) },
		},
		&cobra.Command{
			Use:   "promote CONFIG.json",
			Short: "Promote verified releases into signed locks",
			Args:  cobra.ExactArgs(1),
			RunE:  func(cmd *cobra.Command, args []string) error { return runPromote(cmd.Context(), args[0]) },
		},
		&cobra.Command{
			Use:   "break-glass CONFIG.json ENVIRONMENT COMPONENT IMAGE REASON",
			Short: "Sign a break-glass lock for one component",
			Args:  cobra.ExactArgs(5),
			RunE:  func(_ *cobra.Command, args []string) error { return runBreakGlass(args, getenv) },
		},
	)

	if err := root.ExecuteContext(ctx); err != nil {
		return report(writer, err, errs.ExitCode(err).Int())
	}
	return errs.ExitOK.Int()
}

func report(writer output.Writer, err error, code int) int {
	if writer.Diagnostic(fmt.Errorf("tbhbdev-deploy: %w", err)) != nil {
		return errs.ExitFailure.Int()
	}
	return code
}

func runAgent(ctx context.Context, configPath string) error {
	data, err := os.ReadFile(configPath)
	if err != nil {
		return err
	}
	a := agent{docker: docker}
	if err := json.Unmarshal(data, &a.config); err != nil {
		return err
	}
	if len(a.Key) != ed25519.PublicKeySize || a.Environment == "" || a.Listen == "" || a.LockURL == "" {
		return errors.New("configure a public key, environment, listen address and lock URL")
	}
	a.rejectedDir = configPath + ".rejected"
	if err := os.MkdirAll(a.rejectedDir, 0700); err != nil {
		return err
	}
	server := http.Server{Addr: a.Listen, Handler: a.handler(), ReadHeaderTimeout: 5 * time.Second, WriteTimeout: 5 * time.Second}
	go func() {
		<-ctx.Done()
		_ = server.Close()
	}()
	go func() {
		for {
			if err := a.reconcile(); err != nil {
				log.Print(err)
			}
			select {
			case <-ctx.Done():
				return
			case <-time.After(30 * time.Second):
			}
		}
	}()
	if err := server.ListenAndServe(); !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	return nil
}

// runPromote serves the signed locks in the configured directory, checks them every 30 seconds and requests the releases list every two minutes.
func runPromote(ctx context.Context, configPath string) error {
	data, err := os.ReadFile(configPath)
	if err != nil {
		return err
	}
	var c promoteConfig
	if err := json.Unmarshal(data, &c); err != nil {
		return err
	}
	if c.Dir == "" || c.Listen == "" || c.ReleasesURL == "" || c.AppliedURL == "" || len(c.Components) == 0 {
		return errors.New("configure a key file, directory, listen address, releases URL, applied URL and components")
	}
	p, err := newPromoter(c)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(c.Dir, 0700); err != nil {
		return err
	}
	server := http.Server{Addr: c.Listen, Handler: http.FileServer(http.Dir(c.Dir)), ReadHeaderTimeout: 5 * time.Second, WriteTimeout: 5 * time.Second}
	go func() {
		<-ctx.Done()
		_ = server.Close()
	}()
	go func() {
		for {
			if err := p.promote(ctx); err != nil {
				log.Print(err)
			}
			select {
			case <-ctx.Done():
				return
			case <-time.After(30 * time.Second):
			}
		}
	}()
	if err := server.ListenAndServe(); !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	return nil
}

// runBreakGlass deploys one image by hand: args are the promote configuration, environment, component, image and reason.
func runBreakGlass(args []string, getenv func(string) string) error {
	data, err := os.ReadFile(args[0])
	if err != nil {
		return err
	}
	var c promoteConfig
	if err := json.Unmarshal(data, &c); err != nil {
		return err
	}
	p, err := newPromoter(c)
	if err != nil {
		return err
	}
	operator := getenv("SUDO_USER")
	if operator == "" {
		operator = getenv("USER")
	}
	if err := p.breakGlass(args[1], args[2], args[3], args[4], operator); err != nil {
		return err
	}
	log.Printf("signed %s lock for %s; delete %s to resume promotion", args[1], args[2], filepath.Join(c.Dir, "hold-"+args[1]))
	return nil
}

func docker(image string, args ...string) ([]byte, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()
	var stdout bytes.Buffer
	err := (process.Runner{}).Run(ctx, process.Command{
		Path:   "docker",
		Args:   args,
		Env:    append(os.Environ(), "IMAGE="+image),
		Stdout: &stdout,
	})
	return stdout.Bytes(), err
}
