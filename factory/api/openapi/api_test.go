// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package openapi_test

import (
	"context"
	"testing"

	"github.com/getkin/kin-openapi/openapi3"
	"github.com/stretchr/testify/require"
)

func TestContractIsValidOpenAPI303(t *testing.T) {
	t.Parallel()

	doc, err := openapi3.NewLoader().LoadFromFile("api.yaml")
	require.NoError(t, err)
	require.NoError(t, doc.Validate(context.Background()))
	require.Equal(t, "3.0.3", doc.OpenAPI)

	for _, path := range []string{"/v1/version", "/healthz", "/readyz"} {
		item := doc.Paths.Find(path)
		require.NotNil(t, item, path)
		require.NotNil(t, item.Get, path)
		require.NotEmpty(t, item.Get.OperationID, path)
	}
}
