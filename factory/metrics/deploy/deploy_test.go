// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package deploy_test

import (
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

const (
	digest = "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	image  = "registry.example/github-metrics@" + digest
	helper = "registry.example/helper@" + digest
	resolv = "resolv.conf"
)

var _ error = (*exec.ExitError)(nil)

func must(t *testing.T, err error) {
	t.Helper()

	if err != nil {
		t.Fatal(err)
	}
}

// fixture copies up.sh beside valid secrets and a resolver file. PATH lists
// only stubs and links to host tools. The docker stub records each call's
// arguments, and for compose also the env file. The find stub drops the owner
// test, which a test account can't satisfy.
func fixture(t *testing.T) string {
	t.Helper()

	dir := t.TempDir()
	root, err := os.OpenRoot(dir)
	must(t, err)

	defer func() { must(t, root.Close()) }()

	write := func(name, content string, mode os.FileMode) {
		must(t, os.MkdirAll(filepath.Dir(filepath.Join(dir, name)), 0o700))
		must(t, root.WriteFile(name, []byte(content), mode))
	}

	script, err := os.ReadFile("up.sh")
	must(t, err)

	realFind, err := exec.LookPath("find")
	must(t, err)

	write("up.sh", string(script), 0o600)
	write("secrets/webhook_secret", "", 0o400)
	write("secrets/tunnel_token", "", 0o400)
	write("secrets/github_app_key", "", 0o600)
	write(resolv, "nameserver 192.0.2.1\n", 0o600)
	write("docker", "#!/bin/sh\ncd \"${0%/*}\" || exit 1\n"+
		"printf '%s\\0' \"$@\" >> record\nprintf '\\001' >> record\n"+
		"while [ $# -gt 0 ]; do\n[ \"$1\" = --env-file ] && cat \"$2\" > envfile; shift; done\n", 0o700)
	write("find", "#!/bin/sh\nexec "+realFind+" \"$1\" -type f \\( -perm 0400 -o -perm 0600 \\)\n", 0o700)

	for _, tool := range []string{"grep", "dirname", "sed", "tail", "mktemp", "rm", "cat"} {
		path, lookErr := exec.LookPath(tool)
		must(t, lookErr)

		must(t, os.Symlink(path, filepath.Join(dir, tool)))
	}

	return dir
}

// runUp runs up.sh in a fixture that mutate may change first. It returns the
// exit code, the output, and what the docker stub recorded.
func runUp(t *testing.T, mutate func(dir string), env []string, args ...string) (int, string, string, string) {
	t.Helper()

	dir := fixture(t)
	if mutate != nil {
		mutate(dir)
	}

	// The arguments go through the environment so the command line stays constant.
	cmd := exec.CommandContext(t.Context(), "/bin/sh", "-c", `exec /bin/sh up.sh $UP_ARGS`)
	cmd.Dir = dir
	cmd.Env = append([]string{
		"PATH=" + dir, "HELPER_IMAGE=" + helper, "TMPDIR=" + dir, "UP_ARGS=" + strings.Join(args, " "),
	}, env...)

	out, err := cmd.CombinedOutput()

	code := 0
	if exitErr, ok := errors.AsType[*exec.ExitError](err); ok {
		code = exitErr.ExitCode()
	}

	root, err := os.OpenRoot(dir)
	must(t, err)

	defer func() { must(t, root.Close()) }()

	// The record is absent when up.sh never reached docker.
	record, err := root.ReadFile("record")
	if !errors.Is(err, os.ErrNotExist) {
		must(t, err)
	}

	return code, string(out), string(record), dir
}

func TestUpStartsCompose(t *testing.T) {
	t.Parallel()

	code, out, record, dir := runUp(t, nil, []string{"RECEIVER_RESOLV_CONF=" + resolv}, image, "--pull", "never")

	calls := strings.Split(strings.TrimSuffix(record, "\x01"), "\x01")
	if code != 0 || len(calls) != 2 {
		t.Fatalf("exit %d, docker calls %q: %s", code, calls, out)
	}

	run := calls[0]
	if !strings.HasPrefix(run, "run\x00--rm\x00--network\x00none\x00") || !strings.Contains(run, helper) {
		t.Errorf("helper call = %q, want a networkless run of %s", run, helper)
	}

	if want := "compose\x00-f\x00" + dir + "/compose.yaml\x00--env-file\x00"; !strings.HasPrefix(calls[1], want) ||
		!strings.HasSuffix(calls[1], "\x00up\x00-d\x00--force-recreate\x00--pull\x00never\x00") {
		t.Errorf("compose call = %q", calls[1])
	}

	root, err := os.OpenRoot(dir)
	must(t, err)

	defer func() { must(t, root.Close()) }()

	envFile, err := root.ReadFile("envfile")
	must(t, err)

	want := "GITHUB_METRICS_IMAGE=" + image + "\nRECEIVER_RESOLV_CONF=" + dir + "/" + resolv + "\n"
	if string(envFile) != want {
		t.Errorf("env file = %q, want %q", envFile, want)
	}
}

func TestUpRefuses(t *testing.T) {
	t.Parallel()

	const (
		key    = "secrets/github_app_key"
		secret = "secrets/tunnel_token"
	)

	resolvEnv := []string{"RECEIVER_RESOLV_CONF=" + resolv}

	for name, refusal := range map[string]struct {
		file string
		want string
		args []string
		env  []string
		mode os.FileMode
	}{
		"tag":         {"", "must be <name>@sha256", []string{"registry.example/x:latest"}, resolvEnv, 0},
		"other args":  {"", "only argument allowed", []string{image, "--pull", "always"}, resolvEnv, 0},
		"bad helper":  {"", "HELPER_IMAGE", []string{image}, append([]string{"HELPER_IMAGE=tag"}, resolvEnv...), 0},
		"no resolver": {"", "RECEIVER_RESOLV_CONF is required", []string{image}, nil, 0},
		"empty file":  {resolv, "non-empty regular file", []string{image}, resolvEnv, 0},
		"key mode":    {key, "mode 400 or 600", []string{image}, resolvEnv, 0o640},
		"secret mode": {secret, "tunnel_token must be", []string{image}, resolvEnv, 0o640},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			mutate := func(dir string) {
				switch {
				case refusal.mode != 0:
					must(t, os.Chmod(filepath.Join(dir, refusal.file), refusal.mode))
				case refusal.file != "":
					must(t, os.WriteFile(filepath.Join(dir, refusal.file), nil, 0o600))
				}
			}

			code, out, record, _ := runUp(t, mutate, refusal.env, refusal.args...)
			if code != 2 || record != "" || !strings.Contains(out, refusal.want) {
				t.Errorf("exit %d, docker saw %q, want exit 2, no run, %q: %s", code, record, refusal.want, out)
			}
		})
	}
}

func TestUpRefusesKeyThatIsMissingOrALink(t *testing.T) {
	t.Parallel()

	key := "secrets/github_app_key"
	replace := map[string]func(dir string){
		"missing": func(dir string) { must(t, os.Remove(filepath.Join(dir, key))) },
		"symlink": func(dir string) {
			must(t, os.Remove(filepath.Join(dir, key)))
			must(t, os.Symlink(filepath.Join(dir, resolv), filepath.Join(dir, key)))
		},
	}

	for name, mutate := range replace {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			code, out, record, _ := runUp(t, mutate, []string{"RECEIVER_RESOLV_CONF=" + resolv}, image)
			if code != 2 || record != "" || !strings.Contains(out, "github_app_key must be") {
				t.Errorf("exit %d, docker saw %q, want exit 2 and no run: %s", code, record, out)
			}
		})
	}
}

func TestComposeMountsKeyOnlyInReceiver(t *testing.T) {
	t.Parallel()

	raw, err := os.ReadFile("compose.yaml")
	must(t, err)

	text := string(raw)

	receiver, tunnel, ok := strings.Cut(text, "\n  tunnel:\n")

	tunnel, _, _ = strings.Cut(tunnel, "\nsecrets:\n")

	if !ok || strings.Contains(tunnel, "github_app_key") {
		t.Errorf("only the receiver may mount github_app_key")
	}

	for _, want := range []string{
		"GITHUB_APP_KEY_FILE: /run/secrets/github_app_key",
		"file: ./secrets/runtime/github_app_key",
		"/etc/resolv.conf:ro",
	} {
		if !strings.Contains(text, want) {
			t.Errorf("compose.yaml lacks %q", want)
		}
	}

	if !strings.Contains(receiver, "- github_app_key") {
		t.Errorf("the receiver does not mount github_app_key")
	}
}

func TestComposeProbesThePathThePreviousImageShips(t *testing.T) {
	t.Parallel()

	raw, err := os.ReadFile("compose.yaml")
	must(t, err)

	want := `test: ["CMD", "/github-metrics", "-healthcheck"]`
	if !strings.Contains(string(raw), want) {
		t.Errorf("compose.yaml lacks %q, so a rollback leaves the receiver unhealthy", want)
	}
}

func TestComposePassesTelemetrySettings(t *testing.T) {
	t.Parallel()

	raw, err := os.ReadFile("compose.yaml")
	must(t, err)

	receiver, _, _ := strings.Cut(string(raw), "\n  tunnel:\n")

	for _, name := range []string{
		"OTEL_EXPORTER_OTLP_ENDPOINT",
		"OTEL_SDK_DISABLED",
		"TBHB_TELEMETRY_ALLOW_HOSTS",
	} {
		want := name + ": ${" + name + ":-}"
		if !strings.Contains(receiver, want) {
			t.Errorf("compose.yaml receiver lacks %q", want)
		}
	}
}
