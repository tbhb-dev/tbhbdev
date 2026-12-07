// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package telemetry discovers the collector settings for the CLI.
package telemetry

import (
	"encoding/json"
	"io"
	"net/netip"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"unicode"
)

const (
	endpointEnv = "OTEL_EXPORTER_OTLP_ENDPOINT"
	allowEnv    = "TBHB_TELEMETRY_ALLOW_HOSTS"

	settingsLimit  = 64 * 1024
	allowlistLimit = 4096
	hostLimit      = 253
	hostCount      = 8
)

type settings struct {
	endpoint string
	hosts    string
}

// Discover returns the approved telemetry endpoint, or an empty string when telemetry is unavailable.
func Discover(getenv func(string) string, managedPath string) string {
	if strings.EqualFold(getenv("OTEL_SDK_DISABLED"), "true") {
		return ""
	}

	resolved := settings{
		endpoint: strings.TrimSpace(getenv(endpointEnv)),
		hosts:    getenv(allowEnv),
	}
	if resolved.endpoint == "" {
		resolved.endpoint = strings.TrimSpace(getenv("TBHB_TELEMETRY_ENDPOINT"))
	}

	resolved.fillFrom(managedPath)

	if resolved.endpoint == "" || resolved.hosts == "" {
		dir := getenv("CLAUDE_CONFIG_DIR")
		if dir == "" {
			if home := getenv("HOME"); home != "" {
				dir = filepath.Join(home, ".claude")
			}
		}

		if dir != "" {
			resolved.fillFrom(filepath.Join(dir, "settings.json"))
		}
	}

	if !allowed(resolved.endpoint, resolved.hosts) {
		return ""
	}

	return resolved.endpoint
}

func (s *settings) fillFrom(path string) {
	if path == "" || (s.endpoint != "" && s.hosts != "") {
		return
	}

	// Inspect the opened descriptor so a settings path replaced with a FIFO cannot block startup.
	file, err := os.OpenFile(filepath.Clean(path), os.O_RDONLY|syscall.O_NONBLOCK, 0)
	if err != nil {
		return
	}
	defer file.Close() //nolint:errcheck // Closing a read-only file cannot change the settings already read.

	info, err := file.Stat()
	if err != nil || !info.Mode().IsRegular() {
		return
	}

	data, err := io.ReadAll(io.LimitReader(file, settingsLimit+1))
	if err != nil || len(data) > settingsLimit {
		return
	}

	var document struct {
		Env map[string]json.RawMessage `json:"env"`
	}

	err = json.Unmarshal(data, &document)
	if err != nil {
		return
	}

	if s.endpoint == "" {
		s.endpoint = strings.TrimSpace(settingValue(document.Env[endpointEnv]))
	}

	if s.hosts == "" {
		s.hosts = settingValue(document.Env[allowEnv])
	}
}

func settingValue(raw json.RawMessage) string {
	var value string

	err := json.Unmarshal(raw, &value)
	if err != nil || strings.ContainsRune(value, 0) {
		return ""
	}

	return value
}

func allowed(endpoint, hosts string) bool {
	parsed, err := url.Parse(endpoint)
	if err != nil || (parsed.Scheme != "http" && parsed.Scheme != "https") ||
		strings.ContainsFunc(endpoint, unicode.IsSpace) {
		return false
	}

	host := strings.ToLower(parsed.Hostname())
	if host == "" {
		return false
	}

	if port := parsed.Port(); port != "" {
		number, portErr := strconv.ParseUint(port, 10, 16)
		if portErr != nil || number == 0 {
			return false
		}
	}

	return allowedHost(host, hosts)
}

func allowedHost(host, hosts string) bool {
	address, err := netip.ParseAddr(host)
	if host == "localhost" || (err == nil && address.IsLoopback()) {
		return true
	}

	if len(hosts) > allowlistLimit {
		return false
	}

	count := 0

	for entry := range strings.SplitSeq(hosts, ",") {
		entry = strings.TrimSpace(entry)
		if len(entry) == 0 || len(entry) > hostLimit {
			continue
		}

		if strings.ToLower(entry) == host {
			return true
		}

		count++
		if count == hostCount {
			break
		}
	}

	return false
}
