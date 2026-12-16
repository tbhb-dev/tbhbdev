// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package github provides GitHub subscription validation, matching, durable consumer naming,
// and webhook payload compaction for tbhbdev-mcp.
package github

import (
	"bytes"
	"cmp"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"slices"
	"strconv"
	"strings"
	"sync"
	"unicode"
)

const (
	// ToolsetName is the name registered with channel.Select.
	ToolsetName = "github"
	// StreamName is the JetStream stream holding verified webhook envelopes.
	StreamName = "EVENTS"
	// FilterSubject is the JetStream subject filter for GitHub envelopes.
	FilterSubject = "events.github.*"

	githubProvider  = "github"
	maxFilterValues = 8
	maxString       = 2048
	hashBytes       = 8

	eventCheckRun    = "check_run"
	eventCheckSuite  = "check_suite"
	eventWorkflowRun = "workflow_run"
	eventWorkflowJob = "workflow_job"
	fieldAction      = "action"
	fieldRepository  = "repository"
)

var (
	errBadSubscription = errors.New("invalid github subscription")
	errInvalidPayload  = errors.New("payload is not valid JSON")
)

// Subscription selects GitHub envelopes, matching awrel's subscription fields.
type Subscription struct {
	Provider     string   `json:"provider,omitempty"`
	Event        string   `json:"event,omitempty"`
	Repository   string   `json:"repository,omitempty"`
	Name         string   `json:"name,omitempty"`
	WorkflowPath string   `json:"workflowPath,omitempty"`
	Action       []string `json:"action,omitempty"`
	Conclusion   []string `json:"conclusion,omitempty"`
}

// ConsumerName returns the durable JetStream consumer name derived from sessionKey.
func ConsumerName(sessionKey string) string {
	sum := sha256.Sum256([]byte(sessionKey))

	return "mcp-github-" + hex.EncodeToString(sum[:hashBytes])
}

// Canonical returns a normalized copy with defaulted provider, lowercased repository, and sorted filter slices.
func (s Subscription) Canonical() Subscription {
	s.Provider = cmp.Or(s.Provider, githubProvider)
	s.Repository = strings.ToLower(s.Repository)
	s.Action = slices.Compact(slices.Sorted(slices.Values(s.Action)))
	s.Conclusion = slices.Compact(slices.Sorted(slices.Values(s.Conclusion)))

	return s
}

// Equal reports whether two subscriptions represent the same canonical filter.
func (s Subscription) Equal(other Subscription) bool {
	left, right := s.Canonical(), other.Canonical()

	return left.Provider == right.Provider && left.Event == right.Event &&
		left.Repository == right.Repository && slices.Equal(left.Action, right.Action) &&
		slices.Equal(left.Conclusion, right.Conclusion) &&
		left.Name == right.Name && left.WorkflowPath == right.WorkflowPath
}

// Validate checks required fields and filter constraints.
func (s Subscription) Validate() error {
	if s.Provider != "" && s.Provider != githubProvider {
		return fmt.Errorf("%w: unsupported provider %q", errBadSubscription, s.Provider)
	}

	if s.Event == "" || strings.ContainsAny(s.Event, ".*>") || strings.ContainsFunc(s.Event, unicode.IsSpace) {
		return fmt.Errorf("%w: invalid event %q", errBadSubscription, s.Event)
	}

	owner, repo, ok := strings.Cut(s.Repository, "/")
	if !ok || owner == "" || repo == "" || strings.Contains(repo, "/") ||
		strings.ContainsFunc(s.Repository, unicode.IsSpace) {
		return fmt.Errorf("%w: repository must be owner/name", errBadSubscription)
	}

	return s.validateFilters()
}

type eventMeta struct {
	event, repository, action, conclusion, name, workflowPath string
}

func (s Subscription) validateFilters() error {
	err := validateList(fieldAction, s.Action)
	if err != nil {
		return err
	}

	if s.Conclusion != nil {
		if !slices.Contains([]string{eventCheckRun, eventCheckSuite, eventWorkflowRun, eventWorkflowJob}, s.Event) {
			return fmt.Errorf("%w: conclusion unsupported for %s", errBadSubscription, s.Event)
		}

		err = validateList("conclusion", s.Conclusion)
		if err != nil {
			return err
		}
	}

	if s.Name != "" && !slices.Contains([]string{eventCheckRun, eventWorkflowRun, eventWorkflowJob}, s.Event) {
		return fmt.Errorf("%w: name unsupported for %s", errBadSubscription, s.Event)
	}

	if s.WorkflowPath != "" && s.Event != eventWorkflowRun {
		return fmt.Errorf("%w: workflowPath unsupported for %s", errBadSubscription, s.Event)
	}

	return nil
}

func validateList(field string, values []string) error {
	if values == nil {
		return nil
	}

	if len(values) < 1 || len(values) > maxFilterValues {
		return fmt.Errorf("%w: %s needs 1 to %d values", errBadSubscription, field, maxFilterValues)
	}

	for _, val := range values {
		if val == "" || strings.ContainsFunc(val, unicode.IsSpace) {
			return fmt.Errorf("%w: invalid %s value %q", errBadSubscription, field, val)
		}
	}

	return nil
}

func (s Subscription) matchesMeta(meta eventMeta) bool {
	return (s.Event == "" || s.Event == meta.event) &&
		(s.Repository == "" || strings.EqualFold(s.Repository, meta.repository)) &&
		(len(s.Action) == 0 || slices.Contains(s.Action, meta.action)) &&
		(len(s.Conclusion) == 0 || slices.Contains(s.Conclusion, meta.conclusion)) &&
		(s.Name == "" || s.Name == meta.name) &&
		(s.WorkflowPath == "" || s.WorkflowPath == meta.workflowPath)
}

// Store holds active GitHub subscriptions for one session.
type Store struct {
	subs []Subscription
	mu   sync.Mutex
}

// NewStore returns an empty Store.
func NewStore() *Store {
	return &Store{subs: nil, mu: sync.Mutex{}}
}

// Subscribe validates, canonicalizes, and records sub.
func (s *Store) Subscribe(sub Subscription) ([]Subscription, error) {
	err := sub.Validate()
	if err != nil {
		return nil, err
	}

	canon := sub.Canonical()

	s.mu.Lock()
	defer s.mu.Unlock()

	if !slices.ContainsFunc(s.subs, canon.Equal) {
		s.subs = append(s.subs, canon)
	}

	return slices.Clone(s.subs), nil
}

// Unsubscribe removes matching subscriptions from the store.
func (s *Store) Unsubscribe(sub Subscription) ([]Subscription, error) {
	if sub.Provider != "" && sub.Provider != githubProvider {
		return nil, fmt.Errorf("%w: unsupported provider %q", errBadSubscription, sub.Provider)
	}

	canon := sub.Canonical()

	s.mu.Lock()
	defer s.mu.Unlock()

	s.subs = slices.DeleteFunc(s.subs, canon.Equal)

	return slices.Clone(s.subs), nil
}

// Matches reports whether any active subscription matches event and payload.
func (s *Store) Matches(event string, payload []byte) bool {
	_, ok := s.match(event, payload)

	return ok
}

func (s *Store) match(event string, payload []byte) (eventMeta, bool) {
	meta := extractMeta(event, payload)

	s.mu.Lock()
	defer s.mu.Unlock()

	return meta, slices.ContainsFunc(s.subs, func(sub Subscription) bool { return sub.matchesMeta(meta) })
}

func extractMeta(event string, payload []byte) eventMeta {
	parsed := eventMeta{event: event, repository: "", action: "", conclusion: "", name: "", workflowPath: ""}

	var body map[string]any
	if json.Unmarshal(payload, &body) != nil {
		return parsed
	}

	parsed.action = strField(body, fieldAction)
	if repo, ok := body[fieldRepository].(map[string]any); ok {
		parsed.repository = strField(repo, "full_name")
	}

	if obj, ok := body[event].(map[string]any); ok {
		parsed.conclusion = strField(obj, "conclusion")
		parsed.name = strField(obj, "name")
		parsed.workflowPath = strField(obj, "path")
	}

	return parsed
}

func strField(obj map[string]any, key string) string {
	if val, ok := obj[key].(string); ok {
		return val
	}

	return ""
}

// Compact reduces a webhook JSON payload using per-event keep-lists when known,
// falling back to generic noise stripping, and trims strings past 2 KiB on a character boundary.
func Compact(event string, payload []byte) ([]byte, error) {
	dec := json.NewDecoder(bytes.NewReader(payload))
	dec.UseNumber()

	var root any

	err := dec.Decode(&root)
	if err != nil {
		return nil, errInvalidPayload
	}

	var trailing any
	if dec.Decode(&trailing) != io.EOF {
		return nil, errInvalidPayload
	}

	out, err := json.Marshal(simplifyRoot(event, root))
	if err != nil {
		return nil, errInvalidPayload
	}

	return out, nil
}

func simplifyRoot(event string, root any) any {
	if typed, ok := root.(map[string]any); ok {
		if allow := eventTopFields(event); allow != nil {
			return simplifyMap(typed, allow)
		}
	}

	return simplify(root, "")
}

func simplify(val any, key string) any {
	switch typed := val.(type) {
	case string:
		if len(typed) <= maxString {
			return typed
		}

		head := strings.ToValidUTF8(typed[:maxString], "")

		return head + "…[" + strconv.Itoa(len(typed)-len(head)) + " bytes cut]"
	case []any:
		out := make([]any, len(typed))
		for i, item := range typed {
			out[i] = simplify(item, key)
		}

		return out
	case map[string]any:
		return simplifyMap(typed, keptFields(key))
	default:
		return val
	}
}

func simplifyMap(typed map[string]any, allow []string) map[string]any {
	out := make(map[string]any, len(typed))

	for entryKey, entryVal := range typed {
		if shouldSkipField(entryKey, allow) {
			continue
		}

		out[entryKey] = simplify(entryVal, entryKey)
	}

	return out
}

func shouldSkipField(entryKey string, allow []string) bool {
	return (allow != nil && !slices.Contains(allow, entryKey)) ||
		entryKey == "url" || (strings.HasSuffix(entryKey, "_url") && entryKey != "html_url") ||
		slices.Contains([]string{
			"node_id", "gravatar_id", "_links", "performed_via_github_app", "reactions", "author_association",
		}, entryKey)
}

func eventTopFields(event string) []string {
	switch event {
	case "pull_request":
		return strings.Fields("action number pull_request repository sender requested_reviewer")
	case "pull_request_review":
		return strings.Fields("action review pull_request repository sender")
	case "pull_request_review_comment":
		return strings.Fields("action comment pull_request repository sender")
	case "issue_comment":
		return strings.Fields("action comment issue repository sender")
	case "issues":
		return strings.Fields("action issue repository sender")
	case eventCheckRun:
		return strings.Fields("action check_run repository sender")
	case eventCheckSuite:
		return strings.Fields("action check_suite repository sender")
	case eventWorkflowRun:
		return strings.Fields("action workflow_run repository sender")
	case eventWorkflowJob:
		return strings.Fields("action workflow_job repository sender")
	case "push":
		return strings.Fields("ref before after created deleted forced compare " +
			"head_commit commits pusher repository sender")
	case "create", "delete":
		return strings.Fields("ref ref_type master_branch repository sender")
	default:
		return nil
	}
}

func keptFields(key string) []string {
	if fields := keptCommonFields(key); fields != nil {
		return fields
	}

	if fields := keptWorkFields(key); fields != nil {
		return fields
	}

	return keptCIFields(key)
}

func keptCommonFields(key string) []string {
	switch key {
	case "sender", "user", "owner", "actor", "triggering_actor",
		"assignee", "assignees", "requested_reviewer", "requested_reviewers", "merged_by":
		return strings.Fields("login type")
	case "pusher", "author", "committer":
		return strings.Fields("name email login type")
	case fieldRepository, "repo", "head_repository":
		return strings.Fields("full_name name default_branch private")
	case "organization", "installation", "enterprise":
		return []string{"id"}
	case "head", "base":
		return strings.Fields("ref sha repo")
	case "labels":
		return []string{"name"}
	default:
		return nil
	}
}

func keptWorkFields(key string) []string {
	switch key {
	case "pull_request":
		return strings.Fields("number title state draft merged mergeable_state html_url body user " +
			"head base labels requested_reviewers merged_by created_at updated_at closed_at merged_at")
	case "pull_requests":
		return strings.Fields("number head base")
	case "review":
		return strings.Fields("id state body commit_id html_url user submitted_at")
	case "comment":
		return strings.Fields("id pull_request_review_id path line side body diff_hunk commit_id " +
			"html_url user in_reply_to_id created_at updated_at")
	case "issue":
		return strings.Fields("number title state state_reason body html_url user labels assignees " +
			"pull_request created_at updated_at closed_at")
	default:
		return nil
	}
}

func keptCIFields(key string) []string {
	switch key {
	case eventCheckRun:
		return strings.Fields("id name head_sha status conclusion html_url started_at completed_at " +
			"output check_suite pull_requests")
	case "output":
		return strings.Fields("title summary annotations_count")
	case eventCheckSuite:
		return strings.Fields("id head_branch head_sha status conclusion before after pull_requests " +
			"latest_check_runs_count created_at updated_at")
	case eventWorkflowRun:
		return strings.Fields("id name path display_title event status conclusion head_branch head_sha " +
			"run_number run_attempt html_url pull_requests actor created_at updated_at")
	case eventWorkflowJob:
		return strings.Fields("id run_id workflow_name name status conclusion head_branch head_sha " +
			"run_attempt html_url started_at completed_at steps")
	case "steps":
		return strings.Fields("name status conclusion number")
	case "head_commit", "commits":
		return strings.Fields("id message timestamp author committer added removed modified")
	default:
		return nil
	}
}
