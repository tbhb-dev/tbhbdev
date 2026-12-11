// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session

import (
	"crypto/rand"
	"crypto/subtle"
	"net/http"
	"time"
)

// FlowCookieName identifies the host-only cookie for a pending sign-in.
const FlowCookieName = "__Host-sign-in"

const (
	flowPurpose = FlowCookieName + ":"
	flowTTL     = 10 * time.Minute
)

// Flow is the state kept between redirecting to GitHub and handling its callback.
type Flow struct {
	Expires    time.Time `json:"expires"`
	State      string    `json:"state"`
	Verifier   string    `json:"verifier"`
	ReturnPath string    `json:"returnPath"`
}

// NewFlow generates state and a PKCE verifier and seals them with the caller's
// validated return path for ten minutes.
func NewFlow(keys Keys, returnPath string, now time.Time) (Flow, *http.Cookie, error) {
	flow := Flow{
		Expires:    now.Add(flowTTL),
		State:      rand.Text(),
		Verifier:   rand.Text() + rand.Text(),
		ReturnPath: returnPath,
	}

	sealed, err := seal(keys, flowPurpose, flow)
	if err != nil {
		return Flow{}, nil, err
	}

	return flow, cookie(FlowCookieName, sealed, flow.Expires), nil
}

// OpenFlow authenticates the cookie value and checks the callback state and expiry.
func OpenFlow(keys Keys, sealed, state string, now time.Time) (Flow, error) {
	var flow Flow

	err := open(keys, sealed, flowPurpose, &flow)
	if err != nil || !now.Before(flow.Expires) || subtle.ConstantTimeCompare([]byte(flow.State), []byte(state)) != 1 {
		return Flow{}, ErrInvalid
	}

	return flow, nil
}
