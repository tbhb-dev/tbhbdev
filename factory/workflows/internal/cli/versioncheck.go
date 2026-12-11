// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"context"
	"errors"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/support/errs"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/cmd/versioncheck"
)

var errNoBuild = errors.New("--deployment-name and --build-id are required")

// versionCheckCommand returns the version-check leaf.
func versionCheckCommand(ctx context.Context) *cobra.Command {
	var options versioncheck.Options

	leaf := new(cobra.Command)
	leaf.Use = "version-check"
	leaf.Short = "Succeed when this build is the current version of its deployment"
	leaf.Args = cobra.NoArgs

	flags := leaf.Flags()
	flags.StringVar(&options.Address, "address", "localhost:7233", "Temporal frontend address")
	flags.StringVar(&options.Namespace, "namespace", "default", "Temporal namespace")
	flags.StringVar(&options.DeploymentName, "deployment-name", "", "Temporal worker deployment name")
	flags.StringVar(&options.BuildID, "build-id", "", "build ID of this image")
	flags.StringVar(&options.TLSCA, "tls-ca", "", "CA certificate file that signs the Temporal server certificate")
	flags.StringVar(&options.TLSCert, "tls-cert", "", "client certificate file for mutual TLS")
	flags.StringVar(&options.TLSKey, "tls-key", "", "client private key file for mutual TLS")
	flags.StringVar(&options.TLSServerName, "tls-server-name", "", "server name to verify in the Temporal certificate")

	leaf.RunE = func(*cobra.Command, []string) error {
		if options.DeploymentName == "" || options.BuildID == "" {
			return &errs.FlagError{Err: errNoBuild}
		}

		return versioncheck.Run(ctx, options)
	}

	return leaf
}
