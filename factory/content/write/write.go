// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package write runs the prepare step and the stages of a content write:
// schema, rules, attribute, lint, scan, and seal. Only this package builds a
// Sealed payload, so a transport sends nothing that did not pass the stages
// first. A Sender then sends the payload and appends the audit line.
package write

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"strings"
	"time"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/edit"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
)

// Error codes of the content domain that this package sets.
const (
	CodeInvalid = "content.invalid"
	CodeProse   = "content.prose"
	CodeSecret  = "content.secret"
	CodeTool    = "content.tool"
	CodeStale   = "content.stale"
)

// Error is a refused or failed write. Findings name rules and lines, never
// the text that was checked.
type Error struct {
	Cause    error
	Stage    string
	Code     string
	Findings []Finding
}

// Finding is one rule that a check reported, with its line.
type Finding struct {
	Rule string
	Line int
}

func (e *Error) Error() string {
	return fmt.Sprintf("write: %s refused at %s (%d findings): %v", e.Code, e.Stage, len(e.Findings), e.Cause)
}

func (e *Error) Unwrap() error { return e.Cause }

// Stages that name an Error, in the order they run.
const (
	StagePrepare   = "prepare"
	StageSchema    = "schema"
	StageRules     = "rules"
	StageAttribute = "attribute"
	StageLint      = "lint"
	StageScan      = "scan"
	StageWrite     = "write"
	StageAudit     = "audit"
)

// ErrMoved is the cause of a CodeStale refusal.
var ErrMoved = errors.New("write: the live target is not the one the caller expected")

func refuse(stage, code string, findings []Finding, cause error) *Error {
	return &Error{Stage: stage, Code: code, Findings: findings, Cause: cause}
}

// Op is what a write does to its target.
type Op int

const (
	// Create makes a target that does not exist.
	Create Op = iota
	// Update changes a target that exists.
	Update
)

// Target is what a transport knows about a reference before the write.
type Target struct {
	// Current is the live document, or nil when the target does not exist.
	Current    *doc.Document
	Version    int64
	Snapshot   [32]byte
	Visibility ref.Visibility
	Exists     bool
}

// Expect is the caller's precondition. The zero Expect checks nothing.
type Expect struct {
	// Version is an issue's integer version. Nil means no check, and 0 is a
	// real expected version.
	Version *int64
	// Digest is a saved Snapshot. The zero digest means no check.
	Digest [32]byte
}

// ApplyOptions are the caller's choices for one write.
type ApplyOptions struct {
	// IssueType names the GitHub issue type a created issue gets, such as Decision or Request. Empty
	// leaves the type unset. A pull request, an edit and a comment ignore it.
	IssueType string
	Expect    Expect
	// LockHeld says the caller of a local write already holds the store's lock.
	LockHeld bool
}

// Sealed is the payload a transport sends. Only this package builds one.
type Sealed struct {
	body   []byte
	ref    ref.Ref
	digest [32]byte
	seen   [32]byte
	op     Op
}

// Seen returns the snapshot of the live target that the payload was built against.
func (s Sealed) Seen() [32]byte { return s.seen }

// Title returns the text of the body's first level-1 heading, or "" when it has none.
func (s Sealed) Title() string {
	for _, section := range doc.Parse(s.body, doc.Markdown).Sections() {
		if section.Level() == 1 {
			return section.Title()
		}
	}

	return ""
}

// Ref returns the target the payload is for.
func (s Sealed) Ref() ref.Ref { return s.ref }

// Op returns what the payload does.
func (s Sealed) Op() Op { return s.op }

// Digest returns the sha256 of the body.
func (s Sealed) Digest() [32]byte { return s.digest }

// Body returns a copy of the body.
func (s Sealed) Body() []byte { return bytes.Clone(s.body) }

// Transport reads the target.
type Transport interface {
	Target(ctx context.Context, r ref.Ref) (Target, error)
}

// Schema checks a document against the schema of its kind. The stage skips a
// kind without one.
type Schema interface {
	Check(ctx context.Context, k kind.Kind, d *doc.Document) error
}

// Linter runs the prose linters of a profile on rendered bytes.
type Linter interface {
	Lint(ctx context.Context, profile kind.LintProfile, text []byte) ([]Finding, error)
}

// Scanner looks for secrets and private references in the bytes to send.
type Scanner interface {
	Scan(ctx context.Context, text []byte, visibility ref.Visibility) ([]Finding, error)
}

// Writer holds the ports of the pipeline.
type Writer struct {
	Kinds     *kind.Registry
	Transport Transport
	Schema    Schema
	Linter    Linter
	Scanner   Scanner
	Attribute attribute.Ports
}

// Apply runs the patch through every stage. A refusal returns an *Error and
// nothing after its stage runs.
func (w Writer) Apply(ctx context.Context, target ref.Ref, patch edit.Patch, options ApplyOptions) (Sealed, error) {
	spec, err := w.Kinds.ForRef(target)
	if err != nil {
		return Sealed{}, refuse(StagePrepare, CodeInvalid, nil, err)
	}

	live, err := w.Transport.Target(ctx, target)
	if err != nil {
		return Sealed{}, toolError(StagePrepare, err)
	}

	err = stale(live, options.Expect)
	if err != nil {
		return Sealed{}, err
	}

	operation, base := Update, live.Current
	if !live.Exists {
		operation, base = Create, doc.Parse([]byte{}, doc.Markdown)
	}

	draft, err := edit.Apply(base, patch)
	if err != nil {
		return Sealed{}, refuse(StagePrepare, CodeInvalid, nil, err)
	}

	final, err := w.check(ctx, target, spec, draft, live.Visibility)
	if err != nil {
		return Sealed{}, err
	}

	body := final.Render()
	sealed := Sealed{ref: target, op: operation, body: body, digest: sha256.Sum256(body), seen: live.Snapshot}

	return sealed, nil
}

// Courier sends a sealed payload to its target and returns the number the
// target has after the write: the number GitHub assigned to a created issue, or
// the number of the updated one.
type Courier interface {
	Write(ctx context.Context, s Sealed, o ApplyOptions) (int, error)
}

// Audit records one sent write.
type Audit interface {
	Append(ctx context.Context, e Entry) error
}

// Entry is one audit line. It names the write and its digest, never the body.
type Entry struct {
	Time   time.Time `json:"time"`
	Verb   string    `json:"verb"`
	Repo   string    `json:"repo"`
	Kind   string    `json:"kind"`
	Digest string    `json:"digest"`
	Number int       `json:"number"`
}

// LineSink appends each entry to Out as one JSON line, stamped by Now.
type LineSink struct {
	Out io.Writer
	Now func() time.Time
}

// Append writes e with the time Now reports.
func (l LineSink) Append(_ context.Context, e Entry) error {
	e.Time = l.Now()

	line, err := json.Marshal(e)
	if err != nil {
		return fmt.Errorf("write: encode the audit line: %w", err)
	}

	_, err = l.Out.Write(append(line, '\n'))
	if err != nil {
		return fmt.Errorf("write: append the audit line: %w", err)
	}

	return nil
}

// Sender runs the stages, sends the sealed payload, and audits the send. A
// dry run stops after the seal.
type Sender struct {
	Writer    Writer
	Transport Courier
	Audit     Audit
	DryRun    bool
}

// Send applies the patch and, unless DryRun is set, sends the sealed payload
// and appends one audit line. It returns the sealed payload either way. A
// failed send appends nothing.
func (s Sender) Send(ctx context.Context, target ref.Ref, patch edit.Patch, options ApplyOptions) (Sealed, error) {
	sealed, err := s.Writer.Apply(ctx, target, patch, options)
	if err != nil || s.DryRun {
		return sealed, err
	}

	number, err := s.Transport.Write(ctx, sealed, options)
	if err != nil {
		return sealed, toolError(StageWrite, err)
	}

	if number == 0 {
		number = target.Number
	}

	verb := "update"
	if sealed.op == Create {
		verb = "create"
	}

	err = s.Audit.Append(ctx, Entry{
		Time:   time.Time{},
		Verb:   verb,
		Repo:   strings.Join([]string{target.Repo.Owner, target.Repo.Name}, "/"),
		Kind:   string(target.Kind),
		Digest: hex.EncodeToString(sealed.digest[:]),
		Number: number,
	})
	if err != nil {
		return sealed, toolError(StageAudit, err)
	}

	return sealed, nil
}

// check runs stages 1 to 5 and returns the document to send.
func (w Writer) check(
	ctx context.Context, target ref.Ref, spec kind.Kind, draft *doc.Document, visibility ref.Visibility,
) (*doc.Document, error) {
	if len(spec.Schema) > 0 {
		err := w.Schema.Check(ctx, spec, draft)
		if err != nil {
			return nil, refuse(StageSchema, CodeInvalid, nil, err)
		}
	}

	var rules []Finding

	for _, f := range spec.Validate(kind.Subject{Ref: target, Document: draft, Selection: kind.Selection{Titles: nil}}) {
		if f.Severity == kind.Error {
			rules = append(rules, Finding{Rule: f.Message, Line: 0})
		}
	}

	if len(rules) > 0 {
		return nil, refuse(StageRules, CodeInvalid, rules, nil)
	}

	final, err := attribute.Apply(ctx, draft, w.Attribute)
	if errors.Is(err, attribute.ErrDraftTrailer) {
		return nil, refuse(StageAttribute, CodeInvalid, nil, err)
	} else if err != nil {
		return nil, toolError(StageAttribute, err)
	}

	// Lint reads the draft, before the trailer block the attribute stage added.
	prose, err := w.Linter.Lint(ctx, spec.Lint, draft.Render())
	if err != nil {
		return nil, toolError(StageLint, err)
	} else if len(prose) > 0 {
		return nil, refuse(StageLint, CodeProse, prose, nil)
	}

	secrets, err := w.Scanner.Scan(ctx, final.Render(), visibility)
	if err != nil {
		return nil, toolError(StageScan, err)
	} else if len(secrets) > 0 {
		return nil, refuse(StageScan, CodeSecret, secrets, nil)
	}

	return final, nil
}

// stale refuses when the caller's Expect no longer matches the target.
func stale(live Target, expect Expect) error {
	switch {
	case expect.Version != nil && *expect.Version != live.Version:
		return refuse(StagePrepare, CodeStale, nil,
			fmt.Errorf("%w: version %d, expected %d", ErrMoved, live.Version, *expect.Version))
	case expect.Digest != [32]byte{} && expect.Digest != live.Snapshot:
		return refuse(StagePrepare, CodeStale, nil, ErrMoved)
	}

	return nil
}

// toolError keeps an *Error a port returned, such as an auth refusal, and
// otherwise reports a tool failure at stage.
func toolError(stage string, err error) error {
	if existing, ok := errors.AsType[*Error](err); ok {
		return existing
	}

	return refuse(stage, CodeTool, nil, err)
}
