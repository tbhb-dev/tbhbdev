package content

// Work note comment. Template: templates/work-note.txt (starting text only).
// Load with core.cue and taxonomy.cue, and one variant file per run.

#Hints: "work-note": preamble: "Record the evidence in one short paragraph. Attach it before closing completed work under the Definition of Done. Use ci_enforced with a reference to the CI run for a gate it checks."

#Variant: #Draft & {
	object:  "issue-comment"
	variant: "work-note"

	metadata: close({})

	metrics: visible: words: >=1 & <=60

	blockOrder: ["preamble"]
	blocks: close({
		preamble: #DraftBlock & {
			kind:   "text"
			metrics: {
				visible: words:     >=1 & <=60
				source: characters: <=480
				paragraphs:     1
				lists:          0
				tables:         0
				blockQuotes:    0
				atxHeadings:    0
				setextHeadings: 0
				htmlBlocks:     0
				codeLines:      <=5
			}
		}
	})
}
