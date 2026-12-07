// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command releaseverify checks the four release assets in a directory against
// their SHA-256 manifest: the digest, the executable format, the CPU, and the
// stamped version. It reads the files and runs none of them, so it works on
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
	"path/filepath"
	"strings"
)

const (
	manifestName = "SHA256SUMS"
	exitFailure  = 1
	exitUsage    = 2
)

type asset struct{ goos, goarch string }

func (a asset) name() string { return "tbhbdev-next_" + a.goos + "_" + a.goarch }

var assets = []asset{{"linux", "amd64"}, {"linux", "arm64"}, {"darwin", "amd64"}, {"darwin", "arm64"}}

func main() {
	os.Exit(run(os.Args[1:], os.Stderr))
}

func run(args []string, stderr io.Writer) int {
	if len(args) != 2 || args[1] == "" {
		fmt.Fprintln(stderr, "usage: releaseverify DIR VERSION")

		return exitUsage
	}

	if err := verify(args[0], args[1]); err != nil {
		fmt.Fprintln(stderr, err)

		return exitFailure
	}

	return 0
}

// verify checks every asset and the manifest, and reports all failures.
func verify(dir, version string) error {
	manifest, err := os.ReadFile(filepath.Join(dir, manifestName))
	if err != nil {
		return err
	}

	digests := map[string]string{}

	for line := range strings.SplitSeq(strings.TrimSpace(string(manifest)), "\n") {
		if digest, name, ok := strings.Cut(line, "  "); ok {
			digests[name] = digest
		}
	}

	var errs []error

	for _, a := range assets {
		if err := verifyAsset(dir, a, digests[a.name()], version); err != nil {
			errs = append(errs, fmt.Errorf("%s: %w", a.name(), err))
		}

		delete(digests, a.name())
	}

	for name := range digests {
		errs = append(errs, fmt.Errorf("%s is not in %s of this release", name, manifestName))
	}

	return errors.Join(errs...)
}

func verifyAsset(dir string, a asset, want, version string) error {
	data, err := os.ReadFile(filepath.Join(dir, a.name()))
	if err != nil {
		return err
	}

	sum := sha256.Sum256(data)
	if got := hex.EncodeToString(sum[:]); got != want {
		return fmt.Errorf("digest %s does not match the manifest's %q", got, want)
	}

	if err := checkCPU(data, a); err != nil {
		return err
	}

	if !bytes.Contains(data, []byte(version)) {
		return fmt.Errorf("stamp %q not found", version)
	}

	return nil
}

// checkCPU parses the executable and compares its format and CPU to the asset's.
func checkCPU(data []byte, a asset) error {
	if a.goos == "linux" {
		file, err := elf.NewFile(bytes.NewReader(data))
		if err != nil {
			return err
		}

		want := map[string]elf.Machine{"amd64": elf.EM_X86_64, "arm64": elf.EM_AARCH64}[a.goarch]
		if file.Class != elf.ELFCLASS64 || file.Machine != want {
			return fmt.Errorf("cpu %v %v, want 64-bit %v", file.Class, file.Machine, want)
		}

		return nil
	}

	file, err := macho.NewFile(bytes.NewReader(data))
	if err != nil {
		return err
	}

	want := map[string]macho.Cpu{"amd64": macho.CpuAmd64, "arm64": macho.CpuArm64}[a.goarch]
	if file.Cpu != want || file.Type != macho.TypeExec {
		return fmt.Errorf("cpu %v type %v, want %v executable", file.Cpu, file.Type, want)
	}

	return nil
}
