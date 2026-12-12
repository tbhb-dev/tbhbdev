// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package issue

import (
	"errors"
	"fmt"
	"io/fs"
	"path"
	"strings"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
)

// ErrFaults reports that a check found at least one fault. The faults are on standard output.
var ErrFaults = errors.New("the store has faults")

const (
	statusReady = "Ready"
	nameCheck   = "check"
)

// record is one issue file in the store: <folder>/<name>.md with front matter keys issue_id, status
// and blocked_by.
type record struct {
	path, folder, id, status string
	blockedBy                []string
}

// isListPunctuation reports the characters that separate the IDs of a blocked_by list.
func isListPunctuation(char rune) bool { return strings.ContainsRune("[], ", char) }

// load reads every issue file one folder below the store root. It changes nothing.
func load(store fs.FS) ([]record, error) {
	paths, err := fs.Glob(store, "*/*.md")
	if err != nil {
		return nil, fmt.Errorf("list the store: %w", err)
	}

	records := make([]record, 0, len(paths))

	for _, name := range paths {
		raw, readErr := fs.ReadFile(store, name)
		if readErr != nil {
			return nil, fmt.Errorf("read %s: %w", name, readErr)
		}

		found := record{path: name, folder: path.Dir(name), id: "", status: "", blockedBy: nil}

		for line := range strings.Lines(string(doc.Parse(raw, doc.Markdown).FrontMatter())) {
			key, value, _ := strings.Cut(strings.TrimSpace(line), ":")
			value = strings.TrimSpace(value)

			switch key {
			case "issue_id":
				found.id = value
			case "status":
				found.status = value
			case "blocked_by":
				found.blockedBy = strings.FieldsFunc(value, isListPunctuation)
			}
		}

		records = append(records, found)
	}

	return records, nil
}

// checkCommand returns a command that prints one line per fault that fault reports and fails when
// it printed any.
func checkCommand(deps Deps, use, short string, fault func([]record) []string) *cobra.Command {
	cmd := new(cobra.Command)
	cmd.Use, cmd.Short, cmd.Args = use, short, cobra.NoArgs

	cmd.RunE = func(*cobra.Command, []string) error {
		records, err := load(deps.Store)
		if err != nil {
			return err
		}

		lines := fault(records)
		for _, line := range lines {
			_, err = fmt.Fprintln(deps.Stdout, line)
			if err != nil {
				return fmt.Errorf("print the faults: %w", err)
			}
		}

		if len(lines) > 0 {
			return fmt.Errorf("%w: %d found", ErrFaults, len(lines))
		}

		return nil
	}

	return cmd
}

func missingIDs(records []record) []string {
	var lines []string

	for _, item := range records {
		if item.id == "" {
			lines = append(lines, item.path+": no issue_id")
		}
	}

	return lines
}

func unreadyBlockers(records []record) []string {
	status := map[string]string{}
	for _, item := range records {
		status[item.id] = item.status
	}

	var lines []string

	for _, item := range records {
		if item.status != statusReady {
			continue
		}

		for _, blocker := range item.blockedBy {
			got, known := status[blocker]
			if !known {
				got = "missing"
			}

			if got != statusReady {
				lines = append(lines, fmt.Sprintf("%s: blocked by %s, which is %s", item.path, blocker, got))
			}
		}
	}

	return lines
}

func misfiled(records []record) []string {
	var lines []string

	for _, item := range records {
		if !strings.EqualFold(item.status, item.folder) {
			lines = append(
				lines,
				fmt.Sprintf("%s: status %s disagrees with folder %s", item.path, item.status, item.folder),
			)
		}
	}

	return lines
}

// group returns a command that only holds subcommands.
func group(use, short string, children ...*cobra.Command) *cobra.Command {
	cmd := new(cobra.Command)
	cmd.Use, cmd.Short = use, short
	cmd.AddCommand(children...)

	return cmd
}

// checkCommands returns the id, relation and status checks over deps.Store.
func checkCommands(deps Deps) []*cobra.Command {
	const relation = "Report each Ready issue blocked by an issue that is not Ready"

	return []*cobra.Command{
		group("id", "Check issue IDs",
			checkCommand(deps, nameCheck, "Report each issue with no ID", missingIDs)),
		group("relation", "Check issue relations",
			checkCommand(deps, nameCheck, relation, unreadyBlockers)),
		checkCommand(deps, nameCheck, "Report each issue whose status disagrees with its folder", misfiled),
	}
}
