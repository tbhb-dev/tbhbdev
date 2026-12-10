// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package budget_test

import (
	"bytes"
	"context"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/budget"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
)

const (
	initMargin  = 10
	allocSlack  = 2
	rootAllocs  = 141
	hookAllocs  = 0
	initBytes   = 59120
	initAllocs  = 289
	nativeOS    = "linux"
	nativeArch  = "amd64"
	cueFragment = "org_cuelang_go"
)

// A label that holds one of these fragments is a heavy dependency in the startup path.
var heavyImports = []string{
	cueFragment, "go_git_go_git", "google_go_github", "otel_exporters", "charmbracelet", "lipgloss", "termenv",
}

// The packages the linked root binary initializes. A new one needs a reviewed change.
// The Cobra root added log, log/slog, net, net/netip, pflag, text/template and Cobra itself.
var initAllowlist = []string{
	"internal/bytealg", "internal/runtime/gc/scan", "runtime", "crypto/internal/fips140deps/cpu", "math", "errors",
	"iter", "sync", "internal/godebug", "encoding/base32", "encoding/base64", "crypto", "syscall", "time", "context",
	"internal/poll", "io/fs", "os", "os/signal", "unicode", "reflect", "crypto/internal/fips140",
	"crypto/internal/fips140/sha3", "crypto/internal/fips140/sha256", "crypto/internal/fips140/sha512",
	"crypto/internal/fips140/hmac", "crypto/internal/fips140/check", "crypto/fips140", "crypto/internal/fips140/aes",
	"crypto/internal/fips140/drbg", "crypto/internal/fips140/aes/gcm", "crypto/sha256", "encoding/json/jsontext",
	"encoding/json/v2", "encoding/json", "flag", "path/filepath", "regexp/syntax", "regexp",
	"log", "log/slog", "text/template/parse", "vendor/golang.org/x/net/dns/dnsmessage", "net/netip", "net",
	"github.com/spf13/pflag", "text/template", "github.com/spf13/cobra",
	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/worktree", "go.tbhb.dev/tbhbdev/factory/cli/internal/cli",
}

func runfile(t *testing.T, env string) string {
	t.Helper()

	return filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv(env))
}

func TestStartupImports(t *testing.T) {
	t.Parallel()

	data, err := os.ReadFile(runfile(t, "STARTUP_DEPS"))
	if err != nil {
		t.Fatal(err)
	}

	labels := strings.Fields(string(data))
	if len(labels) == 0 {
		t.Fatal("the startup dependency query is empty")
	}

	if found := budget.Forbidden(labels, heavyImports); len(found) > 0 {
		t.Errorf("heavy imports in the startup path: %v", found)
	}

	planted := append([]string{"@@gazelle++go_deps+org_cuelang_go//cue:cue"}, labels...)
	if len(budget.Forbidden(planted, heavyImports)) != 1 {
		t.Error("a planted CUE import did not fail the gate")
	}
}

func TestLinkedInit(t *testing.T) {
	t.Parallel()

	if runtime.GOOS != nativeOS || runtime.GOARCH != nativeArch {
		t.Skipf("no native baseline for %s/%s", runtime.GOOS, runtime.GOARCH)
	}

	cmd := exec.CommandContext(t.Context(), runfile(t, "TBHBDEV_NEXT_BINARY"), "--version")
	cmd.Env = []string{"GODEBUG=inittrace=1", "GOMAXPROCS=1"}

	var stderr bytes.Buffer

	cmd.Stderr = &stderr

	err := cmd.Run()
	if err != nil {
		t.Fatal(err)
	}

	trace := budget.ParseTrace(stderr.String())
	if extra := budget.Unlisted(trace.Packages, initAllowlist); len(extra) > 0 {
		t.Errorf("packages outside the init allowlist: %v", extra)
	}

	if limit := budget.Ceiling(initBytes, initMargin); trace.Bytes > limit {
		t.Errorf("init bytes %d exceed %d", trace.Bytes, limit)
	}

	if limit := budget.Ceiling(initAllocs, initMargin); trace.Allocs > limit {
		t.Errorf("init allocations %d exceed %d", trace.Allocs, limit)
	}
}

func TestPlantedInitRegression(t *testing.T) {
	t.Parallel()

	text := "init cuelang.org/go/cue @1 ms, 2 ms clock, 70000 bytes, 400 allocs\nnoise\n"
	trace := budget.ParseTrace(text)

	if len(budget.Unlisted(trace.Packages, initAllowlist)) != 1 {
		t.Error("a planted CUE init did not fail the allowlist")
	}

	if trace.Bytes <= budget.Ceiling(initBytes, initMargin) || trace.Allocs <= budget.Ceiling(initAllocs, initMargin) {
		t.Error("a planted init cost did not exceed the ceiling")
	}
}

var sink []byte

func okHook(context.Context, cli.CommandInvocation) int { return 0 }

func TestHotAllocations(t *testing.T) {
	// AllocsPerRun panics in a parallel test. Setenv pins the run log off and keeps the test serial.
	t.Setenv("TBHBDEV_RUN_LOG", "")

	ctx := context.Background()
	version := cli.Invocation{Args: []string{"--version"}, Stdout: io.Discard, Stderr: io.Discard}
	hook := cli.Invocation{Args: []string{"hook"}, Stdout: io.Discard, Stderr: io.Discard}
	commands := map[string]cli.Command{"hook": okHook}

	root := testing.AllocsPerRun(100, func() { cli.Run(ctx, version, nil) })
	dispatch := testing.AllocsPerRun(100, func() { cli.Run(ctx, hook, commands) })

	if root > rootAllocs+allocSlack {
		t.Errorf("root construction allocates %v, budget %d", root, rootAllocs+allocSlack)
	}

	if dispatch > hookAllocs+allocSlack {
		t.Errorf("hook dispatch allocates %v, budget %d", dispatch, hookAllocs+allocSlack)
	}

	planted := testing.AllocsPerRun(100, func() {
		for range 2 * allocSlack {
			sink = make([]byte, 1<<10)
		}
	})
	if planted <= allocSlack {
		t.Error("a planted allocation did not exceed the slack")
	}
}
