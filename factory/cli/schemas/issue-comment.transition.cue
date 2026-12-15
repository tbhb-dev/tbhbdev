package content

// Status moves carry a reason. Reopen comments may omit it.
_workStatusLine: "Moved Work status to `(Backlog|Todo|In progress|In review)`\\."

#Variant: #Draft & {
	object:   "issue-comment"
	variant:  "transition"
	metadata: close({})

	blockOrder: ["preamble"]
	blocks: close({
		preamble: #DraftBlock & {
			kind: "text"
			source: =~("^" + _workStatusLine + #"\n\S"#) |
				=~(#"^Reopened issue\.\n"# + _workStatusLine + #"(\n|$)"#)
		}
	})
}
