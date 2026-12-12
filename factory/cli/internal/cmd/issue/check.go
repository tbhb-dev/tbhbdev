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

const statusReady = "Ready"

// record is one issue file in the store: <folder>/<name>.md with front matter keys issue_id, status
// and blocked_by.
type record struct {
	path, folder, id, status string
	blockedBy                []string
}

// load reads every issue file one folder below the store root. It changes nothing.
func load(store fs.FS) ([]record, error) {
	paths, err := fs.Glob(store, "*/*.md")
	if err != nil {
		return nil, fmt.Errorf("list the store: %w", err)
	}

	records := make([]record, 0, len(paths))

	for _, name := range paths {
		raw, err := fs.ReadFile(store, name)
		if err != nil {
			return nil, fmt.Errorf("read %s: %w", name, err)
		}

		found := record{path: name, folder: path.Dir(name)}

		for line := range strings.Lines(string(doc.Parse(raw, doc.Markdown).FrontMatter())) {
			key, value, _ := strings.Cut(strings.TrimSpace(line), ":")
			value = strings.TrimSpace(value)

			switch key {
			case "issue_id":
				found.id = value
			case "status":
				found.status = value
			case "blocked_by":
				found.blockedBy = strings.FieldsFunc(value, func(r rune) bool { return strings.ContainsRune("[], ", r) })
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

	for _, r := range records {
		if r.id == "" {
			lines = append(lines, r.path+": no issue_id")
		}
	}

	return lines
}

func unreadyBlockers(records []record) []string {
	status := map[string]string{}
	for _, r := range records {
		status[r.id] = r.status
	}

	var lines []string

	for _, r := range records {
		if r.status != statusReady {
			continue
		}

		for _, id := range r.blockedBy {
			got, known := status[id]
			if !known {
				got = "missing"
			}

			if got != statusReady {
				lines = append(lines, fmt.Sprintf("%s: blocked by %s, which is %s", r.path, id, got))
			}
		}
	}

	return lines
}

func misfiled(records []record) []string {
	var lines []string

	for _, r := range records {
		if !strings.EqualFold(r.status, r.folder) {
			lines = append(lines, fmt.Sprintf("%s: status %s disagrees with folder %s", r.path, r.status, r.folder))
		}
	}

	return lines
}

// checkCommands returns the id, relation and status checks over deps.Store.
func checkCommands(deps Deps) []*cobra.Command {
	id := &cobra.Command{Use: "id", Short: "Check issue IDs"}
	id.AddCommand(checkCommand(deps, "check", "Report each issue with no ID", missingIDs))

	relation := &cobra.Command{Use: "relation", Short: "Check issue relations"}
	relation.AddCommand(checkCommand(deps, "check", "Report each Ready issue blocked by an issue that is not Ready", unreadyBlockers))

	return []*cobra.Command{id, relation, checkCommand(deps, "check", "Report each issue whose status disagrees with its folder", misfiled)}
}
