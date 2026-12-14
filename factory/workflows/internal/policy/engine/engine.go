// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package engine validates and evaluates the factory's Cedar admission policies.
package engine

import (
	"embed"
	"errors"
	"fmt"
	"io/fs"
	"strconv"

	"github.com/cedar-policy/cedar-go"
	"github.com/cedar-policy/cedar-go/x/exp/ast"
	"github.com/cedar-policy/cedar-go/x/exp/schema"
	"github.com/cedar-policy/cedar-go/x/exp/schema/validate"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/ownership"
)

// Embedded contains the admission schema and policy bundle shipped with the worker.
//
//go:embed admission.cedarschema admission.cedar
var Embedded embed.FS

const (
	schemaFile = "admission.cedarschema"
	policyFile = "admission.cedar"
)

var errEvaluate = errors.New("evaluate AdmitPR policy")

// Admission is the input to the Decide activity for a standalone pull request.
type Admission struct {
	Repo         string
	Author       string
	Number       int
	HumanShare   int // Percentage of human pull requests admitted.
	IsBot        bool
	SkipWorkflow bool
}

// Policies holds a validated, read-only set of admission policies.
type Policies struct {
	policies *cedar.PolicySet
}

// Load parses the admission schema and rejects policies that do not validate against it.
func Load(files fs.FS) (*Policies, error) {
	document, err := fs.ReadFile(files, schemaFile)
	if err != nil {
		return nil, fmt.Errorf("read admission schema: %w", err)
	}

	var admissionSchema schema.Schema

	admissionSchema.SetFilename(schemaFile)

	err = admissionSchema.UnmarshalCedar(document)
	if err != nil {
		return nil, fmt.Errorf("parse admission schema: %w", err)
	}

	resolved, err := admissionSchema.Resolve()
	if err != nil {
		return nil, fmt.Errorf("resolve admission schema: %w", err)
	}

	document, err = fs.ReadFile(files, policyFile)
	if err != nil {
		return nil, fmt.Errorf("read admission policies: %w", err)
	}

	policies, err := cedar.NewPolicySetFromBytes(policyFile, document)
	if err != nil {
		return nil, fmt.Errorf("parse admission policies: %w", err)
	}

	validator := validate.New(resolved)

	for id, policy := range policies.All() {
		err = validator.Policy(string(id), (*ast.Policy)(policy.AST()))
		if err != nil {
			return nil, fmt.Errorf("validate admission policy: %w", err)
		}
	}

	return &Policies{policies: policies}, nil
}

// Decide evaluates the AdmitPR action for one standalone pull request.
func (p *Policies) Decide(input Admission) (bool, error) {
	request := cedar.Request{
		Principal: cedar.NewEntityUID("Author", cedar.String(input.Author)),
		Action:    cedar.NewEntityUID("Action", "AdmitPR"),
		Resource:  cedar.NewEntityUID("PullRequest", cedar.String(input.Repo+"#"+strconv.Itoa(input.Number))),
		Context: cedar.NewRecord(cedar.RecordMap{
			"is_bot":        cedar.Boolean(input.IsBot),
			"skip_workflow": cedar.Boolean(input.SkipWorkflow),
			"human_share":   cedar.Long(input.HumanShare),
			"bucket":        cedar.Long(ownership.Bucket(input.Repo, input.Number)),
		}),
	}

	decision, diagnostic := cedar.Authorize(p.policies, nil, request)
	if len(diagnostic.Errors) > 0 {
		return false, fmt.Errorf("%w: %v", errEvaluate, diagnostic.Errors)
	}

	return decision == cedar.Allow, nil
}
