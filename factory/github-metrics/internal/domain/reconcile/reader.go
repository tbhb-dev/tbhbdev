// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package reconcile

import (
	"errors"
	"fmt"
	"net/http"
)

// ErrTokenSource is wrapped by the error of a read whose installation token
// could not be had.
var ErrTokenSource = errors.New("installation token source failed")

// ErrGaveUp is wrapped by the error of a read that used every attempt.
var ErrGaveUp = errors.New("github request gave up")

// StatusError reports a response the reader doesn't retry and can't use.
type StatusError struct {
	Path   string
	Status int
}

// Error returns the path and status.
func (e *StatusError) Error() string {
	return fmt.Sprintf("github %s returned %d", e.Path, e.Status)
}

// Response is a successful or not-modified answer of the reader.
type Response struct {
	// ETag is the response's `ETag`, or the stored one after a 304.
	ETag string
	// Next is the URL of the next page, or empty on the last page.
	Next string
	// Body is empty after a 304.
	Body []byte
	// Status is 200 or 304.
	Status int
}

// NotModified reports whether the stored `ETag` still matched.
func (r *Response) NotModified() bool {
	return r.Status == http.StatusNotModified
}
