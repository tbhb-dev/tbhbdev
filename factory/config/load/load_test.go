// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package load_test

import (
	"bytes"
	"encoding/json"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/config"
	"go.tbhb.dev/tbhbdev/factory/config/load"
)

const (
	timeoutKey    = "cli.github_timeout"
	xdgDirsEnv    = "XDG_CONFIG_DIRS"
	xdgHomeEnv    = "XDG_CONFIG_HOME"
	configFileEnv = "TBHBDEV_CONFIG"
)

type layerEntry struct {
	Key    string `json:"key"`
	Value  any    `json:"value"`
	Layer  string `json:"layer"`
	Source string `json:"source"`
}

type layerScenario struct {
	Name    string       `json:"name"`
	Entries []layerEntry `json:"entries"`
}

type errorScenario struct {
	Name  string `json:"name"`
	Error string `json:"error"`
}

func writeFile(tb testing.TB, path, content string) {
	tb.Helper()

	err := os.MkdirAll(filepath.Dir(path), 0o750)
	if err != nil {
		tb.Fatalf("mkdir %s: %v", filepath.Dir(path), err)
	}

	err = os.WriteFile(path, []byte(content), 0o600)
	if err != nil {
		tb.Fatalf("write %s: %v", path, err)
	}
}

func normalize(text string, repls [][2]string) string {
	for _, pair := range repls {
		text = strings.ReplaceAll(text, pair[0], pair[1])
	}

	return filepath.ToSlash(text)
}

func snapshotEntries(cfg config.Config, keys []string, repls [][2]string) []layerEntry {
	out := make([]layerEntry, 0, len(keys))

	for _, key := range keys {
		val, ok := cfg.Get(key)
		if !ok {
			continue
		}

		out = append(out, layerEntry{
			Key:    key,
			Value:  val.Display(),
			Layer:  val.Origin.Layer.String(),
			Source: normalize(val.Origin.Source, repls),
		})
	}

	return out
}

func checkGolden[T any](tb testing.TB, path string, got T) {
	tb.Helper()

	var buf bytes.Buffer

	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	enc.SetIndent("", "  ")

	err := enc.Encode(got)
	if err != nil {
		tb.Fatalf("marshal golden: %v", err)
	}

	want, err := fs.ReadFile(os.DirFS("."), path)
	if err != nil {
		tb.Fatalf("read golden %s: %v", path, err)
	}

	if buf.String() != string(want) {
		tb.Errorf("golden mismatch for %s:\n--- want ---\n%s\n--- got ---\n%s", path, want, buf.String())
	}
}

func baseOptions(home string, env map[string]string) load.Options {
	return load.Options{
		Env:          env,
		Flags:        nil,
		NoUserConfig: nil,
		Worktree:     load.Worktree{Root: "", GitDir: "", CommonDir: ""},
		Home:         home,
		ConfigFile:   "",
		Restricted:   false,
	}
}

func setupLayerFixtures(tb testing.TB, base string) ([][2]string, load.Worktree) {
	tb.Helper()

	home := filepath.Join(base, "home")
	sys1 := filepath.Join(base, "sys1")
	xdgCfg := filepath.Join(base, "xdg_cfg")
	root := filepath.Join(base, "repo")
	common := filepath.Join(base, "common")
	gitDir := filepath.Join(base, "gitdir")
	customFile := filepath.Join(base, "custom.toml")

	repls := [][2]string{
		{xdgCfg, "<XDG_CONFIG>"},
		{home, "<HOME>"},
		{sys1, "<SYS1>"},
		{root, "<ROOT>"},
		{common, "<COMMON>"},
		{gitDir, "<GITDIR>"},
		{customFile, "<CUSTOM>"},
	}

	writeFile(tb, filepath.Join(sys1, "tbhbdev", "config.toml"), timeoutKey+" = 10\n")
	writeFile(tb, filepath.Join(home, ".config", "tbhbdev", "config.toml"),
		timeoutKey+" = 20\n[analytics]\nport = 5433\n")
	writeFile(tb, filepath.Join(xdgCfg, "tbhbdev", "config.toml"),
		timeoutKey+" = 25\n[connect]\nendpoints = [\"https://a.example.com\"]\n")
	writeFile(tb, filepath.Join(root, ".tbhbdev", "config.toml"), timeoutKey+" = 40\n")
	writeFile(tb, filepath.Join(common, "tbhbdev", "config.toml"),
		timeoutKey+" = 50\n[analytics]\nhost = \"db.local\"\n[admin]\nprotected_repositories = [\"r1\"]\n")
	writeFile(tb, filepath.Join(gitDir, "tbhbdev", "config.worktree.toml"),
		timeoutKey+" = 60\n[connect]\nendpoints = [\"https://wt.example.com\"]\n"+
			"[admin]\nprotected_repositories = []\n[[agent.host]]\nname = \"h1\"\n")
	writeFile(tb, customFile, timeoutKey+" = 45\n[analytics]\npassword_file = \"/run/pw\"\n")

	return repls, load.Worktree{Root: root, GitDir: gitDir, CommonDir: common}
}

func buildLayerScenarios(base string, worktree load.Worktree) []struct {
	name string
	opts load.Options
} {
	emptyHome := filepath.Join(base, "empty_home")
	home := filepath.Join(base, "home")
	sys1 := filepath.Join(base, "sys1")
	xdgCfg := filepath.Join(base, "xdg_cfg")
	customFile := filepath.Join(base, "custom.toml")

	withWT := func(env map[string]string, tree load.Worktree) load.Options {
		opts := baseOptions(home, env)
		opts.Worktree = tree

		return opts
	}

	flagsOpts := withWT(
		map[string]string{xdgDirsEnv: sys1, xdgHomeEnv: xdgCfg, "TBHBDEV_GITHUB_TIMEOUT": "70"},
		worktree,
	)
	flagsOpts.Flags = map[string]any{timeoutKey: 80}

	return []struct {
		name string
		opts load.Options
	}{
		{"defaults_only", baseOptions(emptyHome, map[string]string{xdgDirsEnv: "relative"})},
		{"system_layer", baseOptions(emptyHome, map[string]string{xdgDirsEnv: "relative:" + sys1})},
		{"user_relative_xdg_fallback", baseOptions(home, map[string]string{xdgDirsEnv: sys1, xdgHomeEnv: "rel/cfg"})},
		{"user_explicit_xdg", baseOptions(home, map[string]string{xdgDirsEnv: sys1, xdgHomeEnv: xdgCfg})},
		{"repository_layer", withWT(map[string]string{xdgDirsEnv: sys1, xdgHomeEnv: xdgCfg}, load.Worktree{
			Root: worktree.Root, GitDir: "", CommonDir: "",
		})},
		{"local_layer", withWT(map[string]string{xdgDirsEnv: sys1, xdgHomeEnv: xdgCfg}, load.Worktree{
			Root: worktree.Root, GitDir: "", CommonDir: worktree.CommonDir,
		})},
		{"worktree_layer", withWT(map[string]string{xdgDirsEnv: sys1, xdgHomeEnv: xdgCfg}, worktree)},
		{"environment_layer", withWT(map[string]string{
			xdgDirsEnv: sys1, xdgHomeEnv: xdgCfg, "TBHBDEV_GITHUB_TIMEOUT": "70", "PGPORT": "5434",
		}, worktree)},
		{"flags_layer", flagsOpts},
		{"no_user_config_skip", withWT(map[string]string{
			xdgDirsEnv: sys1, xdgHomeEnv: xdgCfg, "TBHBDEV_NO_USER_CONFIG": "true",
		}, load.Worktree{Root: worktree.Root, GitDir: "", CommonDir: ""})},
		{"replacement_unrestricted", withWT(map[string]string{configFileEnv: customFile}, worktree)},
	}
}

func TestLoadEightLayersGolden(t *testing.T) {
	t.Parallel()

	base := t.TempDir()
	repls, worktree := setupLayerFixtures(t, base)
	keys := []string{
		timeoutKey, "analytics.host", "analytics.port",
		"connect.endpoints", "admin.protected_repositories", "agent.host",
	}

	cases := buildLayerScenarios(base, worktree)
	scenarios := make([]layerScenario, 0, len(cases))

	for _, testCase := range cases {
		cfg, err := load.Load(testCase.opts)
		if err != nil {
			t.Fatalf("%s: Load() error = %v", testCase.name, err)
		}

		scenarios = append(scenarios, layerScenario{
			Name:    testCase.name,
			Entries: snapshotEntries(cfg, keys, repls),
		})
	}

	checkGolden(t, "testdata/layers.golden.json", scenarios)
}

func TestLoadErrorsGolden(t *testing.T) {
	t.Parallel()

	base := t.TempDir()
	home := filepath.Join(base, "home")
	rootSecret := filepath.Join(base, "repo_secret")
	rootNonSafe := filepath.Join(base, "repo_nonsafe")
	rootShadow := filepath.Join(base, "repo_shadow")
	rootSymlink := filepath.Join(base, "repo_symlink")
	badTOMLHome := filepath.Join(base, "bad_toml_home")
	customFile := filepath.Join(base, "custom_secret.toml")
	missingFile := filepath.Join(base, "missing.toml")

	repls := [][2]string{
		{home, "<HOME>"},
		{rootSecret, "<ROOT_SECRET>"},
		{rootNonSafe, "<ROOT_NONSAFE>"},
		{rootShadow, "<ROOT_SHADOW>"},
		{rootSymlink, "<ROOT_SYMLINK>"},
		{badTOMLHome, "<BAD_HOME>"},
		{customFile, "<CUSTOM>"},
		{missingFile, "<MISSING>"},
	}

	writeFile(t, filepath.Join(rootSecret, ".tbhbdev", "config.toml"),
		"[analytics]\npassword_file = \"/run/secret\"\n")
	writeFile(t, filepath.Join(rootNonSafe, ".tbhbdev", "config.toml"),
		"[gh_budget]\nhourly_limit = 100\n")
	writeFile(t, filepath.Join(rootShadow, ".tbhbdev", "config.toml"),
		timeoutKey+" = 10\ncli.unknown = 1\n")
	writeFile(t, filepath.Join(badTOMLHome, ".config", "tbhbdev", "config.toml"),
		timeoutKey+" = [\n")
	writeFile(t, customFile, "[analytics]\npassword_file = \"/run/secret\"\n")

	target := filepath.Join(base, "external.toml")
	writeFile(t, target, timeoutKey+" = 10\n")

	err := os.MkdirAll(filepath.Join(rootSymlink, ".tbhbdev"), 0o750)
	if err != nil {
		t.Fatalf("mkdir symlink repo: %v", err)
	}

	err = os.Symlink(target, filepath.Join(rootSymlink, ".tbhbdev", "config.toml"))
	if err != nil {
		t.Fatalf("symlink: %v", err)
	}

	withRoot := func(root string, flags map[string]any) load.Options {
		opts := baseOptions(home, nil)
		opts.Worktree.Root = root
		opts.Flags = flags

		return opts
	}

	restrictedCustom := baseOptions(home, map[string]string{configFileEnv: customFile})
	restrictedCustom.Restricted = true

	cases := []struct {
		name string
		opts load.Options
	}{
		{name: "forbidden_secret_in_repository", opts: withRoot(rootSecret, nil)},
		{name: "forbidden_non_reposafe_in_repository", opts: withRoot(rootNonSafe, nil)},
		{name: "shadowed_unknown_key_in_repository", opts: withRoot(rootShadow, map[string]any{timeoutKey: 90})},
		{name: "symlink_in_repository_config", opts: withRoot(rootSymlink, nil)},
		{name: "restricted_replacement_with_secret", opts: restrictedCustom},
		{name: "missing_replacement_file", opts: baseOptions(home, map[string]string{configFileEnv: missingFile})},
		{name: "malformed_toml_file", opts: baseOptions(badTOMLHome, nil)},
		{name: "empty_pgport_env", opts: baseOptions(home, map[string]string{"PGPORT": ""})},
	}

	results := make([]errorScenario, 0, len(cases))

	for _, testCase := range cases {
		_, loadErr := load.Load(testCase.opts)
		if loadErr == nil {
			t.Fatalf("%s: Load() = nil; want error", testCase.name)
		}

		results = append(results, errorScenario{
			Name:  testCase.name,
			Error: normalize(loadErr.Error(), repls),
		})
	}

	checkGolden(t, "testdata/errors.golden.json", results)
}
