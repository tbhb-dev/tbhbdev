// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command releaseverify checks the four release assets in a directory against
// their SHA-256 manifest: the digest, the executable format, the CPU, and the
// stamped version and commit. It reads the files, so it works on
// any platform.
package main

import (
	"bytes"
	"crypto/sha256"
	"debug/elf"
	"debug/macho"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"strings"
)

const (
	manifestName = "SHA256SUMS"
	exitFailure  = 1
	exitUsage    = 2
	argCount     = 3
)

var (
	errUsage    = errors.New("usage: releaseverify DIR VERSION COMMIT")
	errDigest   = errors.New("digest does not match the manifest")
	errCPU      = errors.New("wrong format or cpu")
	errStamp    = errors.New("expected one matching version and commit stamp")
	errUnlisted = errors.New("not an asset of this release")
)

// asset is one release file and the format and CPU it must have, as identify
// reports them.
type asset struct {
	name     string
	identity string
}

func assets() []asset {
	return []asset{
		{"tbhbdev-next_linux_amd64", "elf ELFCLASS64 EM_X86_64"},
		{"tbhbdev-next_linux_arm64", "elf ELFCLASS64 EM_AARCH64"},
		{"tbhbdev-next_darwin_amd64", "macho Exec CpuAmd64"},
		{"tbhbdev-next_darwin_arm64", "macho Exec CpuArm64"},
	}
}

func main() {
	os.Exit(run(os.Args[1:], os.Stderr))
}

func run(args []string, stderr io.Writer) int {
	err := errUsage

	if len(args) == argCount {
		values := [argCount]string(args)
		err = verify(values[0], values[1], values[2])
	}

	if err == nil {
		return 0
	}

	code := exitFailure
	if errors.Is(err, errUsage) {
		code = exitUsage
	}

	_, writeErr := fmt.Fprintln(stderr, err)
	if writeErr != nil {
		return exitFailure
	}

	return code
}

// verify checks every asset and the manifest, and reports all failures.
func verify(dir, version, commit string) (err error) {
	if version == "" || commit == "" {
		return errUsage
	}

	root, err := os.OpenRoot(dir)
	if err != nil {
		return fmt.Errorf("open %s: %w", dir, err)
	}

	defer func() { err = errors.Join(err, root.Close()) }()

	manifest, err := root.ReadFile(manifestName)
	if err != nil {
		return fmt.Errorf("read the manifest: %w", err)
	}

	digests := map[string]string{}

	for line := range strings.SplitSeq(strings.TrimSpace(string(manifest)), "\n") {
		digest, name, ok := strings.Cut(line, "  ")
		if ok {
			digests[name] = digest
		}
	}

	var errs []error

	stamp := fmt.Appendf(nil, "TBHB_VERSION=%s;TBHB_COMMIT=%s;", version, commit)

	for _, target := range assets() {
		err = verifyAsset(root, target, digests[target.name], stamp)
		if err != nil {
			errs = append(errs, fmt.Errorf("%s: %w", target.name, err))
		}

		delete(digests, target.name)
	}

	for name := range digests {
		errs = append(errs, fmt.Errorf("%s in %s: %w", name, manifestName, errUnlisted))
	}

	return errors.Join(errs...)
}

func verifyAsset(root *os.Root, target asset, want string, stamp []byte) error {
	data, err := root.ReadFile(target.name)
	if err != nil {
		return fmt.Errorf("read: %w", err)
	}

	sum := sha256.Sum256(data)

	got := hex.EncodeToString(sum[:])
	if got != want {
		return fmt.Errorf("%w: got %s, want %q", errDigest, got, want)
	}

	got, err = identify(data)
	if err != nil {
		return err
	}

	if got != target.identity {
		return fmt.Errorf("%w: got %q, want %q", errCPU, got, target.identity)
	}

	if bytes.Count(data, stamp) != 1 {
		return fmt.Errorf("%w: %q", errStamp, stamp)
	}

	return nil
}

// identify names the format and CPU of an executable, as "elf CLASS MACHINE" or
// "macho TYPE CPU".
func identify(data []byte) (string, error) {
	file, elfErr := elf.NewFile(bytes.NewReader(data))
	if elfErr == nil {
		return fmt.Sprintf("elf %v %v", file.Class, file.Machine), nil
	}

	obj, machoErr := macho.NewFile(bytes.NewReader(data))
	if machoErr == nil {
		return fmt.Sprintf("macho %v %v", obj.Type, obj.Cpu), nil
	}

	return "", fmt.Errorf("%w: %w", errCPU, errors.Join(elfErr, machoErr))
}
