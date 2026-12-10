// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package config

import (
	"cmp"
	"errors"
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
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

// New merges inputs over the defaults of the shared registry. See [Registry.New].
func New(inputs ...Input) (Config, error) {
	return Default().New(inputs...)
}

// New merges inputs over the registered defaults, lowest layer first, and validates the result.
// It reads no files. Every failure names its key; the returned error joins all of them.
func (r Registry) New(inputs ...Input) (Config, error) {
	keys := r.keys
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
		flatten(keys, "", input.Values, flat)

		for _, name := range slices.Sorted(maps.Keys(flat)) {
			value, err := check(keys, name, flat[name], origin)
			if err != nil {
				errs = append(errs, err)

				continue
			}

			values[name] = value
		}
	}

	errs = append(errs, distinctRoles(values)...)

	if len(errs) > 0 {
		return Config{}, errors.Join(errs...)
	}

	// An omitted review reservation takes the effective build reservation and its origin.
	if reviewing, found := values[reviewMemoryKey]; found && reviewing.Value == nil {
		values[reviewMemoryKey] = values[runMemoryKey]
	}

	return Config{values: values}, nil
}

// distinctRoles refuses a role name that two analytics roles share, naming the later role.
func distinctRoles(values map[string]Value) []error {
	var errs []error

	owners := map[any]string{}

	roles := []string{keyAnalyticsOwnerRole, keyAnalyticsLoaderRole, keyAnalyticsReaderRole, keyAnalyticsGrafanaRole}

	for _, name := range roles {
		value, found := values[name]
		if !found {
			continue
		}

		if first, taken := owners[value.Value]; taken {
			errs = append(errs, &Error{Key: name, Origin: value.Origin, Reason: "must differ from " + first})

			continue
		}

		owners[value.Value] = name
	}

	return errs
}

// ReadSecret reads the file a secret key names and returns its content without trailing newlines.
// No error it returns carries the path or the content.
func (c Config) ReadSecret(name string) (string, error) {
	value, found := c.values[name]
	if !found || !value.Secret {
		return "", &Error{Key: name, Origin: value.Origin, Reason: "not a secret key"}
	}

	path, isText := value.Value.(string)
	if !isText || path == "" {
		return "", &Error{Key: name, Origin: value.Origin, Reason: "no secret file is set"}
	}

	data, err := os.ReadFile(filepath.Clean(path))
	if err != nil {
		// The wrapped cause names the failure without the path the read error carries.
		reason := "cannot read the secret file: " + errors.Unwrap(err).Error()

		return "", &Error{Key: name, Origin: value.Origin, Reason: reason}
	}

	secret := strings.TrimRight(string(data), "\r\n")
	if secret == "" {
		return "", &Error{Key: name, Origin: value.Origin, Reason: "the secret file is empty"}
	}

	return secret, nil
}

// Get returns the effective value of a declared key.
func (c Config) Get(name string) (Value, bool) {
	value, ok := c.values[name]

	return value, ok
}

func registered(keys map[string]Key, name string) bool {
	_, found := keys[name]

	return found
}

// flatten reduces nested tables to dotted names. A registered key keeps its table as its value.
func flatten(keys map[string]Key, prefix string, in, out map[string]any) {
	for name, value := range in {
		if prefix != "" {
			name = prefix + "." + name
		}

		if nested, ok := value.(map[string]any); ok && !registered(keys, name) {
			flatten(keys, name, nested, out)

			continue
		}

		out[name] = value
	}
}

// check validates one key against its layer, type and range and returns the normalized value.
func check(keys map[string]Key, name string, raw any, origin Origin) (Value, error) {
	fail := func(reason string) (Value, error) {
		return Value{}, &Error{Key: name, Origin: origin, Reason: reason}
	}

	key, found := keys[name]
	if !found {
		return fail("unknown key")
	}

	if origin.Layer == LayerRepository && (key.Secret || !key.RepoSafe) {
		return fail("not allowed in the committed repository layer")
	}

	value, reason := convert(key, raw)
	if reason != "" {
		return fail(reason)
	}

	return Value{Value: value, Origin: origin, Secret: key.Secret}, nil
}

// convert normalizes raw to the key's native type. A non-empty reason says why it cannot.
func convert(key Key, raw any) (any, string) {
	switch key.Kind {
	case KindInt:
		return convertInt(key, raw)
	case KindDuration:
		return convertDuration(raw)
	case KindString:
		return convertString(key, raw)
	case KindBool:
		if b, ok := raw.(bool); ok {
			return b, ""
		}

		return nil, fmt.Sprintf("want a boolean, got %T", raw)
	case KindStrings:
		return convertStrings(key, raw)
	case KindTables:
		return convertTables(raw)
	case KindAny:
		return raw, ""
	}

	return nil, "unsupported key type"
}

func convertInt(key Key, raw any) (any, string) {
	number, ok := toInt(raw)
	if !ok {
		return nil, fmt.Sprintf("want an integer, got %T", raw)
	}

	if number < key.Min || number > key.Max {
		return nil, fmt.Sprintf("%d is outside %d to %d", number, key.Min, key.Max)
	}

	return number, ""
}

var durationPattern = regexp.MustCompile(`^([0-9]+)([smh]?)$`)

const (
	secondsPerMinute = 60
	secondsPerHour   = 60 * secondsPerMinute
)

func unitSeconds(unit string) int {
	switch unit {
	case "m":
		return secondsPerMinute
	case "h":
		return secondsPerHour
	}

	return 1
}

// convertDuration reads bare seconds or a number ending in s, m or h, as whole seconds up to seven days.
func convertDuration(raw any) (any, string) {
	const want = "want seconds or a number ending in s, m or h, from 1 second to 7 days"

	seconds, isInt := toInt(raw)
	if text, isText := raw.(string); isText {
		match := durationPattern.FindStringSubmatch(text)
		if match == nil {
			return nil, want
		}

		count, err := strconv.Atoi(match[1])
		if err != nil {
			return nil, want
		}

		seconds, isInt = count*unitSeconds(match[2]), true
	}

	if !isInt || seconds < 1 || seconds > maxDurationSeconds {
		return nil, want
	}

	return seconds, ""
}

func convertString(key Key, raw any) (any, string) {
	text, ok := raw.(string)
	if !ok {
		return nil, fmt.Sprintf("want a string, got %T", raw)
	}

	if key.Min > 0 && strings.TrimSpace(text) == "" {
		return nil, "must not be blank"
	}

	if len(key.Choices) > 0 && !slices.Contains(key.Choices, text) {
		return nil, "want one of " + strings.Join(key.Choices, ", ")
	}

	return text, ""
}

func convertStrings(key Key, raw any) (any, string) {
	entries, ok := toStrings(raw)
	if !ok {
		return nil, fmt.Sprintf("want a list of strings, got %T", raw)
	}

	if key.Min > 0 && len(entries) < key.Min {
		return nil, "must not be empty"
	}

	if slices.Contains(entries, "") {
		return nil, "contains an empty string"
	}

	return entries, ""
}

func convertTables(raw any) (any, string) {
	switch list := raw.(type) {
	case []map[string]any:
		return list, ""
	case []any:
		for _, item := range list {
			if _, ok := item.(map[string]any); !ok {
				return nil, fmt.Sprintf("want an array of tables, got an item of type %T", item)
			}
		}

		return list, ""
	}

	return nil, fmt.Sprintf("want an array of tables, got %T", raw)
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
