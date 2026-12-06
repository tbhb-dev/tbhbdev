package content

// Incident issue. An incident has no work type: it is never planned work.
// Load with tools' core.cue, taxonomy.cue and issue.cue, plus issue-sections.cue.

#Hints: incident: {
	title:         "Name what failed and where, in 3 or more words."
	context:       "What is known about the incident. Link, don't paste."
	"next-step":   "The one next action that moves the incident toward resolution."
	responder:     "Who is responding. Place this section after Next step."
	blocked_by:    #BlockedByHint
	relates_to:    #RelatedIssueHint
}

#Variant: #Draft & _IncidentBody & {
	object:  "issue"
	variant: "incident"

	metadata: close({
		type: "Incident"
		// One area label is required and one role label is optional. The
		// kernel turns these into labels. There is no work-type field.
		area:  #AreaLabel
		role?: #RoleLabel
		fields: close({
			priority?: #Priority
			severity?: #Severity
		})
		assignees: [...string]
		parent?: #IssueRef
		blocked_by?: [...#BlockerRef]
		relates_to?: [...#IssueRef]
	})
}

// The body of an Incident: blocks, metrics and section order. The full variant
// and the metadata-free lint of a published issue both use it. It is a plain
// struct, not a definition, so it stays open and unifies with #Draft.
_IncidentBody: {
	metrics: {
		visible: words:     <=160
		source: characters: <=1300
	}

	_order: ["title", "context", "next-step", "responder"]
	blockOrder: [for k in _order if blocks[k] != _|_ {k}]
	blocks: close({
		title: #IssueTitle
		context?: #IssueBodySection & {
			heading: "Context"
			metrics: {
				visible: words:     <=80
				source: characters: <=640
				codeLines: <=10
			}
		}
		"next-step": #IssueBodySection & {
			heading: "Next step"
			metrics: {
				visible: words:     >=3 & <=40
				source: characters: <=320
				codeLines: <=0
			}
		}
		// Optional. It must come after Next step.
		responder?: #IssueBodySection & {
			heading: "Responder"
			metrics: {
				visible: words:     >=1 & <=40
				source: characters: <=320
				codeLines: <=0
			}
		}
	})
}
