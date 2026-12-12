// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package telemetry resolves OTLP endpoint settings and exports command spans and logs.
//
// # Production callers
//
// factory/agent-capacity/internal/cli, factory/api/internal/cli,
// factory/deploy/cmd/tbhbdev-deploy, factory/github-metrics/internal/cli.
//
// # Test callers
//
// factory/support/telemetry.
//
// # Planned consumers
//
// The tbhbdev-next command boundary, including ported hooks and agent launch,
// and the event service and loop workers.
package telemetry

import (
	"encoding/json"
	"errors"
	"io"
	"io/fs"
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
	sourceNone            = "none"
	maxSettingsBytes      = 64 * 1024
	maxAllowHostsRawBytes = 4096
	maxAllowHostEntryLen  = 253
	maxAllowHostsCount    = 8
)

// ErrInvalidEndpoint reports a malformed or non-HTTP(S) telemetry endpoint URL.
var ErrInvalidEndpoint = errors.New("telemetry endpoint must be an HTTP or HTTPS URL")

// FileStatus describes the outcome of inspecting a settings file.
type FileStatus string

// File inspection statuses.
const (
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
	EndpointSource   string
	AllowHosts       string
	AllowHostsSource string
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

	res.EndpointSource, res.AllowHostsSource = sourceNone, sourceNone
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
		res.ManagedStatus = res.applyFile(opts.ManagedPath, "managed")
	}

	if res.needsMore() {
		if userPath := resolveUserPath(opts.Getenv, opts.HomeDir); userPath != "" {
			res.UserStatus = res.applyFile(userPath, "user")
		} else {
			res.UserStatus = FileStatusAbsent
		}
	}

	if res.Endpoint != "" {
		res.Allowed = isEndpointAllowed(res.Endpoint, res.AllowHosts)
	}

	return res, nil
}

func isEndpointAllowed(rawURL, allowHosts string) bool {
	parsed, err := parseHTTPURL(rawURL)

	return err == nil && IsHostAllowed(parsed.Hostname(), allowHosts)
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

func (s *Settings) needsMore() bool {
	return s.EndpointSource == sourceNone || s.AllowHostsSource == sourceNone
}

func (s *Settings) applyFile(path, source string) FileStatus {
	vals, status := readSettingsFile(path)
	if s.EndpointSource == sourceNone && vals[envOTLPEndpoint] != "" {
		s.Endpoint, s.EndpointSource = vals[envOTLPEndpoint], source
	}

	if s.AllowHostsSource == sourceNone && vals[envAllowHosts] != "" {
		s.AllowHosts, s.AllowHostsSource = vals[envAllowHosts], source
	}

	return status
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

		res.Endpoint, res.EndpointSource = endpoint, "environment"
	}

	if hosts := getenv(envAllowHosts); hosts != "" {
		res.AllowHosts, res.AllowHostsSource = hosts, "environment"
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

func readSettingsFile(path string) (map[string]string, FileStatus) {
	root, err := os.OpenRoot(filepath.Dir(path))
	if err != nil {
		if errors.Is(err, fs.ErrNotExist) {
			return nil, FileStatusAbsent
		}

		return nil, FileStatusUnreadable
	}

	file, openErr := root.OpenFile(filepath.Base(path), os.O_RDONLY|syscall.O_NONBLOCK, 0)
	closeRootErr := root.Close()

	if openErr != nil || closeRootErr != nil {
		closeQuietly(file)

		if errors.Is(openErr, fs.ErrNotExist) {
			return nil, FileStatusAbsent
		}

		return nil, FileStatusUnreadable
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
