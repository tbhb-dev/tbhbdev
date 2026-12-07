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
	envOTLPEndpoint     = "OTEL_EXPORTER_OTLP_ENDPOINT"
	envFallbackEndpoint = "TBHB_TELEMETRY_ENDPOINT"
	envAllowHosts       = "TBHB_TELEMETRY_ALLOW_HOSTS"
	envSDKDisabled      = "OTEL_SDK_DISABLED"
	envClaudeConfigDir  = "CLAUDE_CONFIG_DIR"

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

const (
	// SourceNone indicates no source supplied the setting.
	SourceNone Source = "none"
	// SourceEnvironment indicates the setting came from process environment variables.
	SourceEnvironment Source = "environment"
	// SourceManaged indicates the setting came from the host's managed settings file.
	SourceManaged Source = "managed"
	// SourceUser indicates the setting came from the user's Claude settings file.
	SourceUser Source = "user"
)

// FileStatus describes the outcome of inspecting a settings file.
type FileStatus string

const (
	// FileStatusSkipped indicates the file was not inspected because telemetry is off or all keys were resolved.
	FileStatusSkipped FileStatus = "skipped"
	// FileStatusLoaded indicates the file was a valid regular JSON settings file within the size limit.
	FileStatusLoaded FileStatus = "loaded"
	// FileStatusAbsent indicates the settings file does not exist.
	FileStatusAbsent FileStatus = "absent"
	// FileStatusNamedPipe indicates the settings path is a FIFO and was skipped without blocking.
	FileStatusNamedPipe FileStatus = "named_pipe"
	// FileStatusNonRegular indicates the settings path is not a regular file.
	FileStatusNonRegular FileStatus = "non_regular"
	// FileStatusOversized indicates the settings file exceeded the 64 KiB read limit.
	FileStatusOversized FileStatus = "oversized"
	// FileStatusInvalid indicates the settings file could not be decoded as a settings object.
	FileStatusInvalid FileStatus = "invalid"
	// FileStatusUnreadable indicates the settings file could not be opened or read.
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
	getenv := opts.Getenv
	if getenv == nil {
		getenv = os.Getenv
	}

	homeDir := opts.HomeDir
	if homeDir == nil {
		homeDir = os.UserHomeDir
	}

	managedPath := opts.ManagedPath
	if managedPath == "" {
		managedPath = defaultManagedPath()
	}

	var res Settings

	res.EndpointSource = SourceNone
	res.AllowHostsSource = SourceNone
	res.ManagedStatus = FileStatusSkipped
	res.UserStatus = FileStatusSkipped

	if strings.EqualFold(strings.TrimSpace(getenv(envSDKDisabled)), "true") {
		res.Disabled = true

		return res, nil
	}

	err := applyEnvironment(&res, getenv)
	if err != nil {
		return Settings{}, err
	}

	if res.needsMore() && managedPath != "" {
		var vals map[string]string

		vals, res.ManagedStatus = readSettingsFile(managedPath)
		res.applyValues(vals, SourceManaged)
	}

	if res.needsMore() {
		userPath := resolveUserPath(getenv, homeDir)
		if userPath != "" {
			var vals map[string]string

			vals, res.UserStatus = readSettingsFile(userPath)
			res.applyValues(vals, SourceUser)
		} else {
			res.UserStatus = FileStatusAbsent
		}
	}

	if res.Endpoint != "" {
		res.Allowed = ValidateEndpoint(res.Endpoint, res.AllowHosts) == nil
	}

	return res, nil
}

func (s *Settings) needsMore() bool {
	return s.EndpointSource == SourceNone || s.AllowHostsSource == SourceNone
}

func (s *Settings) applyValues(vals map[string]string, source Source) {
	if s.EndpointSource == SourceNone {
		endpoint := vals[envOTLPEndpoint]
		if endpoint != "" {
			s.Endpoint = endpoint
			s.EndpointSource = source
		}
	}

	if s.AllowHostsSource == SourceNone {
		hosts := vals[envAllowHosts]
		if hosts != "" {
			s.AllowHosts = hosts
			s.AllowHostsSource = source
		}
	}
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

		res.Endpoint = endpoint
		res.EndpointSource = SourceEnvironment
	}

	hosts := getenv(envAllowHosts)
	if hosts != "" {
		res.AllowHosts = hosts
		res.AllowHostsSource = SourceEnvironment
	}

	return nil
}

func defaultManagedPath() string {
	switch runtime.GOOS {
	case "darwin":
		return "/Library/Application Support/ClaudeCode/managed-settings.json"
	case "linux":
		return "/etc/claude-code/managed-settings.json"
	default:
		return ""
	}
}

func resolveUserPath(getenv func(string) string, homeDir func() (string, error)) string {
	dir := getenv(envClaudeConfigDir)
	if dir != "" {
		return filepath.Join(dir, "settings.json")
	}

	home, err := homeDir()
	if err != nil || home == "" {
		return ""
	}

	return filepath.Join(home, ".claude", "settings.json")
}

func openSettingsFile(path string) (*os.File, FileStatus) {
	root, err := os.OpenRoot(filepath.Dir(path))
	if err != nil {
		if errors.Is(err, fs.ErrNotExist) {
			return nil, FileStatusAbsent
		}

		return nil, FileStatusUnreadable
	}

	file, openErr := root.OpenFile(filepath.Base(path), os.O_RDONLY|syscall.O_NONBLOCK, 0)
	closeRootErr := root.Close()

	if openErr != nil {
		if errors.Is(openErr, fs.ErrNotExist) {
			return nil, FileStatusAbsent
		}

		return nil, FileStatusUnreadable
	}

	if closeRootErr != nil {
		closeQuietly(file)

		return nil, FileStatusUnreadable
	}

	return file, FileStatusLoaded
}

func readSettingsFile(path string) (map[string]string, FileStatus) {
	file, openStatus := openSettingsFile(path)
	if openStatus != FileStatusLoaded {
		return nil, openStatus
	}

	info, statErr := file.Stat()
	if statErr != nil {
		closeQuietly(file)

		return nil, FileStatusUnreadable
	}

	mode := info.Mode()
	if mode&fs.ModeNamedPipe != 0 {
		closeQuietly(file)

		return nil, FileStatusNamedPipe
	}

	if !mode.IsRegular() {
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
		raw, present := doc.Env[key]
		if !present {
			continue
		}

		str, isStr := raw.(string)
		if isStr && str != "" && !strings.ContainsRune(str, '\x00') {
			out[key] = str
		}
	}

	return out, FileStatusLoaded
}

func closeQuietly(file *os.File) {
	err := file.Close()
	if err != nil {
		return
	}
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
	if err != nil {
		return nil, ErrInvalidEndpoint
	}

	if parsed.Scheme != "http" && parsed.Scheme != "https" {
		return nil, ErrInvalidEndpoint
	}

	if parsed.Hostname() == "" || parsed.Port() == "0" {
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
	var transport *http.Transport
	if base != nil {
		transport = base.Clone()
	} else {
		transport = new(http.Transport)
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
