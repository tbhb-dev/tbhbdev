// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package github_test

import (
	"context"
	"crypto/rand"
	"crypto/rsa"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/github"
)

const (
	repo   = "owner/poc"
	secret = "tok"
)

type call struct {
	request, auth, body string
}

// serve records each request and answers from replies keyed by "METHOD path".
func serve(t *testing.T, replies map[string]string) (*github.Client, *[]call) {
	t.Helper()

	var calls []call

	srv := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, req *http.Request) {
		body, err := io.ReadAll(req.Body)
		assert.NoError(t, err)

		calls = append(calls, call{req.Method + " " + req.URL.Path, req.Header.Get("Authorization"), string(body)})

		reply, ok := replies[req.Method+" "+req.URL.Path]
		if !ok {
			http.Error(writer, `{"message":"nope"}`, http.StatusUnprocessableEntity)

			return
		}

		_, err = io.WriteString(writer, reply)
		assert.NoError(t, err)
	}))
	t.Cleanup(srv.Close)

	token := func(context.Context) (string, error) { return secret, nil }

	return github.New(srv.URL, srv.Client(), token), &calls
}

func TestReviewPostsEventAndBody(t *testing.T) {
	t.Parallel()

	client, calls := serve(t, map[string]string{"POST /repos/owner/poc/pulls/7/reviews": `{}`})

	require.NoError(t, client.Review(t.Context(), repo, 7, "APPROVE", "looks right"))

	require.Len(t, *calls, 1)
	require.Equal(t, "Bearer "+secret, (*calls)[0].auth)
	require.JSONEq(t, `{"event":"APPROVE","body":"looks right"}`, (*calls)[0].body)
}

func TestMergeUsesMethodAndReportsRefusal(t *testing.T) {
	t.Parallel()

	client, calls := serve(t, map[string]string{"PUT /repos/owner/poc/pulls/7/merge": `{"merged":true}`})

	require.NoError(t, client.Merge(t.Context(), repo, 7, "squash"))
	require.JSONEq(t, `{"merge_method":"squash"}`, (*calls)[0].body)

	err := client.Merge(t.Context(), repo, 8, "squash")
	require.ErrorContains(t, err, "422")
	require.ErrorContains(t, err, "nope")
}

func TestEnqueueResolvesNodeIDThenQueues(t *testing.T) {
	t.Parallel()

	client, calls := serve(t, map[string]string{
		"GET /repos/owner/poc/pulls/7": `{"node_id":"PR_node"}`,
		"POST /graphql":                `{"data":{}}`,
	})

	require.NoError(t, client.Enqueue(t.Context(), repo, 7))
	require.Len(t, *calls, 2)

	var gql struct {
		Variables struct {
			ID string `json:"id"`
		} `json:"variables"`
	}

	require.NoError(t, json.Unmarshal([]byte((*calls)[1].body), &gql))
	require.Equal(t, "PR_node", gql.Variables.ID)
}

func TestEnqueueReportsGraphQLErrors(t *testing.T) {
	t.Parallel()

	client, _ := serve(t, map[string]string{
		"GET /repos/owner/poc/pulls/7": `{"node_id":"PR_node"}`,
		"POST /graphql":                `{"errors":[{"message":"not queueable"}]}`,
	})

	require.ErrorContains(t, client.Enqueue(t.Context(), repo, 7), "not queueable")
}

func TestAppTokenSignsJWTAndExchangesIt(t *testing.T) {
	t.Parallel()

	key, err := rsa.GenerateKey(rand.Reader, 2048)
	require.NoError(t, err)

	srv := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, req *http.Request) {
		bearer := req.Header.Get("Authorization")
		parts := strings.Split(strings.TrimPrefix(bearer, "Bearer "), ".")

		if !assert.Len(t, parts, 3) {
			return
		}

		claims, decodeErr := base64.RawURLEncoding.DecodeString(parts[1])
		assert.NoError(t, decodeErr)
		assert.Contains(t, string(claims), `"iss":"12"`)
		assert.Equal(t, "/app/installations/99/access_tokens", req.URL.Path)

		_, writeErr := io.WriteString(writer, `{"token":"inst-token"}`)
		assert.NoError(t, writeErr)
	}))
	t.Cleanup(srv.Close)

	token, err := github.AppToken(srv.URL, srv.Client(), "12", 99, key)(t.Context())
	require.NoError(t, err)
	require.Equal(t, "inst-token", token)
}
