package content

// Change issue. Template: templates/change.md (starting text only).
// Load with tools' core.cue, taxonomy.cue and issue.cue, plus issue-sections.cue.

#Hints: change: {
	title:          "Start with an imperative verb that names the change."
	outcome:        "State in one sentence what will be true once the change is made."
	context:        "Why the change is needed and what to know first. Link, don't paste."
	rollback:       "Give the steps that undo the change. Omit Rollback when the rollback metadata is Irreversible."
	verification:   "State 1 to 3 observable results of the change." + #VerificationItemHint
	"out-of-scope": #OutOfScopeHint
	blocked_by:     #BlockedByHint
	relates_to:     #RelatedIssueHint
}

#Variant: #Draft & {
	object:  "issue"
	variant: "change"

	metadata: close({
		type:  "Change"
		area:  #AreaLabel
		role?: #RoleLabel
		fields: close({
			"work-type": #WorkType
			priority?:   #Priority
			source?:     #Source
			// Who approved the change, and whether it can be undone.
			authority:  #Authority
			rollback:   #Reversibility
		})
		assignees: [...string]
		parent?: #IssueRef
		blocked_by?: [...#BlockerRef]
		relates_to?: [...#IssueRef]
	})

	metrics: {
		visible: words:     <=170
		source: characters: <=1500
	}

	_order: ["title", "outcome", "context", "rollback", "verification", "out-of-scope"]
	blockOrder: [for k in _order if blocks[k] != _|_ {k}]
	blocks: close({
		title: #ChangeTitle
		outcome: #IssueBodySection & {
			heading: "Outcome"
			metrics: {
				visible: words:     >=4 & <=40
				source: characters: <=320
				codeLines: <=0
			}
		}
		context?: #IssueBodySection & {
			heading: "Context"
			metrics: {
				visible: words:     <=60
				source: characters: <=480
				codeLines: <=10
			}
		}
		rollback?: #IssueBodySection & {
			heading: "Rollback"
			metrics: {
				visible: words:     >=3 & <=40
				source: characters: <=320
				codeLines: <=0
			}
		}
		verification:    #VerificationSection
		"out-of-scope"?: #OutOfScopeSection
	})

	// A Reversible change says how to undo it. An Irreversible one has no steps.
	if metadata.fields.rollback == "Reversible" {
		blocks: rollback: _
	}
	if metadata.fields.rollback == "Irreversible" {
		blocks: rollback?: _|_
	}
}
