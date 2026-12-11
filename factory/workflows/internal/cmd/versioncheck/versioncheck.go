// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package versioncheck is the version-check leaf: it succeeds when a deployment's current version is the build ID.
package versioncheck

import (
	"context"
	"errors"
	"fmt"

	sdk "go.temporal.io/sdk/client"
)

var errNotCurrent = errors.New("build is not the current version")

// Options names the deployment and the build ID that must be its current version.
type Options struct {
	Address        string
	Namespace      string
	DeploymentName string
	BuildID        string
}

// Run returns nil when options.BuildID is the current version of the deployment.
func Run(ctx context.Context, options Options) error {
	var dial sdk.Options

	dial.HostPort, dial.Namespace = options.Address, options.Namespace

	rpc, err := sdk.DialContext(ctx, dial)
	if err != nil {
		return fmt.Errorf("dial Temporal at %s: %w", options.Address, err)
	}
	defer rpc.Close()

	handle := rpc.WorkerDeploymentClient().GetHandle(options.DeploymentName)

	described, err := handle.Describe(ctx, sdk.WorkerDeploymentDescribeOptions{})
	if err != nil {
		return fmt.Errorf("describe deployment %s: %w", options.DeploymentName, err)
	}

	current := described.Info.RoutingConfig.CurrentVersion
	if current == nil || current.BuildID != options.BuildID {
		return fmt.Errorf("%w: deployment %s wants %s", errNotCurrent, options.DeploymentName, options.BuildID)
	}

	return nil
}
