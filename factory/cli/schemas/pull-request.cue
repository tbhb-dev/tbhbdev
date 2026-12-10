// Versioned JSON records for PR validation. The caller parses Markdown, checks
// the Conventional Commit subject with the worktree's config, and supplies
// source lines, prose counts, and lexical facts from the PR scanner.
// Keep the Python wheel's copy identical. test_schema checks both files.
package content

import (
	"list"
	"strings"
	"time"
)

#PRSchemaVersion: 1
#PRLine:          int & >=1

#PRSubject: {
	line!:         #PRLine
	text!:         string & !=""
	conventional!: true
}

#PRSection: {
	heading!:     string
	line!:        #PRLine
	has_content!: bool
	words?:       int & >=0
}

#PRDraftFrontmatter: {
	base?:      strings.MaxRunes(255) & =~"^[A-Za-z0-9_][A-Za-z0-9._/-]*$"
	draft?:     bool
	labels?:    [...(strings.MaxRunes(50) & =~#"^[^,\s\p{Z}](?:[^,]*[^,\s\p{Z}])?$"#)] & list.UniqueItems()
	reviewers?: [...(strings.MaxRunes(100) & =~#"^[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)?$"#)] & list.UniqueItems()
	assignees?: [...(strings.MaxRunes(39) & =~#"^(?:@me|[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)$"#)] & list.UniqueItems()
	milestone?: strings.MaxRunes(255) & =~#"^[^\s\p{Z}](?:.*[^\s\p{Z}])?$"#
}

// Check, create, edit, and the edit hook supply the ordered worktree policy.
// Facts list the source lines where the scanner saw each disallowed construct.
#PRDraft: {
	schema!:      #PRSchemaVersion
	title!:       #PRSubject & {text: strings.MaxRunes(64)}
	frontmatter!: #PRDraftFrontmatter
	policy!: [...{
		heading!:   string
		required!:  bool
		max_words?: int
	}]
	let Rules = {for i, rule in policy {"\(rule.heading)": rule & {_position: i}}}
	sections!: [...{
		#PRSection
		heading:     or([for rule in policy {rule.heading}])
		has_content: true
		words!:      int
		let Rule = Rules[heading]
		_position: Rule._position
		if Rule.max_words != _|_ {
			words: <=Rule.max_words
		}
	}]
	let Positions = [for section in sections {section._position}]
	_section_order: Positions & list.Sort(Positions, list.Ascending) & list.UniqueItems()
	let Headings = [for section in sections {section.heading}]
	_required_sections: {for rule in policy if rule.required {
		"\(rule.heading)": list.Contains(Headings, rule.heading) & true
	}}
	facts!: {
		html_comments?:        []
		unclosed_fences?:      []
		additional_titles?:    []
		preamble?:             []
		wrapped_prose?:        []
		manual_attribution?:   []
		bare_references?:      []
		verification_reports?: []
		uncommitted_tests?:    []
	}
}

#PRAttributeText: =~#"^[^\s\p{Z};,]+$"#
#PRHash:          =~"^sha-256-64:[0-9a-f]{16}$"
#PRPart:          "build" | "stack-parent" | "review-fix" | "refinement"
#PRAttributes: {
	class?:      #PRAttributeText
	command?:    #PRAttributeText
	effort?:     "none" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max"
	harness?:    #PRAttributeText & =~"^(?:(?:antigravity|claude-code|codex)(?::.*)?|unknown)$"
	model?:      #PRAttributeText
	part?:       #PRPart
	recovered?:  #PRAttributeText
	run?:        #PRHash
	session?:    #PRHash
	started_at?: =~#"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"# & !~"^0000" & time.Format("2006-01-02T15:04:05Z")
	subagent?:   #PRHash
	surface?:    #PRAttributeText
	variant?:    #PRAttributeText
	version?:    #PRAttributeText
}

// Count the whitespace-separated tokens containing '=' after the kind.
// Supply the parsed pairs in source order for the single attribute token.
#PRAttributionValue: {
	kind!:       "LLM" | "tbhbdev"
	blob_count!: 1
	attributes!: [...{key!: string, value!: string}]
	let Keys = [for attr in attributes {attr.key}]
	_attribute_order:     Keys & list.SortStrings(Keys) & list.UniqueItems()
	_attributes:          #PRAttributes & {for attr in attributes {"\(attr.key)": attr.value}}
	_required_keys:       [...string]
	_required_attributes: {for key in _required_keys {"\(key)": list.Contains(Keys, key) & true}}
	if kind == "LLM" {
		_required_keys: ["harness", "model"]
		_identity:      [strings.Split(_attributes.harness, ":")[0], _attributes.model, *_attributes.session | "", *_attributes.subagent | ""]
	}
	if kind == "tbhbdev" {
		_required_keys: ["command", "version"]
		_identity:      [kind, _attributes.command, *_attributes.run | ""]
	}
}

#PRTrailer: {
	key!:   "Generated-by" | "Assisted-by"
	value!: #PRAttributionValue
}

#PRAttributionInputs: {
	schema!:  #PRSchemaVersion
	commits!: [...#PRTrailer]
	posting!: null | #PRAttributionValue
}

// Create, edit, and rescue provide the identities found in commits or recorded
// runs. Publication can leave the description without any attribution lines.
#PRRenderedAttribution: {
	schema!:     #PRSchemaVersion
	resolvable!: [...(["tbhbdev", string, #PRHash | ""] | [string, string, #PRHash | "", #PRHash | ""])]
	let Resolvable = resolvable
	trailers!: [...{
		#PRTrailer
		value:     #PRAttributionValue
		_has_part: list.Contains([for attr in value.attributes {attr.key}], "part") & true
		_resolved: list.Contains(Resolvable, value._identity) & true
	}]
}

// Merge checks the composed subject and final trailer paragraph. The caller
// supplies the result of Git's trailer round trip. Renovate uses its update list.
#PRMergeCandidate: {
	schema!:  #PRSchemaVersion
	kind!:    "human" | "agent" | "renovate"
	subject!: #PRSubject & {text: strings.MaxRunes(72) & !~"^Merge (pull request|branch)"}
	// The first nonblank body line, stripped of surrounding whitespace.
	first_line!:  string
	has_message!: true
	sections!:    [...#PRSection]
	facts!: {
		unclosed_fences?: []
		stray_trailers?:  []
	}
	trailers!: [...#PRTrailer]
	let Assisted = [for trailer in trailers {trailer.key == "Assisted-by"}]
	_trailer_order: Assisted & list.Sort(Assisted, {x: bool, y: bool, less: !x && y})
	if len(trailers) > 0 {
		git_round_trip!: true
	}
	if kind == "agent" {
		trailers: list.MinItems(1)
	}
	if kind != "renovate" {
		first_line: !="Unfinished rescue draft: replace this body before merging."
		let Filled = [for section in sections if section.has_content {section.heading}]
		_required_sections: {for heading in ["Why", "Behavior change", "Verification"] {
			"\(heading)": list.Contains(Filled, heading) & true
		}}
	}
}
