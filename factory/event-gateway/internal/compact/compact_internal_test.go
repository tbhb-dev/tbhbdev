// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package compact

import (
	"bytes"
	"encoding/json"
	"errors"
	"flag"
	"io/fs"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"testing"
)

//nolint:gochecknoglobals // a test flag can only be a package-level variable
var update = flag.Bool("update", false, "rewrite the golden files from the output")

const (
	goldenSuffix = ".golden.json"
	testdataDir  = "testdata"

	eventPing = "ping"
	nullJSON  = "null"
	keepOne   = `{"keep":1}`
)

// A payload and the compact form it should have.
type testCase struct{ name, payload, want string }

// eventCase adds the event name to a case.
// compactOf is Payload for a GitHub event, as text.
func compactOf(t *testing.T, event, payload string) string {
	t.Helper()

	got, err := Payload(githubProvider, event, json.RawMessage(payload))
	if err != nil {
		t.Fatal(err)
	}

	return string(got)
}

// Compares the compact form of each payload, as the event, to the wanted one.
func checkCases(t *testing.T, event string, tests []testCase) {
	t.Helper()

	for _, test := range tests {
		got := compactOf(t, event, test.payload)
		if got != test.want {
			t.Errorf("%s:\ngot  %s\nwant %s", test.name, got, test.want)
		}
	}
}

// checkEvents runs cases that each name an event.
// fixture is one input file and where its expected output is.
type fixture struct {
	name     string
	provider string
	event    string
	input    string
	golden   string
}

// fixtures finds the inputs under `testdata`. The path of an input is
// <event>/<name>.json for GitHub, or <event>/<provider>/<name>.json.
func fixtures(t *testing.T) []fixture {
	t.Helper()

	var found []fixture

	err := filepath.WalkDir(testdataDir, func(path string, entry fs.DirEntry, err error) error {
		if err != nil || entry.IsDir() || filepath.Ext(path) != ".json" || strings.HasSuffix(path, goldenSuffix) {
			return err
		}

		parts := strings.Split(filepath.ToSlash(strings.TrimPrefix(path, testdataDir+string(filepath.Separator))), "/")
		provider := githubProvider

		if len(parts) == 3 {
			provider = parts[1]
		}

		found = append(found, fixture{
			name:     strings.Join(parts, "/"),
			provider: provider,
			event:    parts[0],
			input:    path,
			golden:   strings.TrimSuffix(path, ".json") + goldenSuffix,
		})

		return nil
	})
	if err != nil {
		t.Fatal(err)
	}

	if len(found) == 0 {
		t.Fatal("no fixtures")
	}

	return found
}

func readFile(t *testing.T, path string) []byte {
	t.Helper()

	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}

	return data
}

// squeeze removes the whitespace between the tokens of JSON text.
func squeeze(t *testing.T, data []byte) string {
	t.Helper()

	var out bytes.Buffer

	err := json.Compact(&out, data)
	if err != nil {
		t.Fatalf("%v in %s", err, data)
	}

	return out.String()
}

// writeGolden stores `got` as indented JSON in the golden file at `path`.
func writeGolden(t *testing.T, path string, got []byte) {
	t.Helper()

	var pretty bytes.Buffer

	err := json.Indent(&pretty, got, "", "  ")
	if err != nil {
		t.Fatal(err)
	}

	pretty.WriteByte('\n')

	err = os.WriteFile(path, pretty.Bytes(), 0o600)
	if err != nil {
		t.Fatal(err)
	}
}

func TestGolden(t *testing.T) {
	t.Parallel()

	for _, fix := range fixtures(t) {
		t.Run(fix.name, func(t *testing.T) {
			t.Parallel()

			got, err := Payload(fix.provider, fix.event, readFile(t, fix.input))
			if err != nil {
				t.Fatal(err)
			}

			if *update {
				writeGolden(t, fix.golden, got)

				return
			}

			want := squeeze(t, readFile(t, fix.golden))
			if string(got) != want {
				t.Errorf("output differs from %s; run the test with -update to see the change\ngot:  %s\nwant: %s",
					fix.golden, got, want)
			}
		})
	}
}

// TestSize logs how much each fixture shrinks. The input is measured without
// its whitespace, as a webhook delivers it.
func TestInvalidJSON(t *testing.T) {
	t.Parallel()

	for _, payload := range []string{"", "{", `{"a":}`, `{"a":1} {"b":2}`, "nope", `{"a":1,}`} {
		got, err := Payload(githubProvider, eventPush, json.RawMessage(payload))
		if !errors.Is(err, ErrInvalidPayload) || got != nil {
			t.Errorf("Payload(%q) = %s, %v", payload, got, err)
		}
	}
}

// TestParserEndsOnBadInput feeds the parser what Payload never lets through. A
// broken token must end the loops instead of repeating them forever.
// bigArray is a body whose "unused" array has `count` zeros. The reproducer in
// the review of #22 is one of 524,288, sent as a push.
func bigArray(count int) json.RawMessage {
	return json.RawMessage(`{"unused":[` + strings.Repeat("0,", count-1) + `0]}`)
}

// TestHostilePayloadFailsFast feeds the 1 MiB reproducer: half a million
// values of two bytes each, which take about 250 MB to parse. Payload must
// return ErrTooComplex after `maxNodes` values and take no more memory. The
// test runs alone, so that no other test allocates while it counts.
//
//nolint:paralleltest // AllocsPerRun and MemStats count the whole process
func TestHostilePayloadFailsFast(t *testing.T) {
	// Check the stop condition before allocating the large reproducer.
	exhausted := &parser{dec: nil, limit: 0, budget: 0, nodes: 0, over: true}
	if exhausted.more() {
		t.Fatal("the parser continued after exhausting its budget")
	}

	payload := bigArray(524_288)
	if len(payload) != 1_048_588 {
		t.Fatalf("the reproducer has %d bytes", len(payload))
	}

	got, err := Payload(githubProvider, eventPush, payload)
	if !errors.Is(err, ErrTooComplex) || got != nil {
		t.Fatalf("Payload = %.40s, %v; want ErrTooComplex", got, err)
	}

	// Reading every value would take over 524,288 allocations.
	allocs := testing.AllocsPerRun(1, func() {
		_, _ = Payload(githubProvider, eventPush, payload) //nolint:errcheck // the error is checked above
	})
	if allocs > 2*maxNodes {
		t.Errorf("%.0f allocations, want at most %d", allocs, 2*maxNodes)
	}

	// The bytes allocated are bounded by `maxNodes`, not by the input: a
	// payload four times as large costs the same.
	const ceiling = 128 << 20

	for _, count := range []int{524_288, 4 * 524_288} {
		var before, after runtime.MemStats

		runtime.ReadMemStats(&before)

		_, _ = Payload(githubProvider, eventPush, bigArray(count)) //nolint:errcheck // an error is the point

		runtime.ReadMemStats(&after)

		if used := after.TotalAlloc - before.TotalAlloc; used > ceiling {
			t.Errorf("%d values allocated %d bytes, want at most %d", count, used, ceiling)
		}
	}
}

// TestPayloadAtTheLimit checks the count at the boundary: the array and its
// items are values too.
func TestPayloadAtTheLimit(t *testing.T) {
	t.Parallel()

	// The limit is written out so that a change to the constant fails the test.
	const limit = 200_000

	atLimit := bigArray(limit - 2) // the object, the array and the items

	got, err := Payload(githubProvider, eventPing, atLimit)
	if err != nil || len(got) != len(atLimit) {
		t.Errorf("at the limit: %d bytes, %v", len(got), err)
	}

	_, err = Payload(githubProvider, eventPing, bigArray(limit-1))
	if !errors.Is(err, ErrTooComplex) {
		t.Errorf("one over the limit: %v", err)
	}
}

// TestGitIdentitiesOfAPush calls simplify to see the five paths that skip the
// user reduction, since the keep-list of a push drops three of them after.
func TestGitIdentitiesOfAPush(t *testing.T) {
	t.Parallel()

	identity := `{"name":"n","email":"e","username":"u"}`
	payload := `{"pusher":` + identity + `,"sender":` + identity + `,` +
		`"head_commit":{"author":` + identity + `,"committer":` + identity + `,"owner":` + identity + `},` +
		`"commits":[{"author":` + identity + `,"committer":` + identity + `,"user":` + identity + `}]}`

	dec := json.NewDecoder(strings.NewReader(payload))
	dec.UseNumber()

	tree := (&parser{dec: dec, limit: len(payload), budget: maxNodes, nodes: 0, over: false}).parse()
	got := string(render(simplify(tree, "", "", pushIdentities)))
	want := `{"pusher":` + identity + `,"sender":{},` +
		`"head_commit":{"author":` + identity + `,"committer":` + identity + `,"owner":{}},` +
		`"commits":[{"author":` + identity + `,"committer":` + identity + `,"user":{}}]}`

	if got != want {
		t.Errorf("got  %s\nwant %s", got, want)
	}
}

func TestPayloadIsNotAnObject(t *testing.T) {
	t.Parallel()

	checkCases(t, eventPing, []testCase{
		{"number", `-1.5e3`, `-1.5e3`},
		{"null value", nullJSON, nullJSON},
		{"string", `"text"`, `"text"`},
		{"array of objects", `[{"url":"u","a":1}]`, `[{"a":1}]`},
	})
}

func TestKeepsKeyOrderAndNumbers(t *testing.T) {
	t.Parallel()

	payload := `{"z":1,"a":[3,2,1],"m":{"y":1.0,"b":12345678901234567890,"a":1e2},"action":"x"}`
	if got := compactOf(t, eventPing, payload); got != payload {
		t.Errorf("got %s, want %s", got, payload)
	}
}

func TestDroppedKeys(t *testing.T) {
	t.Parallel()

	checkCases(t, eventPing, []testCase{
		{"bare link key", `{"url":"u","keep":1}`, keepOne},
		{"ends in _url", `{"avatar_url":"u","x_url":"u","_url":"u","keep":1}`, keepOne},
		{"html_url stays", `{"html_url":"h","comments_url":"c"}`, `{"html_url":"h"}`},
		{"compare stays", `{"compare":"c","compare_url":"c"}`, `{"compare":"c"}`},
		{
			"a key that merely contains the letters",
			`{"urls":1,"url_x":2,"curl":3,"https_url_x":4}`,
			`{"urls":1,"url_x":2,"curl":3,"https_url_x":4}`,
		},
		{
			"the named keys",
			`{"node_id":1,"gravatar_id":1,"_links":1,"performed_via_github_app":1,` +
				`"reactions":1,"author_association":1,"keep":2}`,
			`{"keep":2}`,
		},
		{"deep", `{"a":[{"b":{"url":1,"node_id":2,"c":3}}]}`, `{"a":[{"b":{"c":3}}]}`},
		{"not recursive into dropped", `{"_links":{"self":{"href":"h"}},"keep":1}`, keepOne},
	})
}

func TestReductions(t *testing.T) {
	t.Parallel()

	user := `{"login":"user-1","id":1,"type":"User","site_admin":false,"html_url":"h"}`
	want := `{"login":"user-1","type":"User"}`

	checkCases(t, eventPing, []testCase{
		{"sender", `{"sender":` + user + `}`, `{"sender":` + want + `}`},
		{"user", `{"user":` + user + `}`, `{"user":` + want + `}`},
		{"pusher with a login", `{"pusher":` + user + `}`, `{"pusher":` + want + `}`},
		{"owner", `{"owner":` + user + `}`, `{"owner":` + want + `}`},
		{"author", `{"author":` + user + `}`, `{"author":` + want + `}`},
		{"committer", `{"committer":` + user + `}`, `{"committer":` + want + `}`},
		{
			"requested reviewers",
			`{"requested_reviewers":[` + user + `,` + user + `]}`,
			`{"requested_reviewers":[` + want + `,` + want + `]}`,
		},
		{"deep", `{"a":{"user":` + user + `}}`, `{"a":{"user":` + want + `}}`},
		{"login without a type", `{"user":{"login":"l","id":1}}`, `{"user":{"login":"l"}}`},
		{
			"a user without a login keeps its type",
			`{"sender":{"type":"User","email":"example@example.com","id":1}}`,
			`{"sender":{"type":"User"}}`,
		},
		{
			"user, owner and reviewers without a login",
			`{"user":{"type":"Bot","id":1},"owner":{"id":2,"type":"Organization"},` +
				`"requested_reviewers":[{"type":"User","id":3},{"id":4}]}`,
			`{"user":{"type":"Bot"},"owner":{"type":"Organization"},"requested_reviewers":[{"type":"User"},{}]}`,
		},
		{
			"a name and an email are no user outside a push",
			`{"pusher":{"name":"n","email":"e"},"author":{"name":"n","username":"u"},"committer":{"email":"e"}}`,
			`{"pusher":{},"author":{},"committer":{}}`,
		},
		{
			"user key with other values",
			`{"user":null,"owner":"o","author":[1]}`,
			`{"user":null,"owner":"o","author":[1]}`,
		},
		{"other keys keep a login", `{"assignee":` + user + `}`, `{"assignee":` + user + `}`},
		{
			"repository",
			`{"repository":{"id":1,"full_name":"o/r","private":true,"owner":` + user +
				`,"default_branch":"main","name":"r"}}`,
			`{"repository":{"full_name":"o/r","private":true,"default_branch":"main"}}`,
		},
		{"repository that is not an object", `{"repository":"o/r"}`, `{"repository":"o/r"}`},
		{
			"organization installation enterprise",
			`{"organization":{"id":1,"login":"o"},"installation":{"id":2,"node_id":"n"},` +
				`"enterprise":{"id":3,"slug":"s"}}`,
			`{"organization":{"id":1},"installation":{"id":2},"enterprise":{"id":3}}`,
		},
		{"reduced then dropped", `{"sender":{"login":"l","url":"u"}}`, `{"sender":{"login":"l"}}`},
	})
}

func TestStringCut(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name string
		in   string
		want string
	}{
		{"empty", "", ""},
		{"just under", strings.Repeat("a", maxString-1), strings.Repeat("a", maxString-1)},
		{"exactly the limit", strings.Repeat("a", maxString), strings.Repeat("a", maxString)},
		{"one over", strings.Repeat("a", maxString+1), strings.Repeat("a", maxString) + "…[1 bytes cut]"},
		{"far over", strings.Repeat("a", 10000), strings.Repeat("a", maxString) + "…[7952 bytes cut]"},
		// "é" takes two bytes. After 2047 one-byte characters it covers bytes
		// 2047 and 2048, which puts the limit inside it and moves the cut back.
		{
			"inside a character",
			strings.Repeat("a", maxString-1) + "é" + "bb",
			strings.Repeat("a", maxString-1) + "…[4 bytes cut]",
		},
		// "€" takes three bytes: the limit falls on its second byte.
		{
			"inside a three-byte character",
			strings.Repeat("a", maxString-1) + "€" + "b",
			strings.Repeat("a", maxString-1) + "…[4 bytes cut]",
		},
		// The limit falls on its third byte.
		{
			"inside at the third byte",
			strings.Repeat("a", maxString-2) + "€" + "b",
			strings.Repeat("a", maxString-2) + "…[4 bytes cut]",
		},
		{
			"on a character boundary",
			strings.Repeat("a", maxString-2) + "é" + "b",
			strings.Repeat("a", maxString-2) + "é…[1 bytes cut]",
		},
	}
	for _, test := range tests {
		if got := cut(test.in); got != test.want {
			t.Errorf("%s: got %q, want %q", test.name, got, test.want)
		}
	}
}

func TestStringCutInPayload(t *testing.T) {
	t.Parallel()

	long := strings.Repeat("x", maxString+5)
	payload := `{"body":"` + long + `","list":["` + long + `"],"nested":{"k":"` + long + `"},"short":"s"}`
	cutText := strings.Repeat("x", maxString) + "…[5 bytes cut]"
	want := `{"body":"` + cutText + `","list":["` + cutText + `"],"nested":{"k":"` + cutText + `"},"short":"s"}`

	if got := compactOf(t, eventPing, payload); got != want {
		t.Errorf("got %.200s", got)
	}

	// A key and a number are left whole.
	if got := compactOf(t, eventPing, `{"`+long+`":12345678}`); got != `{"`+long+`":12345678}` {
		t.Errorf("a key or a number changed: %.80s", got)
	}
}

func TestUnknownProviderGetsTheGenericRules(t *testing.T) {
	t.Parallel()

	payload := `{"url":"u","ref":"r","other":1,"sender":{"login":"l","id":2},` +
		`"pusher":{"name":"n","email":"e"},"head_commit":{"author":{"name":"n","username":"u"}}}`
	want := `{"ref":"r","other":1,"sender":{"login":"l"},"pusher":{},"head_commit":{"author":{}}}`

	for _, provider := range []string{"gitlab", "", "GitHub"} {
		got, err := Payload(provider, eventPush, json.RawMessage(payload))
		if err != nil || string(got) != want {
			t.Errorf("provider %q: got %s, %v", provider, got, err)
		}
	}
}
