// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package session seals browser sessions into host-only cookies.
package session

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"time"
)

// CookieName carries the __Host- prefix, so a browser keeps the cookie on the
// host that set it and sends it over HTTPS only.
const CookieName = "__Host-session"

// ErrInvalid reports a sealed cookie that failed validation.
var ErrInvalid = errors.New("invalid session")

// Session is what a cookie holds.
type Session struct {
	Expires time.Time `json:"expires"`
	ID      string    `json:"id"`
	UserID  string    `json:"userId"`
	Login   string    `json:"login"`
}

// Keys are AES-256 keys by ID. The first key seals; every key opens.
type Keys struct{ list []key }

type key struct {
	aead cipher.AEAD
	id   string
}

// LoadKeys reads a secret file of "id:hex" lines, 32 bytes of hex each.
func LoadKeys(path string) (Keys, error) {
	raw, readErr := os.ReadFile(filepath.Clean(path))
	if readErr != nil {
		return Keys{list: nil}, fmt.Errorf("read session keys: %w", readErr)
	}

	var list []key

	for line := range strings.Lines(string(raw)) {
		keyID, secret, found := strings.Cut(strings.TrimSpace(line), ":")
		if !found || keyID == "" || strings.Contains(keyID, ".") {
			return Keys{list: nil}, fmt.Errorf("session key line must be id:hex: %w", ErrInvalid)
		}

		aead, aeadErr := newAEAD(secret)
		if aeadErr != nil {
			return Keys{list: nil}, fmt.Errorf("session key %q: %w", keyID, aeadErr)
		}

		list = append(list, key{id: keyID, aead: aead})
	}

	if len(list) == 0 {
		return Keys{list: nil}, fmt.Errorf("no session keys: %w", ErrInvalid)
	}

	return Keys{list: list}, nil
}

func newAEAD(secret string) (cipher.AEAD, error) {
	raw, err := hex.DecodeString(secret)
	if err != nil {
		return nil, fmt.Errorf("invalid key hex: %w", ErrInvalid)
	}

	const aes256KeySize = 32

	if len(raw) != aes256KeySize {
		return nil, fmt.Errorf("want a 32-byte key: %w", ErrInvalid)
	}

	block, blockErr := aes.NewCipher(raw)
	if blockErr != nil {
		return nil, fmt.Errorf("new cipher: %w", blockErr)
	}

	aead, gcmErr := cipher.NewGCM(block)
	if gcmErr != nil {
		return nil, fmt.Errorf("new gcm: %w", gcmErr)
	}

	return aead, nil
}

// SealTokens encrypts each token with the active key and binds it to the session ID.
func (keys Keys) SealTokens(sessionID, access, refresh string) (string, []byte, []byte) {
	active := keys.list[0]
	sealToken := func(token string) []byte {
		nonce := make([]byte, active.aead.NonceSize())
		rand.Read(nonce) // crypto/rand.Read always fills the buffer.

		return active.aead.Seal(nonce, nonce, []byte(token), []byte(sessionID))
	}

	return active.id, sealToken(access), sealToken(refresh)
}

// OpenToken decrypts a token sealed for the given session and key IDs.
func (keys Keys) OpenToken(sessionID, keyID string, sealed []byte) (string, error) {
	plain, err := keys.openBytes(keyID, sealed, sessionID)

	return string(plain), err
}

// Seal encrypts the session under the first key as "id.base64url(nonce+data)".
// The key ID is the associated data, so a swapped ID fails to open.
func Seal(keys Keys, s Session) (string, error) {
	return seal(keys, "", s)
}

func seal(keys Keys, purpose string, payload any) (string, error) {
	plain, err := json.Marshal(payload)
	if err != nil {
		return "", fmt.Errorf("marshal cookie: %w", err)
	}

	active := keys.list[0]
	nonce := make([]byte, active.aead.NonceSize())

	_, err = rand.Read(nonce)
	if err != nil {
		return "", fmt.Errorf("read nonce: %w", err)
	}

	sealed := active.aead.Seal(nonce, nonce, plain, []byte(purpose+active.id))

	return active.id + "." + base64.RawURLEncoding.EncodeToString(sealed), nil
}

// Open decrypts a sealed session and refuses one that expired before now.
func Open(keys Keys, sealed string, now time.Time) (Session, error) {
	var opened Session

	err := open(keys, sealed, "", &opened)
	if err != nil || !now.Before(opened.Expires) {
		return Session{}, ErrInvalid
	}

	return opened, nil
}

func open(keys Keys, sealed, purpose string, payload any) error {
	keyID, body, _ := strings.Cut(sealed, ".")

	data, err := base64.RawURLEncoding.DecodeString(body)
	if err != nil {
		return ErrInvalid
	}

	plain, err := keys.openBytes(keyID, data, purpose+keyID)
	if err != nil || json.Unmarshal(plain, payload) != nil {
		return ErrInvalid
	}

	return nil
}

func (keys Keys) openBytes(keyID string, data []byte, associated string) ([]byte, error) {
	index := slices.IndexFunc(keys.list, func(k key) bool { return k.id == keyID })
	if index < 0 || len(data) < keys.list[index].aead.NonceSize() {
		return nil, ErrInvalid
	}

	size := keys.list[index].aead.NonceSize()

	plain, err := keys.list[index].aead.Open(nil, data[:size], data[size:], []byte(associated))
	if err != nil {
		return nil, ErrInvalid
	}

	return plain, nil
}

// Cookie wraps a sealed session in a host-only cookie.
func Cookie(sealed string, expires time.Time) *http.Cookie {
	return cookie(CookieName, sealed, expires)
}

func cookie(name, sealed string, expires time.Time) *http.Cookie {
	return &http.Cookie{
		Name:     name,
		Value:    sealed,
		Path:     "/",
		Expires:  expires,
		Secure:   true,
		HttpOnly: true,
		SameSite: http.SameSiteLaxMode,
	}
}

// ParseSetCookie returns the sealed value of a Set-Cookie header and refuses
// one that is not host-only: a wrong name, a Domain, a Path other than "/", or
// a missing Secure, HttpOnly or SameSite=Lax.
func ParseSetCookie(header string) (string, error) {
	cookie, err := http.ParseSetCookie(header)
	if err != nil {
		return "", fmt.Errorf("parse set-cookie: %w", err)
	}

	if cookie.Name != CookieName || cookie.Domain != "" || cookie.Path != "/" ||
		!cookie.Secure || !cookie.HttpOnly || cookie.SameSite != http.SameSiteLaxMode {
		return "", fmt.Errorf("cookie %q is not host-only: %w", cookie.Name, ErrInvalid)
	}

	return cookie.Value, nil
}
