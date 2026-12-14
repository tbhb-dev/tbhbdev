package content

// Plan issue. A Plan sequences related issues; it has no work type.
// Load with tools' core.cue, taxonomy.cue and issue.cue, plus issue-sections.cue.

#Hints: plan: {
	title:          "Start with an imperative verb that names the sequence."
	outcome:        "State in one sentence what will be true when the plan is complete."
	context:        "Why this matters and what to know first. Link, don't paste."
	verification:   "State 1 to 3 observable results of the plan, such as a listed order or a command with its expected result." + #VerificationItemHint
	"out-of-scope": #OutOfScopeHint
	blocked_by:     #BlockedByHint
	relates_to:     #RelatedIssueHint
	related:        #RelatedHint
}

#Variant: #Draft & {
	object:  "issue"
	variant: "plan"

	metadata: close({
		type: "Plan"
		// One area label is required and one role label is optional. The
		// kernel turns these into labels. Priority is a field, never a label.
		area:  #AreaLabel
		role?: #RoleLabel
		fields: close({
			priority?: #Priority
			source?:   #Source
		})
		assignees: [...string]
		parent?: #IssueRef
		blocked_by?: [...#BlockerRef]
		relates_to?: [...#IssueRef]
	})

	metrics: {
		visible: words:     <=150
		source: characters: <=1500
	}

	_order: ["title", "outcome", "context", "verification", "out-of-scope", "related"]
	blockOrder: [for k in _order if blocks[k] != _|_ {k}]
	blocks: close({
		title: #TaskTitle
		outcome: #IssueBodySection & {
			heading: "Outcome"
			metrics: {
				visible: words:     >=4 & <=40
				source: characters: <=320
				codeLines: <=0
			}
		}
		verification: #VerificationSection
		context?: #IssueBodySection & {
			heading: "Context"
			metrics: {
				visible: words:     <=60
				source: characters: <=480
				codeLines: <=10
			}
		}
		"out-of-scope"?: #OutOfScopeSection
		related?:        #RelatedSection
	})
}
