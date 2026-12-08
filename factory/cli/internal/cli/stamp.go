// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"runtime/debug"
	"strings"
	"syscall"
)

const (
	runLogEnv      = "TBHBDEV_RUN_LOG"
	runStampDirEnv = "TBHBDEV_RUN_STAMP_DIR"
	stampDirMode   = 0o700
	stampFileMode  = 0o600
	buildKeyLen    = 16
	unknownValue   = "unknown"
)

var stampWord = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_-]*$`)

func isTwoWordCommand(word string) bool {
	switch word {
	case "agent", "brief", "host", "identity", "issue", "monorepo", "pr", "repo", "review":
		return true
	default:
		return false
	}
}

func stampKind(args []string) string {
	if len(args) == 0 || !stampWord.MatchString(args[0]) {
		return ""
	}

	first := args[0]
	if isTwoWordCommand(first) && len(args) > 1 && stampWord.MatchString(args[1]) {
		return first + " " + args[1]
	}

	return first
}

func buildKey(ver, rev, exe string) string {
	sum := sha256.Sum256([]byte(ver + "\x00" + rev + "\x00" + exe))

	return hex.EncodeToString(sum[:])[:buildKeyLen]
}

func claimGoMarker(stampDir, markerName string) bool {
	mkdirErr := os.MkdirAll(stampDir, stampDirMode)
	if mkdirErr != nil {
		return false
	}

	root, err := os.OpenRoot(stampDir)
	if err != nil {
		return false
	}

	markerFile, openErr := root.OpenFile(markerName, os.O_WRONLY|os.O_CREATE|os.O_EXCL, stampFileMode)
	rootCloseErr := root.Close()

	if openErr != nil {
		return false
	}

	fileCloseErr := markerFile.Close()

	return rootCloseErr == nil && fileCloseErr == nil
}

func appendRunLog(logPath, line string) {
	logRoot, err := os.OpenRoot(filepath.Dir(logPath))
	if err != nil {
		return
	}

	logFile, openErr := logRoot.OpenFile(
		filepath.Base(logPath),
		os.O_WRONLY|os.O_CREATE|os.O_APPEND|syscall.O_NOFOLLOW,
		stampFileMode,
	)
	rootCloseErr := logRoot.Close()

	if openErr != nil || rootCloseErr != nil {
		if logFile != nil {
			closeErr := logFile.Close()
			if closeErr != nil {
				return
			}
		}

		return
	}

	_, writeErr := io.WriteString(logFile, line)
	closeErr := logFile.Close()

	if writeErr != nil || closeErr != nil {
		return
	}
}

func buildCommit() string {
	info, ok := debug.ReadBuildInfo()
	if !ok {
		return unknownValue
	}

	for _, setting := range info.Settings {
		if setting.Key == "vcs.revision" && setting.Value != "" {
			return setting.Value
		}
	}

	return unknownValue
}

// processEnv reads the two variables the stamp uses from the process.
func processEnv(key string) string {
	switch key {
	case runLogEnv:
		return os.Getenv(runLogEnv)
	case runStampDirEnv:
		return os.Getenv(runStampDirEnv)
	default:
		return ""
	}
}

func recordStamp(args []string, getenv func(string) string) {
	if getenv == nil {
		getenv = processEnv
	}

	logPath := getenv(runLogEnv)
	stampDir := getenv(runStampDirEnv)

	if logPath == "" || stampDir == "" {
		return
	}

	kind := stampKind(args)
	if kind == "" {
		return
	}

	ver := version
	if ver == "" {
		ver = "dev"
	}

	rev := buildCommit()

	exe, err := os.Executable()
	if err != nil || exe == "" {
		exe = unknownValue
	}

	markerName := "go." + strings.ReplaceAll(kind, " ", ".") + "." + buildKey(ver, rev, exe)
	if !claimGoMarker(stampDir, markerName) {
		return
	}

	line := fmt.Sprintf("go-build: kind=%s version=%s commit=%s executable=%s\n", kind, ver, rev, exe)
	appendRunLog(logPath, line)
}
