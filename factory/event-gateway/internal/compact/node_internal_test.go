// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package compact

import (
	"encoding/json"
	"strings"
	"testing"
)

func newTestParser(input string, budget int) *parser {
	dec := json.NewDecoder(strings.NewReader(input))
	dec.UseNumber()

	return &parser{dec: dec, limit: len(input), budget: budget, nodes: 0, over: false}
}

func TestParseAndRender(t *testing.T) {
	t.Parallel()

	for _, test := range []struct{ name, input, want string }{
		{
			"member order",
			`{ "z":1, "a":[3,2,1], "m":{"y":1.0,"b":12345678901234567890,"a":1e2}, "z":-0 }`,
			`{"z":1,"a":[3,2,1],"m":{"y":1.0,"b":12345678901234567890,"a":1e2},"z":-0}`,
		},
		{
			"string escaping",
			`{"a<b":"<b>R&D</b> \"quoted\" \\ \n é € \u0000 \u2028"}`,
			`{"a<b":"<b>R&D</b> \"quoted\" \\ \n é € \u0000 \u2028"}`,
		},
		{"root array", ` [ true, false, null, "a", {}, [] ] `, `[true,false,null,"a",{},[]]`},
		{"root string", ` "text" `, `"text"`},
		{"root number", " -1.5e3 ", "-1.5e3"},
		{"root null", " null ", "null"},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			read := newTestParser(test.input, len(test.input))
			if got := string(render(read.parse())); got != test.want {
				t.Errorf("render(parse(%q)) = %s, want %s", test.input, got, test.want)
			}

			if read.over {
				t.Error("parser exhausted its budget")
			}
		})
	}
}

func TestParserEndsOnBadInput(t *testing.T) {
	t.Parallel()

	for _, input := range []string{"", "{", "[", `{"a"`, `{"a":1`, `[1,`, `{"a":1,}`, `{"a":}`, "nope"} {
		read := newTestParser(input, len(input)+1)
		read.parse()

		if read.over {
			t.Errorf("parser exhausted its budget on %q", input)
		}
	}
}

func TestParserBudget(t *testing.T) {
	t.Parallel()

	const object = `{"a":[true,null],"b":"s"}`

	for _, test := range []struct {
		input  string
		budget int
		nodes  int
		over   bool
	}{
		{"1", 1, 1, false},
		{"1", 0, 1, true},
		{"[1,2]", 3, 3, false},
		{"[1,2,3,4]", 2, 3, true},
		{object, 5, 5, false},
		{object, 4, 5, true},
	} {
		read := newTestParser(test.input, test.budget)
		read.parse()

		if read.nodes != test.nodes || read.over != test.over {
			t.Errorf("%s with budget %d: got (%d, %t), want (%d, %t)",
				test.input, test.budget, read.nodes, read.over, test.nodes, test.over)
		}

		if read.more() {
			t.Errorf("parser kept reading %s after parsing with budget %d", test.input, test.budget)
		}
	}
}

func TestPick(t *testing.T) {
	t.Parallel()

	const input = `{"z":1,"other":2,"a":3,"z":4}`

	tree := newTestParser(input, len(input)).parse()

	if got, want := string(render(tree.pick("a", "missing", "z"))), `{"z":1,"a":3,"z":4}`; got != want {
		t.Errorf("pick = %s, want %s", got, want)
	}

	if got := string(render(tree.pick())); got != "{}" {
		t.Errorf("pick with no keys = %s, want {}", got)
	}

	const array = `[{"a":1}]`
	if got := string(render(newTestParser(array, len(array)).parse().pick("a"))); got != array {
		t.Errorf("pick on array = %s, want %s", got, array)
	}
}

func TestRewrite(t *testing.T) {
	t.Parallel()

	const input = `{"omit":1,"replace":2,"retain":3}`

	tree := newTestParser(input, len(input)).parse()
	rewritten := tree.rewrite(func(entry member) []member {
		switch entry.key {
		case "omit":
			return nil
		case "replace":
			return []member{{key: "first", val: entry.val}, {key: "second", val: stringNode("new")}}
		default:
			return []member{entry}
		}
	})

	if got, want := string(render(rewritten)), `{"first":2,"second":"new","retain":3}`; got != want {
		t.Errorf("rewrite = %s, want %s", got, want)
	}

	if got := string(render(tree)); got != input {
		t.Errorf("original tree = %s, want %s", got, input)
	}
}
