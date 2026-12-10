// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package load reads configuration sources and builds a typed snapshot.
package load

import (
	"errors"
	"fmt"
	"io/fs"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strings"

	"github.com/pelletier/go-toml/v2"

	"go.tbhb.dev/tbhbdev/factory/config"
)

// Options supplies the invocation environment, changed flags, worktree paths, and resolved loader controls.
// Root, GitDir, and CommonDir are empty outside a worktree. Replacement is the selected absolute path.
// Registry names the keys and environment bindings to read; nil means [config.Default].
type Options struct {
	Registry                                   *config.Registry
	Env                                        map[string]string
	Flags                                      map[string]any
	Home, Root, GitDir, CommonDir, Replacement string
	SkipUser, Restricted                       bool
}

const fileKey = "load.file"

// Read collects the selected files and overrides and validates each input through the settings model.
func Read(options Options) (config.Config, error) {
	registry := config.Default()
	if options.Registry != nil {
		registry = *options.Registry
	}

	paths := filePaths(options)
	inputs := make([]config.Input, 0, len(paths)+len(options.Env)+len(options.Flags))

	for _, layer := range slices.Sorted(maps.Keys(paths)) {
		origin := config.Origin{Layer: layer, Source: paths[layer]}

		values, err := decode(origin, options.Replacement != "")
		if err != nil {
			return config.Config{}, err
		}

		inputs = append(inputs, config.Input{Layer: layer, Source: origin.Source, Values: values})
	}

	inputs = append(inputs, bound(registry, options)...)

	snapshot, err := registry.New(inputs...)
	if err != nil {
		return snapshot, fmt.Errorf("validate settings: %w", err)
	}

	return snapshot, nil
}

// bound reads the registered environment variables, then the registered flags that the invocation changed.
func bound(registry config.Registry, options Options) []config.Input {
	var inputs []config.Input

	for _, binding := range registry.Bindings() {
		if text, found := options.Env[binding.Env]; found && binding.Env != "" {
			var value any = text

			if binding.Parse != nil {
				value = binding.Parse(text)
			}

			inputs = append(inputs, config.Input{
				Layer: config.LayerEnvironment, Source: binding.Env, Values: map[string]any{binding.Key: value},
			})
		}
	}

	for _, binding := range registry.Bindings() {
		if value, changed := options.Flags[binding.Flag]; changed && binding.Flag != "" {
			inputs = append(inputs, config.Input{
				Layer: config.LayerFlags, Source: "--" + binding.Flag, Values: map[string]any{binding.Key: value},
			})
		}
	}

	return inputs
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
	case errors.Is(err, fs.ErrNotExist) && !required && !link:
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
	if err != nil {
		return false
	}

	return info.Mode()&os.ModeSymlink != 0
}
