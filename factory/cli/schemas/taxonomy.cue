// Org fields and label families that variant schemas share.
package content

// Org Project and issue fields.
#Priority: "Expedite" | "Standard" | "Intangible"
#WorkType: "Planned" | "Unplanned"
#Severity: "SEV1" | "SEV2" | "SEV3"

// Set on Requests only.
#Handler: "Operator" | "Agent"

// An area may be a path of slash-separated lowercase segments.
#AreaLabel: =~"^area:[a-z0-9][a-z0-9-]*(/[a-z0-9][a-z0-9-]*)*$"

// role:<name> names the agent role that owns the issue. The content module
// checks the name against the role list kept outside this public file.
#RoleLabel: =~"^role:[a-z0-9][a-z0-9-]*$"

// Where the work originated.
#Source: "Agent" | "Audit" | "Backport" | "Check" | "Coord" |
	"Design work" | "Incident" | "Operator" | "Review" | "Triage"

// Typed work and service drafts share these metadata constraints.
#TypedIssue: {
	variant: string
	metadata: {
		type!:   string & !=""
		area?:   #AreaLabel
		fields!: {...}
		if variant != "imported" {
			area!: #AreaLabel
		}
		...
	}
	...
}

// owner/repo#N. Whether the parent has the right issue type is a kernel check.
#IssueRef: =~"^[a-z0-9][a-z0-9-]*/[a-z0-9._-]+#[1-9][0-9]*$"

// Who approved a Change or Decision.
#Authority: "Operator" | "Policy" | "Agent"

// Whether a Change can be undone. A Reversible Change needs a Rollback section.
#Reversibility: "Reversible" | "Irreversible"

// Whether a Problem has happened more than once. A Recurring Problem needs a
// Recurrence section.
#Recurrence: "One-off" | "Recurring"
