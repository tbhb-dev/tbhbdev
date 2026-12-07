// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package config

import (
	"cmp"
	"errors"
	"fmt"
	"maps"
	"slices"
)

// Input is one layer's decoded settings. Nested maps flatten to dotted key names.
type Input struct {
	Values map[string]any
	Source string
	Layer  Layer
}

// Error reports one failing key with the source that supplied it.
type Error struct {
	Key    string
	Reason string
	Origin Origin
}

// Error implements the error interface.
func (e *Error) Error() string {
	return fmt.Sprintf("%s (%s %s): %s", e.Key, e.Origin.Layer, e.Origin.Source, e.Reason)
}

// Config is an immutable snapshot of effective values and their origins.
type Config struct {
	values map[string]Value
}

// New merges inputs over the schema defaults, lowest layer first, and validates the result.
// It reads no files. Every failure names its key; the returned error joins all of them.
func New(inputs ...Input) (Config, error) {
	keys := schema()
	defaults := Origin{Layer: LayerDefaults, Source: "schema"}
	values := make(map[string]Value, len(keys))

	for name, key := range keys {
		values[name] = Value{Value: key.Default, Origin: defaults, Secret: key.Secret}
	}

	var errs []error

	ordered := slices.Clone(inputs)
	slices.SortStableFunc(ordered, func(a, b Input) int {
		return cmp.Compare(a.Layer, b.Layer)
	})

	for _, input := range ordered {
		origin := Origin{Layer: input.Layer, Source: input.Source}
		flat := map[string]any{}
		flatten("", input.Values, flat)

		for _, name := range slices.Sorted(maps.Keys(flat)) {
			value, err := check(keys, name, flat[name], origin)
			if err != nil {
				errs = append(errs, err)

				continue
			}

			values[name] = Value{Value: value, Origin: origin, Secret: keys[name].Secret}
		}
	}

	if len(errs) > 0 {
		return Config{}, errors.Join(errs...)
	}

	return Config{values: values}, nil
}

// Get returns the effective value of a declared key.
func (c Config) Get(name string) (Value, bool) {
	value, ok := c.values[name]

	return value, ok
}

func flatten(prefix string, in, out map[string]any) {
	for name, value := range in {
		if prefix != "" {
			name = prefix + "." + name
		}

		if nested, ok := value.(map[string]any); ok {
			flatten(name, nested, out)

			continue
		}

		out[name] = value
	}
}

// check validates one key against its layer, type and range and returns the normalized value.
func check(keys map[string]Key, name string, raw any, origin Origin) (any, error) {
	fail := func(format string, args ...any) (any, error) {
		return nil, &Error{Key: name, Origin: origin, Reason: fmt.Sprintf(format, args...)}
	}

	key, found := keys[name]
	if !found {
		return fail("unknown key")
	}

	if origin.Layer == LayerRepository && (key.Secret || !key.RepoSafe) {
		return fail("not allowed in the committed repository layer")
	}

	switch key.Kind {
	case KindInt:
		number, ok := toInt(raw)
		if !ok {
			return fail("want an integer, got %T", raw)
		}

		if number < key.Min || number > key.Max {
			return fail("%d is outside %d to %d", number, key.Min, key.Max)
		}

		return number, nil
	case KindString:
		if s, ok := raw.(string); ok {
			return s, nil
		}

		return fail("want a string, got %T", raw)
	case KindBool:
		if b, ok := raw.(bool); ok {
			return b, nil
		}

		return fail("want a boolean, got %T", raw)
	case KindStrings:
		return checkStrings(key, raw, fail)
	}

	return fail("unsupported key type")
}

func checkStrings(key Key, raw any, fail func(string, ...any) (any, error)) (any, error) {
	entries, ok := toStrings(raw)
	if !ok {
		return fail("want a list of strings, got %T", raw)
	}

	if key.Min > 0 && len(entries) < key.Min {
		return fail("must not be empty")
	}

	if slices.Contains(entries, "") {
		return fail("contains an empty string")
	}

	return entries, nil
}

func toInt(raw any) (int, bool) {
	switch n := raw.(type) {
	case int:
		return n, true
	case int64:
		return int(n), true
	}

	return 0, false
}

func toStrings(raw any) ([]string, bool) {
	switch entries := raw.(type) {
	case []string:
		return slices.Clone(entries), true
	case []any:
		out := make([]string, len(entries))
		for idx, entry := range entries {
			s, ok := entry.(string)
			if !ok {
				return nil, false
			}

			out[idx] = s
		}

		return out, true
	}

	return nil, false
}
