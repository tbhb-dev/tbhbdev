// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package ref identifies GitHub repositories and the objects they contain.
package ref

import (
	"errors"
	"html"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"
)

// Repo identifies a GitHub repository.
type Repo struct {
	Owner string
	Name  string
}

// Visibility describes whether a repository is publicly accessible.
type Visibility int

const (
	// Unknown means the repository's visibility has yet to be established.
	Unknown Visibility = iota
	// Public means anyone can access the repository.
	Public
	// Private means access to the repository is restricted.
	Private
)

// KindName names the object a reference identifies.
type KindName string

// Kinds of objects that ParseRef can identify.
const (
	Repository KindName = "repo"
	Issue      KindName = "issue"
	Pull       KindName = "pull"
	Run        KindName = "run"
	Commit     KindName = "commit"
	File       KindName = "file"
	// PullTitle selects a write that changes only a pull request's title.
	PullTitle KindName = "pull-title"
)

// Release names a release to create. ParseRef does not return it: a release has no
// address until it exists, so a Ref of this kind holds the tag in ID.
const Release KindName = "release"

// Ref identifies an object in a GitHub repository. Number holds an issue or
// pull request number, and ID holds an Actions run ID. Commit holds the
// revision for a commit or file, and Path holds a file's repository-relative path.
type Ref struct {
	Kind   KindName
	Repo   Repo
	ID     string
	Commit string
	Path   string
	Number int
}

// ErrInvalidRef indicates that an input does not identify a supported object.
var ErrInvalidRef = errors.New("invalid GitHub reference")

const (
	ownerPattern = `[A-Za-z0-9-]+`
	namePattern  = `[A-Za-z0-9_.-]+`
	positiveID   = `[1-9][0-9]*`
)

var (
	shortIssue = regexp.MustCompile(`^(?:issue:)?(` + ownerPattern + `/` + namePattern + `)#(` + positiveID + `)$`)
	githubPath = regexp.MustCompile(
		`^(` + ownerPattern + `)/(` + namePattern + `)` +
			`(?:/(?:(issues|pull)/(` + positiveID + `)|actions/runs/(` + positiveID + `)(?:/jobs/` + positiveID + `)?` +
			`|commit/([[:xdigit:]]+)|blob/([^/]+)/([^/].*?)))?/?$`,
	)
	// The boundary checks are separate because Go's regexp package has no lookaround.
	repoMention = regexp.MustCompile(
		`(?i)(?:https?://g[iİı]thub\.com/)?([a-zİı0-9-]+/[a-zİı0-9_.-]+)` +
			`(#[0-9]+|/(?:[iİı]ssues|pull|act[iİı]ons))`,
	)
	percentEscape = regexp.MustCompile(`%[[:xdigit:]]{2}`)
)

// ParseRef reads owner/repo, owner/repo#N (optionally prefixed with issue:), or
// an HTTP(S) GitHub URL for a repository, issue, pull request, Actions run,
// commit, or file. For a blob URL, the first segment after blob is the revision.
func ParseRef(input string) (Ref, error) {
	input = strings.TrimSpace(input)
	if match := shortIssue.FindStringSubmatch(input); match != nil {
		return parsePath(match[1] + "/issues/" + match[2])
	}

	if strings.Count(input, "/") == 1 {
		return parsePath(input)
	}

	address, err := url.Parse(input)
	if err != nil || (address.Scheme != "https" && address.Scheme != "http") ||
		!strings.EqualFold(address.Host, "github.com") || address.User != nil {
		return Ref{}, ErrInvalidRef
	}

	return parsePath(strings.TrimPrefix(address.EscapedPath(), "/"))
}

func parsePath(path string) (Ref, error) {
	parts := githubPath.FindStringSubmatch(path)
	if parts == nil {
		return Ref{}, ErrInvalidRef
	}

	var result Ref

	result.Kind = Repository
	result.Repo = Repo{Owner: parts[1], Name: parts[2]}

	switch {
	case parts[3] != "":
		number, err := strconv.Atoi(parts[4])
		if err != nil {
			return Ref{}, ErrInvalidRef
		}

		result.Kind, result.Number = Issue, number
		if parts[3] == "pull" {
			result.Kind = Pull
		}
	case parts[5] != "":
		result.Kind, result.ID = Run, parts[5]
	case parts[6] != "":
		result.Kind, result.Commit = Commit, parts[6]
	case parts[7] != "":
		result.Kind, result.Commit, result.Path = File, decodePercent(parts[7]), decodePercent(parts[8])
	}

	return result, nil
}

// Mentions finds issue short references and issues, pull, and actions paths in
// text after decoding HTML entities and percent escapes. It returns each
// spelling of a repository once, in order of first appearance.
func Mentions(text string) []Repo {
	text = decodePercent(html.UnescapeString(text))

	seen := make(map[Repo]bool)

	var repos []Repo

	for offset := 0; offset < len(text); {
		match := repoMention.FindStringSubmatchIndex(text[offset:])
		if match == nil {
			break
		}

		start, end := offset+match[0], offset+match[1]
		repoStart, repoEnd := offset+match[2], offset+match[3]
		before, _ := utf8.DecodeLastRuneInString(text[:start])
		after, _ := utf8.DecodeRuneInString(text[end:])

		// A rejected match can leave another reference starting after the hash.
		offset = repoEnd
		if isWord(before) || strings.ContainsRune("./-", before) || isWord(after) ||
			(text[repoEnd] == '/' && strings.ContainsRune(".-", after)) {
			continue
		}

		owner, name, _ := strings.Cut(text[repoStart:repoEnd], "/")
		repo := Repo{Owner: owner, Name: name}

		if !seen[repo] {
			seen[repo] = true
			repos = append(repos, repo)
		}

		offset = end
	}

	return repos
}

func isWord(r rune) bool {
	return unicode.IsLetter(r) || unicode.IsNumber(r) || r == '_'
}

func decodePercent(text string) string {
	return percentEscape.ReplaceAllStringFunc(text, func(escape string) string {
		const (
			base        = 16
			letterValue = 10
			lowercase   = 0x20
		)

		var value byte

		for i := 1; i < len(escape); i++ {
			digit := escape[i]
			if digit >= 'A' {
				digit = (digit | lowercase) - 'a' + letterValue
			} else {
				digit -= '0'
			}

			value = value*base + digit
		}

		return string([]byte{value})
	})
}
