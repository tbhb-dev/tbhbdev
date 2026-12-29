// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package temporal sends dispatcher calls with stable Temporal request IDs.
package temporal

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"

	"go.temporal.io/api/common/v1"
	"go.temporal.io/api/enums/v1"
	"go.temporal.io/api/serviceerror"
	"go.temporal.io/api/taskqueue/v1"
	"go.temporal.io/api/workflowservice/v1"
	"go.temporal.io/sdk/client"
	"go.temporal.io/sdk/converter"
	"google.golang.org/grpc/codes"

	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/domain/route"
)

var errConfig = errors.New("missing Temporal address, namespace or queue")

// Client sends workflow signals in one namespace.
type Client struct {
	client           client.Client
	namespace, queue string
}

// Connect dials Temporal using the dispatcher's environment settings.
func Connect(ctx context.Context, get func(string) string) (*Client, func(), error) {
	address, namespace, queue := get("TEMPORAL_ADDRESS"), get("TEMPORAL_NAMESPACE"), get("TEMPORAL_QUEUE")
	if address == "" || namespace == "" || queue == "" {
		return nil, nil, errConfig
	}

	var options client.Options

	options.HostPort, options.Namespace = address, namespace

	rpc, err := client.DialContext(ctx, options)
	if err != nil {
		return nil, nil, fmt.Errorf("dial Temporal: %w", err)
	}

	return &Client{client: rpc, namespace: namespace, queue: queue}, rpc.Close, nil
}

// Do signals a workflow and starts it if the call specifies a workflow type.
func (c *Client) Do(ctx context.Context, call route.Call) error {
	payload, err := converter.GetDefaultDataConverter().ToPayloads(call.Input)
	if err != nil {
		return fmt.Errorf("encode Temporal input: %w", err)
	}

	const identity = "tbhbdev-dispatcher"

	key := fmt.Sprintf("%s/%s/%s/%s", c.namespace, call.Input.Provider, call.Input.Delivery, call.Input.Rule)
	requestID := fmt.Sprintf("%x", sha256.Sum256([]byte(key)))
	rpc := c.client.WorkflowService()

	if call.WorkflowType == "" {
		signal := new(workflowservice.SignalWorkflowExecutionRequest)
		signal.Namespace, signal.RequestId = c.namespace, requestID
		signal.WorkflowExecution = &common.WorkflowExecution{WorkflowId: call.WorkflowID, RunId: ""}
		signal.SignalName, signal.Input, signal.Identity = call.Signal, payload, identity
		_, err = rpc.SignalWorkflowExecution(ctx, signal)
	} else {
		start := new(workflowservice.SignalWithStartWorkflowExecutionRequest)
		start.Namespace, start.WorkflowId, start.RequestId = c.namespace, call.WorkflowID, requestID
		start.WorkflowType = &common.WorkflowType{Name: call.WorkflowType}
		start.TaskQueue = &taskqueue.TaskQueue{Name: c.queue, Kind: enums.TASK_QUEUE_KIND_NORMAL, NormalName: ""}
		start.SignalName, start.SignalInput, start.Input, start.Identity = call.Signal, payload, payload, identity
		start.WorkflowIdReusePolicy = enums.WORKFLOW_ID_REUSE_POLICY_REJECT_DUPLICATE
		_, err = rpc.SignalWithStartWorkflowExecution(ctx, start)
	}

	switch serviceerror.ToStatus(err).Code() {
	case codes.OK:
		return nil
	case codes.AlreadyExists:
		if call.RejectDuplicate {
			return route.ErrAlreadyStarted
		}

		return nil
	case codes.NotFound:
		return route.ErrNotFound
	case codes.InvalidArgument, codes.PermissionDenied, codes.Unauthenticated, codes.FailedPrecondition:
		return fmt.Errorf("send workflow signal: %w", err)
	case codes.Canceled, codes.Unknown, codes.DeadlineExceeded, codes.ResourceExhausted, codes.Aborted,
		codes.OutOfRange, codes.Unimplemented, codes.Internal, codes.Unavailable, codes.DataLoss:
		return route.ErrTransient
	}

	return route.ErrTransient
}
