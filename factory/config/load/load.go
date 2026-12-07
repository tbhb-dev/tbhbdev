// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package load reads the eight configuration layers from files, environment, and flags.
package load

import (
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/config"
)

// Worktree holds the discovered Git directories for repository-scoped configuration layers.
type Worktree struct {
	Root      string
	GitDir    string
	CommonDir string
}

// Options supplies process-free inputs for loading configuration.
type Options struct {
	Env          map[string]string
	Flags        map[string]any
	NoUserConfig *bool
	Worktree     Worktree
	Home         string
	ConfigFile   string
	Restricted   bool
}

var (
	errSymlinkNotAllowed = errors.New("symlink not allowed in committed repository config")
	errInvalidBool       = errors.New("want true or false")
	errInvalidInt        = errors.New("want an integer")
)

const (
	defaultSystemConfigDir = "/etc/xdg"
	configSubdir           = "tbhbdev"
	configFileName         = "config.toml"
	worktreeFileName       = "config.worktree.toml"
)

// Load resolves the eight configuration layers and returns the validated Config snapshot.
func Load(opts Options) (config.Config, error) {
	noUser, err := resolveNoUserConfig(opts)
	if err != nil {
		return config.Config{}, err
	}

	configFile := opts.ConfigFile
	if configFile == "" {
		configFile = opts.Env["TBHBDEV_CONFIG"]
	}

	inputs, err := collectFileInputs(opts, configFile, noUser)
	if err != nil {
		return config.Config{}, err
	}

	envInputs, err := collectEnvInputs(opts.Env)
	if err != nil {
		return config.Config{}, err
	}

	inputs = append(inputs, envInputs...)

	if len(opts.Flags) > 0 {
		inputs = append(inputs, config.Input{
			Layer:  config.LayerFlags,
			Source: "flags",
			Values: opts.Flags,
		})
	}

	cfg, err := config.New(inputs...)
	if err != nil {
		return config.Config{}, fmt.Errorf("%w", err)
	}

	return cfg, nil
}

func resolveNoUserConfig(opts Options) (bool, error) {
	if opts.NoUserConfig != nil {
		return *opts.NoUserConfig, nil
	}

	raw, ok := opts.Env["TBHBDEV_NO_USER_CONFIG"]
	if !ok || raw == "" {
		return false, nil
	}

	switch strings.ToLower(raw) {
	case "true":
		return true, nil
	case "false":
		return false, nil
	default:
		return false, fmt.Errorf("TBHBDEV_NO_USER_CONFIG: %w, got %q", errInvalidBool, raw)
	}
}

func collectFileInputs(opts Options, configFile string, noUser bool) ([]config.Input, error) {
	if configFile != "" {
		values, err := readRequiredTOML(configFile)
		if err != nil {
			return nil, err
		}

		layer := config.LayerUser
		if opts.Restricted {
			layer = config.LayerRepository
		}

		return []config.Input{{Layer: layer, Source: configFile, Values: values}}, nil
	}

	var inputs []config.Input

	if !noUser {
		sysPath := filepath.Join(systemConfigDir(opts.Env), configSubdir, configFileName)

		sysInput, found, err := readOptionalTOML(config.LayerSystem, sysPath)
		if err != nil {
			return nil, err
		}

		if found {
			inputs = append(inputs, sysInput)
		}

		dirs := config.ResolveDirs(opts.Home, opts.Env)
		userPath := filepath.Join(dirs.Config, configSubdir, configFileName)

		userInput, found, err := readOptionalTOML(config.LayerUser, userPath)
		if err != nil {
			return nil, err
		}

		if found {
			inputs = append(inputs, userInput)
		}
	}

	wtInputs, err := collectWorktreeInputs(opts.Worktree)
	if err != nil {
		return nil, err
	}

	return append(inputs, wtInputs...), nil
}

func collectWorktreeInputs(worktree Worktree) ([]config.Input, error) {
	var inputs []config.Input

	if worktree.Root != "" {
		repoDir := filepath.Join(worktree.Root, "."+configSubdir)
		repoPath := filepath.Join(repoDir, configFileName)

		err := rejectSymlink(repoDir, repoPath)
		if err != nil {
			return nil, err
		}

		inputs, err = appendOptionalTOML(inputs, config.LayerRepository, repoPath)
		if err != nil {
			return nil, err
		}
	}

	extra := []struct {
		dir   string
		file  string
		layer config.Layer
	}{
		{dir: worktree.CommonDir, file: configFileName, layer: config.LayerLocal},
		{dir: worktree.GitDir, file: worktreeFileName, layer: config.LayerWorktree},
	}

	for _, item := range extra {
		if item.dir == "" {
			continue
		}

		var err error

		inputs, err = appendOptionalTOML(inputs, item.layer, filepath.Join(item.dir, configSubdir, item.file))
		if err != nil {
			return nil, err
		}
	}

	return inputs, nil
}

func appendOptionalTOML(inputs []config.Input, layer config.Layer, path string) ([]config.Input, error) {
	input, found, err := readOptionalTOML(layer, path)
	if err != nil {
		return nil, err
	}

	if found {
		inputs = append(inputs, input)
	}

	return inputs, nil
}

func systemConfigDir(env map[string]string) string {
	raw := env["XDG_CONFIG_DIRS"]
	if raw == "" {
		return defaultSystemConfigDir
	}

	for entry := range strings.SplitSeq(raw, ":") {
		if filepath.IsAbs(entry) {
			return entry
		}
	}

	return defaultSystemConfigDir
}

func rejectSymlink(dirPath, filePath string) error {
	for _, candidate := range []string{dirPath, filePath} {
		info, err := os.Lstat(candidate)
		if err != nil {
			if errors.Is(err, os.ErrNotExist) {
				continue
			}

			return fmt.Errorf("stat %s: %w", candidate, err)
		}

		if info.Mode()&os.ModeSymlink != 0 {
			return fmt.Errorf("%s: %w", filePath, errSymlinkNotAllowed)
		}
	}

	return nil
}

func readFileBytes(path string) ([]byte, error) {
	data, err := fs.ReadFile(os.DirFS(filepath.Dir(path)), filepath.Base(path))
	if err != nil {
		return nil, fmt.Errorf("%w", err)
	}

	return data, nil
}

func readOptionalTOML(layer config.Layer, path string) (config.Input, bool, error) {
	var zero config.Input

	data, err := readFileBytes(path)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return zero, false, nil
		}

		return zero, false, fmt.Errorf("%s (%s): %w", path, layer, err)
	}

	values, err := parseTOML(data)
	if err != nil {
		return zero, false, fmt.Errorf("%s (%s): %w", path, layer, err)
	}

	return config.Input{Layer: layer, Source: path, Values: values}, true, nil
}

func readRequiredTOML(path string) (map[string]any, error) {
	data, err := readFileBytes(path)
	if err != nil {
		return nil, fmt.Errorf("%s: %w", path, err)
	}

	values, err := parseTOML(data)
	if err != nil {
		return nil, fmt.Errorf("%s: %w", path, err)
	}

	return values, nil
}

type envBinding struct {
	envName string
	keyName string
	isInt   bool
}

func collectEnvInputs(env map[string]string) ([]config.Input, error) {
	bindings := []envBinding{
		{envName: "TBHBDEV_GITHUB_TIMEOUT", keyName: "cli.github_timeout", isInt: true},
		{envName: "PGHOST", keyName: "analytics.host", isInt: false},
		{envName: "PGPORT", keyName: "analytics.port", isInt: true},
		{envName: "PGDATABASE", keyName: "analytics.database", isInt: false},
		{envName: "PGUSER", keyName: "analytics.user", isInt: false},
		{envName: "OTEL_EXPORTER_OTLP_ENDPOINT", keyName: "agent.otel.endpoint", isInt: false},
	}

	var inputs []config.Input

	for _, binding := range bindings {
		raw, present := env[binding.envName]
		if !present {
			continue
		}

		var val any = raw

		if binding.isInt {
			num, err := strconv.Atoi(strings.TrimSpace(raw))
			if err != nil {
				return nil, &config.Error{
					Key:    binding.keyName,
					Reason: fmt.Sprintf("%s, got %q", errInvalidInt, raw),
					Origin: config.Origin{Layer: config.LayerEnvironment, Source: binding.envName},
				}
			}

			val = num
		}

		inputs = append(inputs, config.Input{
			Layer:  config.LayerEnvironment,
			Source: binding.envName,
			Values: map[string]any{binding.keyName: val},
		})
	}

	return inputs, nil
}
