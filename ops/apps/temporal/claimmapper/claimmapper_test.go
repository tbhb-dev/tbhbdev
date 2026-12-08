// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package claimmapper_test

import (
	"crypto/tls"
	"crypto/x509"
	"net/url"
	"testing"

	"go.temporal.io/server/common/authorization"
	"google.golang.org/grpc/credentials"

	"go.tbhb.dev/tbhbdev/ops/apps/temporal/claimmapper"
)

const (
	workflowService = "/temporal.api.workflowservice.v1.WorkflowService/"
	healthNamespace = "host-health"
	leaf            = "spiffe://tbhb.dev/host-health/leaf"
	scheduler       = "spiffe://tbhb.dev/host-health/scheduler"
	operator        = "spiffe://tbhb.dev/temporal/namespaces"
)

func policy() claimmapper.Policy {
	return claimmapper.Policy{
		leaf:      {Namespaces: map[string]authorization.Role{healthNamespace: authorization.RoleWorker}},
		scheduler: {Namespaces: map[string]authorization.Role{healthNamespace: authorization.RoleWriter}},
		operator:  {System: authorization.RoleAdmin},
	}
}

func authInfo(identity string) *authorization.AuthInfo {
	parsed, err := url.Parse(identity)
	if err != nil {
		panic(err)
	}

	cert := &x509.Certificate{URIs: []*url.URL{parsed}}

	return &authorization.AuthInfo{TLSConnection: &credentials.TLSInfo{
		State: tls.ConnectionState{VerifiedChains: [][]*x509.Certificate{{cert}}},
	}}
}

func allowed(t *testing.T, identity, api, namespace string) bool {
	t.Helper()

	claims, err := claimmapper.NewMapper(policy()).GetClaims(authInfo(identity))
	if err != nil {
		t.Fatalf("GetClaims(%s): %v", identity, err)
	}

	result, err := claimmapper.NewAuthorizer().Authorize(
		t.Context(), claims, &authorization.CallTarget{APIName: workflowService + api, Namespace: namespace},
	)
	if err != nil {
		t.Fatalf("Authorize(%s): %v", api, err)
	}

	return result.Decision == authorization.DecisionAllow
}

func TestLeafPollsAndCompletesInHostHealth(t *testing.T) {
	t.Parallel()

	for _, api := range []string{"PollWorkflowTaskQueue", "RespondWorkflowTaskCompleted", "PollActivityTaskQueue", "RespondActivityTaskCompleted"} {
		if !allowed(t, leaf, api, healthNamespace) {
			t.Errorf("leaf denied %s in %s", api, healthNamespace)
		}
	}
}

func TestLeafIsLimitedToHostHealth(t *testing.T) {
	t.Parallel()

	cases := []struct{ api, namespace string }{
		{"TerminateWorkflowExecution", "workflows"},
		{"TerminateWorkflowExecution", healthNamespace},
		{"PollWorkflowTaskQueue", "workflows"},
		{"CreateSchedule", healthNamespace},
		{"RegisterNamespace", ""},
		{"AddOrUpdateRemoteCluster", ""},
	}
	for _, c := range cases {
		if allowed(t, leaf, c.api, c.namespace) {
			t.Errorf("leaf allowed %s in %q", c.api, c.namespace)
		}
	}
}

func TestOnlySchedulerChangesSchedules(t *testing.T) {
	t.Parallel()

	for _, api := range []string{"CreateSchedule", "UpdateSchedule", "PatchSchedule", "DeleteSchedule"} {
		if !allowed(t, scheduler, api, healthNamespace) {
			t.Errorf("scheduler denied %s", api)
		}

		for _, other := range []string{leaf, "spiffe://tbhb.dev/host-health/other"} {
			if allowed(t, other, api, healthNamespace) {
				t.Errorf("%s allowed %s", other, api)
			}
		}
	}
}

func TestUnknownCertificateGetsNoRights(t *testing.T) {
	t.Parallel()

	mapper := claimmapper.NewMapper(policy())

	for _, info := range []*authorization.AuthInfo{{}, {TLSConnection: &credentials.TLSInfo{}}, authInfo("spiffe://tbhb.dev/x/y")} {
		claims, err := mapper.GetClaims(info)
		if err != nil || claims.System != authorization.RoleUndefined || len(claims.Namespaces) != 0 {
			t.Errorf("GetClaims(%+v) = %+v, %v; want empty claims", info, claims, err)
		}
	}
}

func TestOperatorKeepsClusterRights(t *testing.T) {
	t.Parallel()

	if !allowed(t, operator, "RegisterNamespace", "") {
		t.Error("operator denied RegisterNamespace")
	}
}
