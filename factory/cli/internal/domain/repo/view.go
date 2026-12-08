// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package repo

import (
	"context"
	"errors"
	"fmt"
	"strings"
)

const (
	maxOwnerLen = 39
	maxNameLen  = 100
)

// ErrInvalidName reports a repository name that is not of the form owner/name.
var ErrInvalidName = errors.New("invalid repository name")

// Info is the projection of one repository that agents may view.
type Info struct {
	FullName      string
	DefaultBranch string
	Private       bool
	Archived      bool
}

// Reader fetches one repository by owner and name.
type Reader interface {
	Repository(ctx context.Context, owner, name string) (Info, error)
}

// ParseName splits owner/name and rejects anything GitHub would not accept.
func ParseName(full string) (string, string, error) {
	owner, name, ok := strings.Cut(full, "/")
	if !ok || !validOwner(owner) || !validName(name) {
		return "", "", fmt.Errorf("%w: %q", ErrInvalidName, full)
	}

	return owner, name, nil
}

// View returns the projection of the repository called full.
func View(ctx context.Context, reader Reader, full string) (Info, error) {
	owner, name, err := ParseName(full)
	if err != nil {
		return Info{}, err
	}

	info, err := reader.Repository(ctx, owner, name)
	if err != nil {
		return Info{}, fmt.Errorf("view %s: %w", full, err)
	}

	return info, nil
}

func validOwner(owner string) bool {
	if owner == "" || len(owner) > maxOwnerLen || owner[0] == '-' || owner[len(owner)-1] == '-' {
		return false
	}

	return !strings.ContainsFunc(owner, func(r rune) bool { return !isAlnum(r) && r != '-' })
}

func validName(name string) bool {
	if name == "" || len(name) > maxNameLen || name == "." || name == ".." {
		return false
	}

	return !strings.ContainsFunc(name, func(r rune) bool { return !isAlnum(r) && r != '-' && r != '_' && r != '.' })
}

func isAlnum(r rune) bool {
	return r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || r >= '0' && r <= '9'
}
