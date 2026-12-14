package content

// Change issue. Alters a running host, service, or account.
// Load with tools' core.cue, taxonomy.cue and issue.cue, plus issue-sections.cue.

#Hints: change: {
	title:        "Name the system change and target, in 3 or more words."
	context:      "Why the change is needed and what to know first. Link, don't paste."
	class:        "State the change class, such as Standard, Normal, or Emergency."
	risk:         "Describe the risk and blast radius of the change."
	change:       "Describe what changes and how the change is applied."
	plan:         "List the execution steps when separate from Change."
	rollback:     "Describe how to reverse the change if verification fails."
	verification: "Describe how to confirm the change succeeded."
	approver:     "Name who approved or must approve the change."
	blocked_by:   #BlockedByHint
	relates_to:   #RelatedIssueHint
	related:      #RelatedHint
}

#Variant: #Draft & {
	object:  "issue"
	variant: "change"

	metadata: close({
		type:  "Change"
		area:  #AreaLabel
		role?: #RoleLabel
		fields: close({
			"work-type"?: #WorkType
			priority?:    #Priority
			source?:      #Source
			// Who approved the change, and whether it can be undone.
			authority?:    #Authority
			reversibility: *"Reversible" | #Reversibility
		})
		assignees:   [...string]
		parent?:     #IssueRef
		blocked_by?: [...#BlockerRef]
		relates_to?: [...#IssueRef]
	})

	metrics: {
		visible: words:     <=260
		source: characters: <=2200
	}

	_order:     ["title", "context", "class", "risk", "change", "plan", "rollback", "verification", "approver", "related"]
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
		class?: #IssueBodySection & {
			heading: "Class"
			metrics: {
				visible: words:     >=1 & <=20
				source: characters: <=160
				codeLines: <=0
			}
		}
		risk?: #IssueBodySection & {
			heading: "Risk"
			metrics: {
				visible: words:     >=1 & <=60
				source: characters: <=480
				codeLines: <=0
			}
		}
		change: #IssueTextSection & {
			heading: "Change"
			metrics: {
				visible: words:     >=3 & <=120
				source: characters: <=1000
				codeLines: <=10
			}
		}
		plan?: #IssueTextSection & {
			heading: "Plan"
			metrics: {
				visible: words:     >=3 & <=120
				source: characters: <=1000
				codeLines: <=10
			}
		}
		rollback?: #IssueTextSection & {
			heading: "Rollback"
			metrics: {
				visible: words:     >=3 & <=80
				source: characters: <=640
				codeLines: <=10
			}
		}
		verification?: #IssueTextSection & {
			heading: "Verification"
			metrics: {
				visible: words:     >=3 & <=80
				source: characters: <=640
				codeLines: <=10
			}
		}
		approver: #IssueBodySection & {
			heading: "Approver"
			metrics: {
				visible: words:     >=1 & <=40
				source: characters: <=320
				codeLines: <=0
			}
		}
		related?: #RelatedSection
	})

	// Reversible changes require rollback steps.
	if metadata.fields.reversibility == "Reversible" {
		blocks: rollback!: _
	}
	if metadata.fields.reversibility == "Irreversible" {
		blocks: rollback?: error("Omit the Rollback section for an Irreversible Change.")
	}
}
