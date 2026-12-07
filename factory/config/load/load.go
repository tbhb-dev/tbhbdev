// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package load reads configuration sources and builds a typed snapshot.
package load

import (
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"github.com/pelletier/go-toml/v2"

	"go.tbhb.dev/tbhbdev/factory/config"
)

// Options supplies the invocation environment, changed flags, worktree paths, and resolved loader controls.
// Root, GitDir, and CommonDir are empty outside a worktree. Replacement is the selected absolute path.
type Options struct {
	Env                                        map[string]string
	Flags                                      map[string]any
	Home, Root, GitDir, CommonDir, Replacement string
	SkipUser, Restricted                       bool
}

const (
	timeoutKey = "cli.github_timeout"
	fileKey    = "load.file"
)

// Read collects the selected files and overrides and validates each input through the settings model.
func Read(options Options) (config.Config, error) {
	paths := filePaths(options)
	inputs := make([]config.Input, 0, len(paths)+len(options.Env)+len(options.Flags))

	for layer := config.LayerSystem; layer <= config.LayerWorktree; layer++ {
		path, present := paths[layer]
		if !present {
			continue
		}

		origin := config.Origin{Layer: layer, Source: path}

		values, err := decode(origin, options.Replacement != "")
		if err != nil {
			return config.Config{}, err
		}

		inputs = append(inputs, config.Input{Layer: layer, Source: path, Values: values})
	}

	for _, binding := range []struct{ env, key, suffix string }{
		{"TBHBDEV_GITHUB_TIMEOUT", timeoutKey, "s"},
		{"PGPORT", "analytics.port", ""},
		{"PGHOST", "analytics.host", ""},
		{"PGDATABASE", "analytics.database", ""},
		{"PGUSER", "analytics.user", ""},
	} {
		if text, found := options.Env[binding.env]; found {
			var value any = text

			if binding.key == timeoutKey || binding.key == "analytics.port" {
				value = integerValue(strings.TrimSuffix(text, binding.suffix))
			}

			inputs = append(inputs, config.Input{
				Layer: config.LayerEnvironment, Source: binding.env, Values: map[string]any{binding.key: value},
			})
		}
	}

	if value, changed := options.Flags["github-timeout"]; changed {
		inputs = append(inputs, config.Input{
			Layer: config.LayerFlags, Source: "--github-timeout", Values: map[string]any{timeoutKey: value},
		})
	}

	return config.New(inputs...) //nolint:wrapcheck // The model already reports each key and source.
}

func filePaths(options Options) map[config.Layer]string {
	const name = "tbhbdev/config.toml"

	paths := make(map[config.Layer]string)

	if options.Replacement != "" {
		layer := config.LayerUser
		if options.Restricted {
			layer = config.LayerRepository
		}

		paths[layer] = options.Replacement

		return paths
	}

	if !options.SkipUser {
		paths[config.LayerSystem] = filepath.Join("/etc/xdg", name)
		paths[config.LayerUser] = filepath.Join(config.ResolveDirs(options.Home, options.Env).Config, name)

		for dir := range strings.SplitSeq(options.Env["XDG_CONFIG_DIRS"], ":") {
			if filepath.IsAbs(dir) {
				paths[config.LayerSystem] = filepath.Join(dir, name)

				break
			}
		}
	}

	if options.Root != "" {
		paths[config.LayerRepository] = filepath.Join(options.Root, ".tbhbdev", "config.toml")
		paths[config.LayerLocal] = filepath.Join(options.CommonDir, name)
		paths[config.LayerWorktree] = filepath.Join(options.GitDir, "tbhbdev", "config.worktree.toml")
	}

	return paths
}

func integerValue(text string) any {
	number, err := strconv.Atoi(text)
	if err != nil {
		return text
	}

	return number
}

func decode(origin config.Origin, required bool) (map[string]any, error) {
	data, err := readFile(origin.Source, required, origin.Layer == config.LayerRepository && !required)
	if err != nil {
		return nil, &config.Error{Key: fileKey, Origin: origin, Reason: err.Error()}
	}

	var values map[string]any

	parseErr := toml.Unmarshal(data, &values)
	if parseErr != nil {
		reason := "invalid TOML"

		if detail, ok := errors.AsType[*toml.DecodeError](parseErr); ok {
			line, column := detail.Position()
			reason = fmt.Sprintf("invalid TOML at line %d, column %d", line, column)
		}

		return nil, &config.Error{Key: fileKey, Origin: origin, Reason: reason}
	}

	if version, found := values["version"]; found && version != int64(1) {
		return nil, &config.Error{Key: "version", Origin: origin, Reason: "expected configuration version 1"}
	}

	delete(values, "version")

	return values, nil
}

var (
	errCommittedLink = errors.New("symlink in committed configuration path")
	errRegularFile   = errors.New("expected a regular file")
)

func readFile(path string, required, committed bool) ([]byte, error) {
	link := symlink(path)
	if committed && (link || symlink(filepath.Dir(path))) {
		return nil, errCommittedLink
	}

	info, err := os.Stat(path)
	switch {
	case errors.Is(err, fs.ErrNotExist):
		if required || link {
			return nil, fs.ErrNotExist
		}

		return nil, nil
	case err != nil:
		return nil, fmt.Errorf("inspect configuration: %w", err)
	case !info.Mode().IsRegular():
		return nil, errRegularFile
	}

	data, err := os.ReadFile(filepath.Clean(path))
	if err != nil {
		return nil, fmt.Errorf("read configuration: %w", err)
	}

	return data, nil
}

func symlink(path string) bool {
	info, err := os.Lstat(path)

	return err == nil && info.Mode()&os.ModeSymlink != 0
}
