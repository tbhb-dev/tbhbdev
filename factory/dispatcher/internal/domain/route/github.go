// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package route

const (
	githubProvider = "github"
	issuesEvent    = "issues"
	openedAction   = "opened"
	planIssueType  = "Plan"
)

// GitHubRules returns the GitHub start and Plan routing rules. Plan calls
// require the dispatcher's PlanEvents setting.
func GitHubRules() []Rule {
	specs := []struct {
		name             string
		workflowID       string
		workflowType     string
		signal           string
		issueType        string
		excludeIssueType string
		excludeAction    string
		events           []string
		actions          []string
		dropNotFound     bool
		rejectDuplicate  bool
		emptyBuildKey    bool
	}{
		{
			name: "issue-open", workflowID: "issue/{{.repository}}/{{.number}}", workflowType: "Issue",
			signal: "issue_opened", issueType: "", excludeIssueType: planIssueType, excludeAction: "",
			events: []string{issuesEvent}, actions: []string{openedAction},
			dropNotFound: false, rejectDuplicate: false, emptyBuildKey: false,
		},
		{
			name: "pr-open", workflowID: "pr/{{.repository}}/{{.number}}", workflowType: "PR",
			signal: "pr_opened", issueType: "", excludeIssueType: "", excludeAction: "",
			events: []string{"pull_request"}, actions: []string{openedAction},
			dropNotFound: false, rejectDuplicate: false, emptyBuildKey: true,
		},
		{
			name: "plan-open", workflowID: "plan/{{.issue.node_id}}", workflowType: planIssueType,
			signal: "plan_opened", issueType: planIssueType, excludeIssueType: "", excludeAction: "",
			events: []string{issuesEvent}, actions: []string{openedAction},
			dropNotFound: false, rejectDuplicate: true, emptyBuildKey: false,
		},
		{
			name: "plan-event", workflowID: "plan/{{.issue.node_id}}", workflowType: "",
			signal: "plan_event", issueType: planIssueType, excludeIssueType: "", excludeAction: openedAction,
			events: nil, actions: nil,
			dropNotFound: true, rejectDuplicate: false, emptyBuildKey: false,
		},
	}

	rules := make([]Rule, 0, len(specs))
	for _, spec := range specs {
		rules = append(rules, Rule{
			Name: spec.name, Provider: githubProvider,
			WorkflowID: spec.workflowID, WorkflowType: spec.workflowType, Signal: spec.signal,
			IssueType: spec.issueType, ExcludeIssueType: spec.excludeIssueType, ExcludeAction: spec.excludeAction,
			Events: spec.events, Actions: spec.actions,
			IDFromWorkflowID: false, DropNotFound: spec.dropNotFound, RejectDuplicate: spec.rejectDuplicate,
			EmptyBuildKey: spec.emptyBuildKey, Live: spec.issueType == planIssueType,
		})
	}

	return rules
}
