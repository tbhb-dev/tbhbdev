// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package httpin

import (
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"net/http"
	"strings"
)

type callerTokens struct {
	environment string
	digests     map[string][sha256.Size]byte
}

func parseCallerTokens(environment, raw string) (callerTokens, error) {
	callers := callerTokens{environment: environment}
	if raw == "" {
		return callers, nil
	}
	if environment == "" || strings.ContainsAny(environment, ". \t\r\n") {
		return callerTokens{}, errors.New("set TBHBDEV_API_ENVIRONMENT to an environment name")
	}
	var digests map[string]string
	if err := json.Unmarshal([]byte(raw), &digests); err != nil || digests == nil {
		return callerTokens{}, errors.New("TBHBDEV_API_CALLERS must be a JSON object of principal names and SHA-256 digests")
	}
	callers.digests = make(map[string][sha256.Size]byte, len(digests))
	for principal, encoded := range digests {
		digest, err := hex.DecodeString(encoded)
		if err != nil || len(digest) != sha256.Size || principal == "" || strings.ContainsAny(principal, ". \t\r\n") {
			return callerTokens{}, errors.New("TBHBDEV_API_CALLERS contains an invalid principal name or SHA-256 digest")
		}
		callers.digests[principal] = [sha256.Size]byte(digest)
	}
	return callers, nil
}

func (c callerTokens) guard(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		path := r.URL.Path
		versionProbe := path == "/v1/version" && (r.Method == http.MethodGet || r.Method == http.MethodHead)
		if versionProbe || (path != "/v1" && !strings.HasPrefix(path, "/v1/")) {
			next.ServeHTTP(w, r)
			return
		}

		if headers := r.Header.Values("Authorization"); len(headers) == 1 {
			scheme, token, _ := strings.Cut(headers[0], " ")
			environment, rest, _ := strings.Cut(token, ".")
			principal, secret, _ := strings.Cut(rest, ".")
			want, registered := c.digests[principal]
			got := sha256.Sum256([]byte(token))
			if registered && environment == c.environment && secret != "" &&
				strings.EqualFold(scheme, "Bearer") && subtle.ConstantTimeCompare(got[:], want[:]) == 1 {
				if principal != "bff-web" && (path == "/v1/sessions" || strings.HasPrefix(path, "/v1/sessions/")) {
					sessionError(w, http.StatusForbidden, "caller_forbidden")
					return
				}
				next.ServeHTTP(w, r)
				return
			}
		}

		w.Header().Set("WWW-Authenticate", "Bearer")
		http.Error(w, http.StatusText(http.StatusUnauthorized), http.StatusUnauthorized)
	})
}
