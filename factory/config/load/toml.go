// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package load

import (
	"errors"
	"fmt"
	"strings"
)

var (
	errTOMLSyntax       = errors.New("invalid TOML")
	errDuplicateKey     = errors.New("duplicate key")
	errTableConflict    = errors.New("key conflicts with non-table")
	errUnterminatedText = errors.New("unterminated string")
)

type tomlParser struct {
	src string
	pos int
}

func parseTOML(data []byte) (map[string]any, error) {
	root := map[string]any{}
	current := root
	parser := &tomlParser{src: string(data), pos: 0}

	for {
		parser.skipSpaceAndComments()

		if parser.eof() {
			return root, nil
		}

		if parser.peek() == '[' {
			var err error

			current, err = parser.parseHeader(root)
			if err != nil {
				return nil, err
			}

			continue
		}

		err := parser.parseAssignment(current)
		if err != nil {
			return nil, err
		}
	}
}

func (parser *tomlParser) eof() bool {
	return parser.pos >= len(parser.src)
}

func (parser *tomlParser) peek() byte {
	return parser.src[parser.pos]
}

func (parser *tomlParser) skipHorizSpace() {
	for !parser.eof() && (parser.peek() == ' ' || parser.peek() == '\t') {
		parser.pos++
	}
}

func (parser *tomlParser) skipSpaceAndComments() {
	for !parser.eof() {
		switch parser.peek() {
		case ' ', '\t', '\r', '\n':
			parser.pos++
		case '#':
			for !parser.eof() && parser.peek() != '\n' {
				parser.pos++
			}
		default:
			return
		}
	}
}

func (parser *tomlParser) expectLineEnd() error {
	parser.skipHorizSpace()

	if parser.eof() {
		return nil
	}

	if parser.peek() == '#' {
		for !parser.eof() && parser.peek() != '\n' {
			parser.pos++
		}

		return nil
	}

	if parser.peek() == '\r' {
		parser.pos++
	}

	if !parser.eof() && parser.peek() == '\n' {
		parser.pos++

		return nil
	}

	return fmt.Errorf("%w: unexpected trailing character %q", errTOMLSyntax, parser.peek())
}

func (parser *tomlParser) parseHeader(root map[string]any) (map[string]any, error) {
	parser.pos++ // '['
	isArray := !parser.eof() && parser.peek() == '['

	if isArray {
		parser.pos++
	}

	parts, err := parser.parseKeyPath()
	if err != nil {
		return nil, err
	}

	parser.skipHorizSpace()

	if parser.eof() || parser.peek() != ']' {
		return nil, fmt.Errorf("%w: expected ']'", errTOMLSyntax)
	}

	parser.pos++

	if isArray {
		if parser.eof() || parser.peek() != ']' {
			return nil, fmt.Errorf("%w: expected ']]'", errTOMLSyntax)
		}

		parser.pos++
	}

	endErr := parser.expectLineEnd()
	if endErr != nil {
		return nil, endErr
	}

	if isArray {
		return ensureArrayTable(root, parts)
	}

	return ensureTable(root, parts)
}

func ensureTable(root map[string]any, parts []string) (map[string]any, error) {
	cur := root

	for _, part := range parts {
		existing, exists := cur[part]
		if !exists {
			next := map[string]any{}
			cur[part] = next
			cur = next

			continue
		}

		switch typed := existing.(type) {
		case map[string]any:
			cur = typed
		case []map[string]any:
			if len(typed) == 0 {
				return nil, fmt.Errorf("%w: %s", errTableConflict, part)
			}

			cur = typed[len(typed)-1]
		default:
			return nil, fmt.Errorf("%w: %s", errTableConflict, part)
		}
	}

	return cur, nil
}

func ensureArrayTable(root map[string]any, parts []string) (map[string]any, error) {
	parent, err := ensureTable(root, parts[:len(parts)-1])
	if err != nil {
		return nil, err
	}

	last := parts[len(parts)-1]
	entry := map[string]any{}

	existing, exists := parent[last]
	if !exists {
		parent[last] = []map[string]any{entry}

		return entry, nil
	}

	list, ok := existing.([]map[string]any)
	if !ok {
		return nil, fmt.Errorf("%w: %s", errTableConflict, last)
	}

	parent[last] = append(list, entry)

	return entry, nil
}

func (parser *tomlParser) parseAssignment(target map[string]any) error {
	parts, err := parser.parseKeyPath()
	if err != nil {
		return err
	}

	parser.skipHorizSpace()

	if parser.eof() || parser.peek() != '=' {
		return fmt.Errorf("%w: expected '='", errTOMLSyntax)
	}

	parser.pos++
	parser.skipHorizSpace()

	val, err := parser.parseValue()
	if err != nil {
		return err
	}

	endErr := parser.expectLineEnd()
	if endErr != nil {
		return endErr
	}

	parent, err := ensureTable(target, parts[:len(parts)-1])
	if err != nil {
		return err
	}

	leaf := parts[len(parts)-1]
	if _, exists := parent[leaf]; exists {
		return fmt.Errorf("%w: %s", errDuplicateKey, strings.Join(parts, "."))
	}

	parent[leaf] = val

	return nil
}

func (parser *tomlParser) parseKeyPath() ([]string, error) {
	var parts []string

	for {
		parser.skipHorizSpace()

		part, err := parser.parseKeySegment()
		if err != nil {
			return nil, err
		}

		parts = append(parts, part)

		parser.skipHorizSpace()

		if parser.eof() || parser.peek() != '.' {
			return parts, nil
		}

		parser.pos++
	}
}

func (parser *tomlParser) parseKeySegment() (string, error) {
	if parser.eof() {
		return "", fmt.Errorf("%w: expected key", errTOMLSyntax)
	}

	if parser.peek() == '"' {
		return parser.parseBasicString()
	}

	if parser.peek() == '\'' {
		return parser.parseLiteralString()
	}

	start := parser.pos
	for !parser.eof() && isBareKeyChar(parser.peek()) {
		parser.pos++
	}

	if parser.pos == start {
		return "", fmt.Errorf("%w: invalid key character %q", errTOMLSyntax, parser.peek())
	}

	return parser.src[start:parser.pos], nil
}

func isBareKeyChar(char byte) bool {
	return (char >= 'a' && char <= 'z') ||
		(char >= 'A' && char <= 'Z') ||
		(char >= '0' && char <= '9') ||
		char == '_' || char == '-'
}
