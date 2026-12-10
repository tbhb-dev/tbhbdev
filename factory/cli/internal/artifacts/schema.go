// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package artifacts

import (
	"fmt"
	"math"
	"regexp"
	"slices"
	"unicode/utf8"
)

// validate checks value against the JSON Schema keywords the artifact schemas
// use: type, const, enum, pattern, minLength, minimum, required, properties
// and additionalProperties false.
func validate(schema map[string]any, value any, path string) error {
	if want, ok := schema["const"]; ok && want != value {
		return fmt.Errorf("%s: want %v, got %v", path, want, value)
	}
	if enum, ok := schema["enum"].([]any); ok && !slices.Contains(enum, value) {
		return fmt.Errorf("%s: %v is not one of %v", path, value, enum)
	}
	if types, ok := schema["type"]; ok && !hasType(types, value) {
		return fmt.Errorf("%s: %v is not of type %v", path, value, types)
	}
	switch v := value.(type) {
	case string:
		if pattern, ok := schema["pattern"].(string); ok && !regexp.MustCompile(pattern).MatchString(v) {
			return fmt.Errorf("%s: %q does not match %s", path, v, pattern)
		}
		if n, ok := schema["minLength"].(float64); ok && float64(utf8.RuneCountInString(v)) < n {
			return fmt.Errorf("%s: shorter than %v", path, n)
		}
	case float64:
		if n, ok := schema["minimum"].(float64); ok && v < n {
			return fmt.Errorf("%s: %v is below %v", path, v, n)
		}
	case map[string]any:
		return validateObject(schema, v, path)
	}
	return nil
}

func validateObject(schema map[string]any, object map[string]any, path string) error {
	properties, _ := schema["properties"].(map[string]any)
	required, _ := schema["required"].([]any)
	for _, name := range required {
		if _, ok := object[name.(string)]; !ok {
			return fmt.Errorf("%s: missing %s", path, name)
		}
	}
	for name, field := range object {
		sub, known := properties[name].(map[string]any)
		if !known {
			if schema["additionalProperties"] == false {
				return fmt.Errorf("%s: unknown field %s", path, name)
			}
			continue
		}
		if err := validate(sub, field, path+"."+name); err != nil {
			return err
		}
	}
	return nil
}

func hasType(types, value any) bool {
	names, ok := types.([]any)
	if !ok {
		names = []any{types}
	}
	return slices.ContainsFunc(names, func(name any) bool {
		switch name {
		case "string":
			_, ok := value.(string)
			return ok
		case "boolean":
			_, ok := value.(bool)
			return ok
		case "object":
			_, ok := value.(map[string]any)
			return ok
		case "null":
			return value == nil
		case "number":
			_, ok := value.(float64)
			return ok
		case "integer":
			n, ok := value.(float64)
			return ok && n == math.Trunc(n)
		}
		return false
	})
}
