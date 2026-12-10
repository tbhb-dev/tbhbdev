// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package attribute_test

import (
	"context"
	"errors"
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
	mark   = "<!-- tbhbdev-issue-id:r1 -->"
)

// fake answers all three ports. A fail of "identity", "trailers" or "journal"
// makes that port return errPort.
type fake struct {
	fail       string
	posting    attribute.Trailer
	marker     doc.Marker
	live       []attribute.Trailer
	hasPosting bool
}

func (fk fake) Posting(context.Context) (attribute.Trailer, bool, error) {
	return fk.posting, fk.hasPosting, fk.failure("identity")
}

func (fk fake) Live(context.Context) ([]attribute.Trailer, error) {
	return fk.live, fk.failure("trailers")
}

func (fk fake) Receipt(context.Context) (doc.Marker, error) {
	return fk.marker, fk.failure("journal")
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
		marker:     doc.Marker{Kind: "", ID: ""},
		hasPosting: false,
	}
	if set != nil {
		set(&world)
	}

	ports := attribute.Ports{Identity: world, Trailers: world, Journal: world}

	got, err := attribute.Apply(t.Context(), doc.Parse([]byte(body), doc.Markdown), ports)
	if err != nil {
		return "", err //nolint:wrapcheck // the test compares the stage's own error
	}

	return string(got.Render()), nil
}

func live(lines ...attribute.Trailer) func(*fake) {
	return func(world *fake) { world.live = lines }
}

func agent(world *fake) { world.posting, world.hasPosting = trailer("Assisted-by", poster), true }

func receipt(world *fake) {
	world.marker = doc.Marker{Kind: "issue-id", ID: "r1"}
}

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
			nil, all(agent, live(trailer(gen, poster))),
			"posting agent already live is not repeated", plain,
			plain + "\nGenerated-by: " + poster + "\n",
		},
		{
			nil, all(receipt, live(trailer(gen, build))),
			"marker goes before the trailers", plain,
			plain + "\n" + mark + "\n\nGenerated-by: " + build + "\n",
		},
		{
			nil, receipt, "marker already in the body is kept once", plain + "\n" + mark + "\n",
			plain + "\n" + mark + "\n",
		},
		{
			nil, live(trailer(gen, build)), "crlf bodies keep their endings", "# T\r\n\r\ntext\r\n",
			"# T\r\n\r\ntext\r\n\r\nGenerated-by: " + build + "\r\n",
		},
		{
			attribute.ErrDraftTrailer, nil, "draft generated trailer",
			plain + "\nGenerated-by: " + build + "\n", "",
		},
		{
			attribute.ErrDraftTrailer, nil, "draft opened-by in any case",
			plain + "\nopened-by: " + build + "\n", "",
		},
		{
			attribute.ErrDraftTrailer, live(trailer(gen, build)), "draft trailer is refused beside live ones",
			"# T\n\nAssisted-by: " + review + "\n", "",
		},
		{errPort, failing("identity"), "identity failure", plain, ""},
		{errPort, failing("trailers"), "trailer source failure", plain, ""},
		{errPort, failing("journal"), "journal failure", plain, ""},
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
