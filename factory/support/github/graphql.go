// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package github

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
)

// ErrGraphQLResponse reports a failed HTTP status or a GraphQL error response.
var ErrGraphQLResponse = errors.New("github: GraphQL operation failed")

// GraphQLRequest is one operation and its variables.
type GraphQLRequest struct {
	Variables map[string]any `json:"variables,omitempty"`
	Query     string         `json:"query"`
}

// GraphQLClient sends operations to one GitHub GraphQL endpoint.
type GraphQLClient struct {
	client   *http.Client
	endpoint string
}

// NewGraphQL builds a guarded client for POSTs to the GraphQL endpoint. Pass the
// credentials and reservation for the GraphQL operation. POSTs are never retried.
func NewGraphQL(cfg Config) (*GraphQLClient, error) {
	client, endpoint, err := httpClient(cfg, graphQLPost)
	if err != nil {
		return nil, err
	}

	return &GraphQLClient{client: client, endpoint: endpoint.String()}, nil
}

// Do sends an operation and decodes its data into result. A response with GraphQL errors
// fails before decoding data.
func (c *GraphQLClient) Do(ctx context.Context, operation GraphQLRequest, result any) error {
	payload, err := json.Marshal(operation)
	if err != nil {
		return fmt.Errorf("github: encode GraphQL request: %w", err)
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.endpoint, bytes.NewReader(payload))
	if err != nil {
		return fmt.Errorf("github: prepare GraphQL request: %w", err)
	}

	req.Header.Set("Content-Type", "application/json")

	resp, err := c.client.Do(req)
	if err != nil {
		return fmt.Errorf("github: send GraphQL request: %w", err)
	}

	if resp.StatusCode != http.StatusOK {
		return errors.Join(fmt.Errorf("%w: HTTP %d", ErrGraphQLResponse, resp.StatusCode), resp.Body.Close())
	}

	var envelope struct {
		Errors []json.RawMessage `json:"errors"`
		Data   json.RawMessage   `json:"data"`
	}

	decodeErr := json.NewDecoder(resp.Body).Decode(&envelope)

	err = errors.Join(decodeErr, resp.Body.Close())
	if err != nil {
		return fmt.Errorf("github: read GraphQL response: %w", err)
	}

	if len(envelope.Errors) > 0 {
		return fmt.Errorf("%w: %d GraphQL errors", ErrGraphQLResponse, len(envelope.Errors))
	}

	err = json.Unmarshal(envelope.Data, result)
	if err != nil {
		return fmt.Errorf("github: decode GraphQL data: %w", err)
	}

	return nil
}
