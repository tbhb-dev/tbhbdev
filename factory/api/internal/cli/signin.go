// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"github.com/tbhb-dev/tbhbdev/factory/auth/session"

	"go.tbhb.dev/tbhbdev/factory/api/internal/adapters/httpin"
)

func loadSignIn() (httpin.SignIn, error) {
	org := strings.TrimSpace(os.Getenv("TBHBDEV_API_GITHUB_ORG"))
	if org == "" {
		return httpin.SignIn{}, fmt.Errorf("set TBHBDEV_API_GITHUB_ORG to a GitHub organization name")
	}
	id, err := readSecret("TBHBDEV_API_GITHUB_CLIENT_ID_FILE")
	if err != nil {
		return httpin.SignIn{}, err
	}
	secret, err := readSecret("TBHBDEV_API_GITHUB_CLIENT_SECRET_FILE")
	if err != nil {
		return httpin.SignIn{}, err
	}
	const keysEnv = "TBHBDEV_API_TOKEN_KEYS_FILE"
	keys, err := session.LoadKeys(os.Getenv(keysEnv))
	if err != nil {
		return httpin.SignIn{}, fmt.Errorf("load %s: %w", keysEnv, err)
	}
	return httpin.SignIn{ClientID: id, ClientSecret: secret, Org: org, Keys: keys}, nil
}

func readSecret(env string) (string, error) {
	raw, err := os.ReadFile(filepath.Clean(os.Getenv(env)))
	if err != nil {
		return "", fmt.Errorf("read %s: %w", env, err)
	}
	if value := strings.TrimSpace(string(raw)); value != "" {
		return value, nil
	}
	return "", fmt.Errorf("the secret file named by %s is empty", env)
}
