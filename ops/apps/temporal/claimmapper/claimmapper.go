// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package claimmapper grants Temporal rights from a client certificate's identity.
package claimmapper

import (
	"context"
	"maps"

	"go.temporal.io/server/common/api"
	"go.temporal.io/server/common/authorization"
)

// Grant is the rights one certificate identity holds.
type Grant struct {
	System     authorization.Role
	Namespaces map[string]authorization.Role
}

// Policy maps a certificate URI SAN to its Grant.
type Policy map[string]Grant

// Mapper turns the verified client certificate into Temporal claims.
type Mapper struct{ policy Policy }

// NewMapper returns a Mapper for policy.
func NewMapper(policy Policy) *Mapper { return &Mapper{policy: policy} }

// GetClaims returns the Grant of the first URI SAN of the verified leaf certificate that
// the policy names. Any other connection has no rights.
func (m *Mapper) GetClaims(info *authorization.AuthInfo) (*authorization.Claims, error) {
	claims := &authorization.Claims{AuthType: "mtls"}
	if info.TLSConnection == nil || len(info.TLSConnection.State.VerifiedChains) == 0 ||
		len(info.TLSConnection.State.VerifiedChains[0]) == 0 {
		return claims, nil
	}

	for _, uri := range info.TLSConnection.State.VerifiedChains[0][0].URIs {
		if grant, ok := m.policy[uri.String()]; ok {
			claims.Subject = uri.String()
			claims.System = grant.System
			claims.Namespaces = maps.Clone(grant.Namespaces)

			break
		}
	}

	return claims, nil
}

// workerAPIs is what a namespace RoleWorker may call: the polling and responding calls of a worker.
var workerAPIs = map[string]bool{
	"PollWorkflowTaskQueue":        true,
	"RespondWorkflowTaskCompleted": true,
	"RespondWorkflowTaskFailed":    true,
	"RespondQueryTaskCompleted":    true,
	"PollActivityTaskQueue":        true,
	"RecordActivityTaskHeartbeat":  true,
	"RespondActivityTaskCompleted": true,
	"RespondActivityTaskFailed":    true,
	"RespondActivityTaskCanceled":  true,
	"DescribeNamespace":            true,
	"ShutdownWorker":               true,
	"RecordWorkerHeartbeat":        true,
}

type authorizer struct{ fallback authorization.Authorizer }

// NewAuthorizer returns the default Temporal authorizer, except that a namespace RoleWorker
// may call only the worker APIs of that namespace. The default authorizer would let a worker
// write anything the Writer role may.
func NewAuthorizer() authorization.Authorizer {
	return &authorizer{fallback: authorization.NewDefaultAuthorizer()}
}

// Authorize decides one call.
func (a *authorizer) Authorize(
	ctx context.Context, claims *authorization.Claims, target *authorization.CallTarget,
) (authorization.Result, error) {
	if claims != nil && target.Namespace != "" && claims.Namespaces[target.Namespace]&authorization.RoleWorker != 0 &&
		workerAPIs[api.MethodName(target.APIName)] {
		return authorization.Result{Decision: authorization.DecisionAllow}, nil
	}

	return a.fallback.Authorize(ctx, claims, target)
}
