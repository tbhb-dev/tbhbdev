package content

_status: "(Backlog|Todo|In progress|In review)"
_statusSentence: "The work status is `" + _status + #"`\."#
_legacyStatusLine: "Work status: " + _status

#Variant: #Draft & {
	object:   "issue-comment"
	variant:  "transition"
	metadata: close({})

	blockOrder: ["preamble"]
	blocks: close({
		preamble: #DraftBlock & {
			kind: "text"
			// Status moves carry a reason. Reopen comments may omit it.
			source: (=~("^" + _statusSentence + #"\n\n\S"#) & !~("^" + _statusSentence + #"\n\n<!-- tbhbdev-note:"#)) |
				=~(#"^Reopened issue\.\n"# + _statusSentence + #"(\n|$)"#) |
				=~("^" + _legacyStatusLine + #"\nReason: \S"#) |
				=~(#"^Reopened issue\.\n"# + _legacyStatusLine + #"(\n|$)"#)
		}
	})
}
