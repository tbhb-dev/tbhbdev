package content

// Problem issue. Describes a failure and tracks its recurrence.
// Load with tools' core.cue, taxonomy.cue and issue.cue, plus issue-sections.cue.

#Hints: problem: {
	title:                 "Name what is wrong and when it shows, in 3 or more words."
	outcome:               "State in one sentence what will be true once the problem is gone."
	context:               "What is known about the problem. Link, don't paste."
	recurrence:            "Say how often the problem comes back and when it last did. Omit Recurrence when the recurrence metadata is One-off."
	"acceptance-criteria": "State 1 to 3 observable results that show the problem is gone." + #CriteriaItemHint
	verification:          "Give 1 to 3 ways to prove the criteria." + #VerificationItemHint
	blocked_by:            #BlockedByHint
	relates_to:            #RelatedIssueHint
}

#Recurrence: "One-off" | "Recurring"

#Variant: #Draft & _ProblemBody & {
	object:      "issue"
	variant:     "problem"
	_recurrence: metadata.fields.recurrence

	metadata: close({
		type:  "Problem"
		area:  #AreaLabel
		role?: #RoleLabel
		fields: close({
			priority?:   #Priority
			severity:    #Severity
			source?:     #Source
			recurrence!: #Recurrence
		})
		assignees:   [...string]
		parent?:     #IssueRef
		blocked_by?: [...#BlockerRef]
		relates_to?: [...#IssueRef]
	})
}

// A body-only check uses retained recurrence when available.
_ProblemBody: {
	_recurrence: *null | #Recurrence
	metrics: {
		visible: words:     <=200
		source: characters: <=1800
	}

	_order:     ["title", "outcome", "context", "recurrence", "acceptance-criteria", "verification"]
	blockOrder: [for k in _order if blocks[k] != _|_ {k}]
	blocks: close({
		title: #DefectTitle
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
				visible: words:     <=80
				source: characters: <=640
				codeLines: <=10
			}
		}
		recurrence?: #IssueBodySection & {
			heading: "Recurrence"
			metrics: {
				visible: words:     >=3 & <=40
				source: characters: <=320
				codeLines: <=0
			}
		}
		"acceptance-criteria": #AcceptanceCriteriaSection & {metrics: listItems: >=1 & <=3}
		verification:          #VerificationSection
	})

	// A Recurring problem says how often it comes back. A One-off has no section.
	if _recurrence == "Recurring" {
		blocks: recurrence!: _
	}
	if _recurrence == "One-off" {
		blocks: recurrence?: error("Omit the Recurrence section for a One-off Problem.")
	}
}
