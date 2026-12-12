// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package attribute_test

import (
	"context"
	"errors"
	"fmt"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
)

var errPort = errors.New("port failed")

const (
	build  = "LLM harness=claude;model=opus;part=build"
	review = "LLM harness=codex;model=gpt;part=review"
	poster = "LLM harness=claude;model=sonnet"
	plain  = "# T\n\ntext\n"
	record = "```json tbhbdev-record\n{\"version\": 1, \"values\": {\"status\": \"saved\"}}\n```\n"

	withRecord = plain + "\n" + record
)

// fake answers both ports. A fail of "identity" or "trailers"
// makes that port return errPort.
type fake struct {
	fail       string
	posting    attribute.Trailer
	live       []attribute.Trailer
	hasPosting bool
}

func (fk fake) Posting(context.Context) (attribute.Trailer, bool, error) {
	return fk.posting, fk.hasPosting, fk.failure("identity")
}

func (fk fake) Live(context.Context) ([]attribute.Trailer, error) {
	return fk.live, fk.failure("trailers")
}

func (fk fake) failure(port string) error {
	if fk.fail == port {
		return errPort
	}

	return nil
}

func trailer(key, value string) attribute.Trailer { return attribute.Trailer{Key: key, Value: value} }

func run(t *testing.T, body string, set func(*fake)) (string, error) {
	t.Helper()

	world := fake{
		live:       nil,
		fail:       "",
		posting:    trailer("", ""),
		hasPosting: false,
	}
	if set != nil {
		set(&world)
	}

	ports := attribute.Ports{Identity: world, Trailers: world}

	got, err := attribute.Apply(t.Context(), doc.Parse([]byte(body), doc.Markdown), ports)
	if err != nil {
		return "", fmt.Errorf("apply: %w", err)
	}

	return string(got.Render()), nil
}

func live(lines ...attribute.Trailer) func(*fake) {
	return func(world *fake) { world.live = lines }
}

func agent(world *fake) { world.posting, world.hasPosting = trailer("Assisted-by", poster), true }

func all(steps ...func(*fake)) func(*fake) {
	return func(world *fake) {
		for _, step := range steps {
			step(world)
		}
	}
}

func failing(port string) func(*fake) { return func(world *fake) { world.fail = port } }

func TestApply(t *testing.T) {
	t.Parallel()

	gen, asst := "Generated-by", "Assisted-by"

	tests := []struct {
		wantErr error
		set     func(*fake)
		name    string
		body    string
		want    string
	}{
		{nil, nil, "no trailers leaves the body", plain, plain},
		{
			nil, live(trailer(gen, build)), "live trailers become the final paragraph", plain,
			plain + "\nGenerated-by: " + build + "\n",
		},
		{
			nil, all(agent, live(trailer(gen, build))),
			"posting agent is added as assisted", plain,
			plain + "\nGenerated-by: " + build + "\nAssisted-by: " + poster + "\n",
		},
		{
			nil, live(trailer(asst, review), trailer(asst, build), trailer(gen, build)),
			"generated wins and goes first", plain,
			plain + "\nGenerated-by: " + build + "\nAssisted-by: " + review + "\n",
		},
		{
			nil, live(trailer(gen, build), trailer("Opened-by", build)),
			"opened-by goes first and keeps a value that generated-by uses", plain,
			plain + "\nOpened-by: " + build + "\nGenerated-by: " + build + "\n",
		},
		{
			nil, live(trailer(gen, build)), "trailers go before a final record block", withRecord,
			plain + "\nGenerated-by: " + build + "\n\n" + record,
		},
		{
			nil, live(trailer(gen, build)), "trailers go before a record block that is alone", record,
			"Generated-by: " + build + "\n\n" + record,
		},
		{
			attribute.ErrDraftTrailer, nil, "draft generated trailer",
			plain + "\nGenerated-by: " + build + "\n", "",
		},
		{
			attribute.ErrDraftTrailer, live(trailer(gen, build)), "draft trailer is refused beside live ones",
			"# T\n\nAssisted-by: " + review + "\n", "",
		},
		{errPort, failing("identity"), "identity failure", plain, ""},
		{errPort, failing("trailers"), "trailer source failure", plain, ""},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			got, err := run(t, test.body, test.set)
			if !errors.Is(err, test.wantErr) {
				t.Fatalf("Apply error = %v, want %v", err, test.wantErr)
			}

			if got != test.want {
				t.Errorf("Apply = %q, want %q", got, test.want)
			}
		})
	}
}
