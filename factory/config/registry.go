// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package config

import (
	"errors"
	"fmt"
	"maps"
	"slices"
)

var (
	errDuplicateKey = errors.New("key already registered")
	errUnknownBound = errors.New("environment binding names an unregistered key")
)

// Binding feeds one key from an environment variable or a command-line flag. Env or Flag names the source;
// a flag name has no leading dashes. A flag value is used as given. A nil Parse keeps the environment text as a string.
type Binding struct {
	Parse func(text string) any
	Env   string
	Flag  string
	Key   string
}

// Module is what one module registers: its keys and the environment variables that feed them.
type Module struct {
	Keys []Key
	Env  []Binding
}

// Registry is the set of keys and environment bindings that modules registered.
type Registry struct {
	keys map[string]Key
	env  []Binding
}

// NewRegistry registers the modules in order. A key name may be registered once, and a binding
// must name a registered key.
func NewRegistry(modules ...Module) (Registry, error) {
	return Registry{keys: map[string]Key{}, env: nil}.Extend(modules...)
}

// Default returns the registry of the settings the factory tools share.
// It panics if the built-in modules disagree, which only a bad edit to them can cause.
func Default() Registry {
	registry, err := NewRegistry(Module{Keys: legacyKeys(), Env: nil}, cliModule())
	if err != nil {
		panic(err)
	}

	return registry
}

// Extend returns a copy of the registry with the modules registered after its own.
func (r Registry) Extend(modules ...Module) (Registry, error) {
	next := Registry{keys: maps.Clone(r.keys), env: slices.Clone(r.env)}

	for _, module := range modules {
		for _, key := range module.Keys {
			if _, taken := next.keys[key.Name]; taken {
				return Registry{}, fmt.Errorf("%w: %s", errDuplicateKey, key.Name)
			}

			next.keys[key.Name] = key
		}

		next.env = append(next.env, module.Env...)
	}

	for _, binding := range next.env {
		if _, found := next.keys[binding.Key]; !found {
			return Registry{}, fmt.Errorf("%w: %s%s feeds %s", errUnknownBound, binding.Env, binding.Flag, binding.Key)
		}
	}

	return next, nil
}

// Bindings returns the environment bindings in registration order.
func (r Registry) Bindings() []Binding {
	return slices.Clone(r.env)
}
