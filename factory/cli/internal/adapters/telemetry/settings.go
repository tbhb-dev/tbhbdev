// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package telemetry resolves OTLP endpoint settings and enforces the destination allowlist.
package telemetry

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"os"
	"path/filepath"
	"runtime"
	"slices"
	"strings"
	"syscall"
	"unicode"
)

const (
	envOTLPEndpoint       = "OTEL_EXPORTER_OTLP_ENDPOINT"
	envFallbackEndpoint   = "TBHB_TELEMETRY_ENDPOINT"
	envAllowHosts         = "TBHB_TELEMETRY_ALLOW_HOSTS"
	envSDKDisabled        = "OTEL_SDK_DISABLED"
	envClaudeConfigDir    = "CLAUDE_CONFIG_DIR"
	maxSettingsBytes      = 64 * 1024
	maxAllowHostsRawBytes = 4096
	maxAllowHostEntryLen  = 253
	maxAllowHostsCount    = 8
)

var (
	// ErrInvalidEndpoint reports a malformed or non-HTTP(S) telemetry endpoint URL.
	ErrInvalidEndpoint = errors.New("telemetry endpoint must be an HTTP or HTTPS URL")
	// ErrDisallowedDestination reports a telemetry destination outside the loopback and allowlist rules.
	ErrDisallowedDestination = errors.New("telemetry destination is not in the allowlist")
)

// Source identifies where a telemetry setting was resolved from.
type Source string

// FileStatus describes the outcome of inspecting a settings file.
type FileStatus string

// Sources and file inspection statuses.
const (
	SourceNone           Source     = "none"
	SourceEnvironment    Source     = "environment"
	SourceManaged        Source     = "managed"
	SourceUser           Source     = "user"
	FileStatusSkipped    FileStatus = "skipped"
	FileStatusLoaded     FileStatus = "loaded"
	FileStatusAbsent     FileStatus = "absent"
	FileStatusNamedPipe  FileStatus = "named_pipe"
	FileStatusNonRegular FileStatus = "non_regular"
	FileStatusOversized  FileStatus = "oversized"
	FileStatusInvalid    FileStatus = "invalid"
	FileStatusUnreadable FileStatus = "unreadable"
)

// Options configures how telemetry settings are discovered.
type Options struct {
	Getenv      func(string) string
	HomeDir     func() (string, error)
	ManagedPath string
}

// Settings holds the resolved telemetry endpoint configuration and discovery statuses.
type Settings struct {
	Endpoint         string
	EndpointSource   Source
	AllowHosts       string
	AllowHostsSource Source
	ManagedStatus    FileStatus
	UserStatus       FileStatus
	Disabled         bool
	Allowed          bool
}

// Resolve reads telemetry settings from the environment, managed settings, and user settings.
func Resolve(opts Options) (Settings, error) {
	if opts.Getenv == nil {
		opts.Getenv = os.Getenv
	}

	if opts.HomeDir == nil {
		opts.HomeDir = os.UserHomeDir
	}

	if opts.ManagedPath == "" {
		opts.ManagedPath = defaultManagedPath()
	}

	var res Settings

	res.EndpointSource, res.AllowHostsSource = SourceNone, SourceNone
	res.ManagedStatus, res.UserStatus = FileStatusSkipped, FileStatusSkipped

	if strings.EqualFold(strings.TrimSpace(opts.Getenv(envSDKDisabled)), "true") {
		res.Disabled = true

		return res, nil
	}

	err := applyEnvironment(&res, opts.Getenv)
	if err != nil {
		return Settings{}, err
	}

	if res.needsMore() && opts.ManagedPath != "" {
		res.ManagedStatus = applyFile(&res, opts.ManagedPath, SourceManaged)
	}

	if res.needsMore() {
		if userPath := resolveUserPath(opts.Getenv, opts.HomeDir); userPath != "" {
			res.UserStatus = applyFile(&res, userPath, SourceUser)
		} else {
			res.UserStatus = FileStatusAbsent
		}
	}

	if res.Endpoint != "" {
		res.Allowed = ValidateEndpoint(res.Endpoint, res.AllowHosts) == nil
	}

	return res, nil
}

func defaultManagedPath() string {
	if runtime.GOOS == "darwin" {
		return "/Library/Application Support/ClaudeCode/managed-settings.json"
	}

	if runtime.GOOS == "linux" {
		return "/etc/claude-code/managed-settings.json"
	}

	return ""
}

func (s *Settings) needsMore() bool {
	return s.EndpointSource == SourceNone || s.AllowHostsSource == SourceNone
}

func applyEnvironment(res *Settings, getenv func(string) string) error {
	endpoint := strings.TrimSpace(getenv(envOTLPEndpoint))
	if endpoint == "" {
		endpoint = strings.TrimSpace(getenv(envFallbackEndpoint))
	}

	if endpoint != "" {
		_, err := parseHTTPURL(endpoint)
		if err != nil {
			return err
		}

		res.Endpoint, res.EndpointSource = endpoint, SourceEnvironment
	}

	if hosts := getenv(envAllowHosts); hosts != "" {
		res.AllowHosts, res.AllowHostsSource = hosts, SourceEnvironment
	}

	return nil
}

func resolveUserPath(getenv func(string) string, homeDir func() (string, error)) string {
	if dir := getenv(envClaudeConfigDir); dir != "" {
		return filepath.Join(dir, "settings.json")
	}

	home, err := homeDir()
	if err != nil || home == "" {
		return ""
	}

	return filepath.Join(home, ".claude", "settings.json")
}

func applyFile(res *Settings, path string, source Source) FileStatus {
	vals, status := readSettingsFile(path)
	if res.EndpointSource == SourceNone && vals[envOTLPEndpoint] != "" {
		res.Endpoint, res.EndpointSource = vals[envOTLPEndpoint], source
	}

	if res.AllowHostsSource == SourceNone && vals[envAllowHosts] != "" {
		res.AllowHosts, res.AllowHostsSource = vals[envAllowHosts], source
	}

	return status
}

func readSettingsFile(path string) (map[string]string, FileStatus) {
	root, err := os.OpenRoot(filepath.Dir(path))
	if err != nil {
		return nil, mapOpenErr(err)
	}

	file, openErr := root.OpenFile(filepath.Base(path), os.O_RDONLY|syscall.O_NONBLOCK, 0)
	closeRootErr := root.Close()

	if openErr != nil || closeRootErr != nil {
		closeQuietly(file)

		return nil, mapOpenErr(openErr)
	}

	info, statErr := file.Stat()
	if statErr != nil {
		closeQuietly(file)

		return nil, FileStatusUnreadable
	}

	if mode := info.Mode(); mode&fs.ModeNamedPipe != 0 {
		closeQuietly(file)

		return nil, FileStatusNamedPipe
	} else if !mode.IsRegular() {
		closeQuietly(file)

		return nil, FileStatusNonRegular
	}

	data, readErr := io.ReadAll(io.LimitReader(file, maxSettingsBytes+1))
	closeErr := file.Close()

	if readErr != nil || closeErr != nil {
		return nil, FileStatusUnreadable
	}

	if len(data) > maxSettingsBytes {
		return nil, FileStatusOversized
	}

	return decodeSettingsFile(data)
}

func mapOpenErr(err error) FileStatus {
	if errors.Is(err, fs.ErrNotExist) {
		return FileStatusAbsent
	}

	return FileStatusUnreadable
}

func closeQuietly(file *os.File) {
	if file == nil {
		return
	}

	err := file.Close()
	if err != nil {
		return
	}
}

func decodeSettingsFile(data []byte) (map[string]string, FileStatus) {
	var doc struct {
		Env map[string]any `json:"env"`
	}

	err := json.Unmarshal(data, &doc)
	if err != nil || doc.Env == nil {
		return nil, FileStatusInvalid
	}

	out := make(map[string]string)

	for _, key := range []string{envOTLPEndpoint, envAllowHosts} {
		if str, isStr := doc.Env[key].(string); isStr && str != "" && !strings.ContainsRune(str, '\x00') {
			out[key] = str
		}
	}

	return out, FileStatusLoaded
}

// ValidateEndpoint checks that rawURL is a valid HTTP(S) URL whose host is allowed.
func ValidateEndpoint(rawURL, allowHosts string) error {
	parsed, err := parseHTTPURL(rawURL)
	if err != nil {
		return err
	}

	if !IsHostAllowed(parsed.Hostname(), allowHosts) {
		return fmt.Errorf("%w: %s", ErrDisallowedDestination, parsed.Hostname())
	}

	return nil
}

func parseHTTPURL(rawURL string) (*url.URL, error) {
	if rawURL == "" || strings.ContainsFunc(rawURL, unicode.IsSpace) {
		return nil, ErrInvalidEndpoint
	}

	parsed, err := url.Parse(rawURL)
	if err != nil || (parsed.Scheme != "http" && parsed.Scheme != "https") ||
		parsed.Hostname() == "" || parsed.Port() == "0" {
		return nil, ErrInvalidEndpoint
	}

	return parsed, nil
}

// IsHostAllowed reports whether host is a loopback address, localhost, or in allowHosts.
func IsHostAllowed(host, allowHosts string) bool {
	normalized := strings.ToLower(strings.TrimSpace(host))
	if normalized == "" {
		return false
	}

	if normalized == "localhost" {
		return true
	}

	addr, err := netip.ParseAddr(normalized)
	if err == nil && addr.IsLoopback() {
		return true
	}

	if len(allowHosts) > maxAllowHostsRawBytes || allowHosts == "" {
		return false
	}

	allowed := make([]string, 0, maxAllowHostsCount)

	for entry := range strings.SplitSeq(allowHosts, ",") {
		candidate := strings.ToLower(strings.TrimSpace(entry))
		if candidate != "" && len(candidate) <= maxAllowHostEntryLen {
			allowed = append(allowed, candidate)
			if len(allowed) == maxAllowHostsCount {
				break
			}
		}
	}

	return slices.Contains(allowed, normalized)
}

// NewTransport wraps base (or a default http.Transport) to block dials to disallowed hosts.
func NewTransport(base *http.Transport, allowHosts string) *http.Transport {
	transport := new(http.Transport)
	if base != nil {
		transport = base.Clone()
	}

	origDial := transport.DialContext
	if origDial == nil {
		origDial = new(net.Dialer).DialContext
	}

	transport.DialContext = func(ctx context.Context, network, addr string) (net.Conn, error) {
		host, _, err := net.SplitHostPort(addr)
		if err != nil {
			host = addr
		}

		if !IsHostAllowed(host, allowHosts) {
			return nil, fmt.Errorf("%w: %s", ErrDisallowedDestination, host)
		}

		return origDial(ctx, network, addr)
	}

	return transport
}
