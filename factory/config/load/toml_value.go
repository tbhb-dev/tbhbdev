// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package load

import (
	"fmt"
	"strconv"
	"strings"
	"unicode"
)

func (parser *tomlParser) parseValue() (any, error) {
	if parser.eof() {
		return nil, fmt.Errorf("%w: expected value", errTOMLSyntax)
	}

	switch parser.peek() {
	case '"':
		return parser.parseBasicString()
	case '\'':
		return parser.parseLiteralString()
	case '[':
		return parser.parseArray()
	case '{':
		return parser.parseInlineTable()
	default:
		return parser.parseScalar()
	}
}

func (parser *tomlParser) parseBasicString() (string, error) {
	parser.pos++ // '"'

	var buf strings.Builder

	for !parser.eof() {
		char := parser.peek()
		parser.pos++

		if char == '"' {
			return buf.String(), nil
		}

		if char == '\n' {
			return "", errUnterminatedText
		}

		if char != '\\' {
			buf.WriteByte(char)

			continue
		}

		if parser.eof() {
			return "", errUnterminatedText
		}

		esc := parser.peek()
		parser.pos++

		switch esc {
		case '"', '\\':
			buf.WriteByte(esc)
		case 'n':
			buf.WriteByte('\n')
		case 'r':
			buf.WriteByte('\r')
		case 't':
			buf.WriteByte('\t')
		default:
			return "", fmt.Errorf("%w: unknown escape \\%c", errTOMLSyntax, esc)
		}
	}

	return "", errUnterminatedText
}

func (parser *tomlParser) parseLiteralString() (string, error) {
	parser.pos++ // '\''
	start := parser.pos

	for !parser.eof() {
		if parser.peek() == '\'' {
			val := parser.src[start:parser.pos]
			parser.pos++

			return val, nil
		}

		if parser.peek() == '\n' {
			return "", errUnterminatedText
		}

		parser.pos++
	}

	return "", errUnterminatedText
}

func (parser *tomlParser) parseArray() ([]any, error) {
	parser.pos++ // '['

	items := []any{}

	for {
		parser.skipSpaceAndComments()

		if parser.eof() {
			return nil, fmt.Errorf("%w: unterminated array", errTOMLSyntax)
		}

		if parser.peek() == ']' {
			parser.pos++

			return items, nil
		}

		val, err := parser.parseValue()
		if err != nil {
			return nil, err
		}

		items = append(items, val)

		parser.skipSpaceAndComments()

		if parser.eof() {
			return nil, fmt.Errorf("%w: unterminated array", errTOMLSyntax)
		}

		if parser.peek() == ',' {
			parser.pos++

			continue
		}

		if parser.peek() != ']' {
			return nil, fmt.Errorf("%w: expected ',' or ']'", errTOMLSyntax)
		}
	}
}

func (parser *tomlParser) parseInlineTable() (map[string]any, error) {
	parser.pos++ // '{'
	table := map[string]any{}

	for {
		parser.skipHorizSpace()

		if parser.eof() {
			return nil, fmt.Errorf("%w: unterminated inline table", errTOMLSyntax)
		}

		if parser.peek() == '}' {
			parser.pos++

			return table, nil
		}

		err := parser.parseInlineEntry(table)
		if err != nil {
			return nil, err
		}

		parser.skipHorizSpace()

		if !parser.eof() && parser.peek() == ',' {
			parser.pos++

			continue
		}

		if parser.eof() || parser.peek() != '}' {
			return nil, fmt.Errorf("%w: expected ',' or '}'", errTOMLSyntax)
		}
	}
}

func (parser *tomlParser) parseInlineEntry(table map[string]any) error {
	parts, err := parser.parseKeyPath()
	if err != nil {
		return err
	}

	parser.skipHorizSpace()

	if parser.eof() || parser.peek() != '=' {
		return fmt.Errorf("%w: expected '=' in inline table", errTOMLSyntax)
	}

	parser.pos++
	parser.skipHorizSpace()

	val, err := parser.parseValue()
	if err != nil {
		return err
	}

	parent, err := ensureTable(table, parts[:len(parts)-1])
	if err != nil {
		return err
	}

	parent[parts[len(parts)-1]] = val

	return nil
}

func (parser *tomlParser) parseScalar() (any, error) {
	start := parser.pos

	for !parser.eof() {
		char := parser.peek()
		if unicode.IsSpace(rune(char)) || char == '#' || char == ',' || char == ']' || char == '}' {
			break
		}

		parser.pos++
	}

	token := parser.src[start:parser.pos]
	if token == "" {
		return nil, fmt.Errorf("%w: empty value", errTOMLSyntax)
	}

	switch token {
	case "true":
		return true, nil
	case "false":
		return false, nil
	}

	cleaned := strings.ReplaceAll(token, "_", "")

	num, err := strconv.ParseInt(cleaned, 10, 64)
	if err == nil {
		return num, nil
	}

	flt, err := strconv.ParseFloat(cleaned, 64)
	if err == nil {
		return flt, nil
	}

	return nil, fmt.Errorf("%w: invalid value %q", errTOMLSyntax, token)
}
