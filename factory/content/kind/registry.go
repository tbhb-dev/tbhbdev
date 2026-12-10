// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind

import (
	"errors"
	"fmt"

	"go.tbhb.dev/tbhbdev/factory/content/ref"
)

var (
	// ErrDuplicateKind reports a kind registered under a name already taken.
	ErrDuplicateKind = errors.New("kind: name already registered")
	// ErrUnknownKind reports a reference no registered kind describes.
	ErrUnknownKind = errors.New("kind: no kind for reference")
)

// Registry holds kinds by name. The zero value is ready to use.
type Registry struct {
	kinds map[string]Kind
}

// Register adds k, or returns ErrDuplicateKind if its name is taken.
func (r *Registry) Register(entry Kind) error {
	name := entry.Name
	if _, taken := r.kinds[name]; taken {
		return fmt.Errorf("%w: %q", ErrDuplicateKind, name)
	}

	if r.kinds == nil {
		r.kinds = make(map[string]Kind)
	}

	r.kinds[name] = entry

	return nil
}

// ForRef returns the kind named after the kind of object reference
// identifies, or ErrUnknownKind when none is registered.
func (r *Registry) ForRef(reference ref.Ref) (Kind, error) {
	found, ok := r.kinds[string(reference.Kind)]
	if !ok {
		return Kind{}, fmt.Errorf("%w: %q", ErrUnknownKind, reference.Kind)
	}

	return found, nil
}
