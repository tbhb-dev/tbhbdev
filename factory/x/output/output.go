// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package output selects and writes result formats for factory Go commands.
package output

import (
	"encoding/json"
	"errors"
	"io"
	"slices"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/x/errs"
)

// Mode selects the representation of results and diagnostics.
type Mode string

const (
	Human Mode = "human"
	Plain Mode = "plain"
	JSON  Mode = "json"
)

// Streams holds the result and diagnostic destinations and the caller's terminal probes.
type Streams struct {
	Stdout    io.Writer
	Stderr    io.Writer
	StdinTTY  bool
	StdoutTTY bool
	StderrTTY bool
}

// Writer sends results to stdout and diagnostics and progress to stderr.
type Writer struct {
	streams     Streams
	Mode        Mode
	ColorStdout bool
	ColorStderr bool
	CanPrompt   bool
}

// Resolve selects output after flag parsing. Pass the modes selected by explicit
// flags and use JSON for a structured read's agent default or Plain for an
// acknowledgement. On invalid selections, the returned writer uses Plain.
func Resolve(explicit []Mode, agentDefault Mode, env map[string]string, streams Streams) (Writer, error) {
	writer := Writer{streams: streams, Mode: Plain}
	agent := env["AI_AGENT"] != "" || env["CLAUDECODE"] != ""
	selector := "output mode"
	mode := Plain

	switch {
	case len(explicit) > 0:
		mode = explicit[0]
		for _, choice := range explicit[1:] {
			if choice != mode {
				return writer, errors.New("conflicting output modes")
			}
		}
	case env["TBHBDEV_OUTPUT"] != "":
		mode = Mode(env["TBHBDEV_OUTPUT"])
		selector = "TBHBDEV_OUTPUT"
	case agent:
		mode = agentDefault
	case streams.StdoutTTY:
		mode = Human
	}

	if !slices.Contains([]Mode{Human, Plain, JSON}, mode) {
		return writer, errors.New(selector + " must be json, plain, or human")
	}
	writer.Mode = mode

	if mode == Human && !agent && env["TERM"] != "dumb" {
		color := env["NO_COLOR"] == ""
		writer.ColorStdout = color && streams.StdoutTTY
		writer.ColorStderr = color && streams.StderrTTY
		writer.CanPrompt = streams.StdinTTY && streams.StderrTTY
	}

	return writer, nil
}

// Result writes a text line or encodes a single JSON value on stdout.
func (w Writer) Result(text string, value any) error {
	if w.Mode == JSON {
		return json.NewEncoder(w.streams.Stdout).Encode(value)
	}

	return writeLine(w.streams.Stdout, text)
}

// Progress writes a static progress message on stderr.
func (w Writer) Progress(text string) error {
	return writeLine(w.streams.Stderr, text)
}

type diagnostic struct {
	Code      string         `json:"code"`
	Message   string         `json:"message"`
	Hint      string         `json:"hint"`
	ExitClass errs.ExitClass `json:"exit_class"`
}

// Diagnostic writes an unreported failure on stderr, masking supplied secrets.
func (w Writer) Diagnostic(err error, secrets ...string) error {
	if err == nil || errs.IsReported(err) {
		return nil
	}

	result := diagnostic{Code: "failure", ExitClass: errs.ExitCode(err)}
	if structured, ok := errors.AsType[*errs.Error](err); ok {
		err = structured
		result.Hint = errs.Redact(structured.Hint, secrets...)
		if structured.Code != "" {
			result.Code = structured.Code
		}
	}
	result.Message = errs.Redact(err.Error(), secrets...)

	if w.Mode == JSON {
		return json.NewEncoder(w.streams.Stderr).Encode(result)
	}

	text := result.Message
	if result.Hint != "" {
		text += "\n" + result.Hint
	}

	return writeLine(w.streams.Stderr, text)
}

func writeLine(stream io.Writer, text string) error {
	_, err := io.WriteString(stream, strings.TrimRight(text, "\n")+"\n")

	return err
}
