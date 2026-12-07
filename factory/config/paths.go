// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package config

import "path/filepath"

// Dirs holds the base directories derived from a home directory and environment.
type Dirs struct {
	Config string
	State  string
	Cache  string
	Data   string
}

// ResolveDirs derives base directories from supplied values without reading the process.
// An unset, empty or relative XDG value falls back to its default under home.
func ResolveDirs(home string, env map[string]string) Dirs {
	pick := func(name, fallback string) string {
		if dir := env[name]; filepath.IsAbs(dir) {
			return dir
		}

		return filepath.Join(home, fallback)
	}

	return Dirs{
		Config: pick("XDG_CONFIG_HOME", ".config"),
		State:  pick("XDG_STATE_HOME", ".local/state"),
		Cache:  pick("XDG_CACHE_HOME", ".cache"),
		Data:   pick("XDG_DATA_HOME", ".local/share"),
	}
}
