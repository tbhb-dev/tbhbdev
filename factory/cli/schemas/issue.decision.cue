package content

// Decision issue. Template: templates/decision.md (starting text only).
// Load with tools' core.cue, taxonomy.cue and issue.cue, plus issue-sections.cue.

#Hints: decision: {
	title:        "Name the choice to make, in 3 or more words."
	outcome:      "State in one sentence the choice that has to be made."
	context:      "What the choice depends on. Link, don't paste."
	options:      "List 2 to 6 bullets, one option each, of 2 to 20 words."
	verification: "State 1 to 3 ways to show the choice was made and recorded." + #VerificationItemHint
	blocked_by:   #BlockedByHint
	relates_to:   #RelatedIssueHint
}

// The options on the table, in 2 to 6 ordinary bullets.
#OptionsSection: #IssueBodySection & {
	heading: "Options"
	metrics: {
		visible: words:     <=144
		source: characters: <=1152
		codeLines:        0
		fencedCodeBlocks: 0
		lists:            1
		listItems:        >=2 & <=6
	}
	content: [...(#BlankLine | #List & {
		style: "unordered"
		items: [...#IssueItem & {metrics: visible: words: >=2 & <=20}]
	})]
}

#Variant: #Draft & {
	object:  "issue"
	variant: "decision"

	metadata: close({
		type:  "Decision"
		area:  #AreaLabel
		role?: #RoleLabel
		fields: close({
			"work-type"?: #WorkType
			priority?:    #Priority
			source?:      #Source
			// Who may make the choice.
			authority: #Authority
		})
		assignees: [...string]
		parent?: #IssueRef
		blocked_by?: [...#BlockerRef]
		relates_to?: [...#IssueRef]
	})

	metrics: {
		visible: words:     <=340
		source: characters: <=2800
	}

	_order: ["title", "outcome", "context", "options", "recommendation", "reason", "undo", "decisions-checked", "verification"]
	blockOrder: [for k in _order if blocks[k] != _|_ {k}]
	blocks: close({
		title: #DecisionTitle
		outcome?: #IssueBodySection & {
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
		options: #OptionsSection
		// The sections that issue create writes from its flags. It writes no Outcome
		// or Verification, so those two are optional too.
		recommendation?: #IssueBodySection & {
			heading: "Recommendation"
			metrics: {
				visible: words:     <=30
				source: characters: <=240
				codeLines: <=0
			}
		}
		reason?: #IssueBodySection & {
			heading: "Reason"
			metrics: {
				visible: words:     <=60
				source: characters: <=480
				codeLines: <=0
			}
		}
		undo?: #IssueBodySection & {
			heading: "Undo"
			metrics: {
				visible: words:     <=40
				source: characters: <=320
				codeLines: <=0
			}
		}
		"decisions-checked"?: #IssueBodySection & {
			heading: "Decisions checked"
			metrics: {
				visible: words:     <=40
				source: characters: <=320
				codeLines: <=0
			}
		}
		verification?: #VerificationSection
	})
}
