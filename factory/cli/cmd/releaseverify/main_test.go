// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"crypto/sha256"
	"debug/elf"
	"debug/macho"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"os"
	"slices"
	"strings"
	"testing"
)

const (
	stamp  = "1.2.3-test"
	commit = "abcdef0123456789abcdef0123456789abcdef01"
	marker = "TBHB_VERSION=" + stamp + ";TBHB_COMMIT=" + commit + ";"
)

const (
	linuxAMD64  = "tbhbdev-next_linux_amd64"
	linuxARM64  = "tbhbdev-next_linux_arm64"
	darwinAMD64 = "tbhbdev-next_darwin_amd64"
	darwinARM64 = "tbhbdev-next_darwin_arm64"
)

// fake returns the smallest valid ELF or Mach-O 64-bit header for an asset,
// followed by the stamp.
func fake(name string) []byte {
	machines := map[string]elf.Machine{linuxAMD64: elf.EM_X86_64, linuxARM64: elf.EM_AARCH64}
	cpus := map[string]macho.Cpu{darwinAMD64: macho.CpuAmd64, darwinARM64: macho.CpuArm64}

	machine, isELF := machines[name]
	if !isELF {
		header := make([]byte, 0, 32+len(marker))
		for _, word := range []uint32{macho.Magic64, uint32(cpus[name]), 0, uint32(macho.TypeExec), 0, 0, 0, 0} {
			header = binary.LittleEndian.AppendUint32(header, word)
		}

		return append(header, marker...)
	}

	header := make([]byte, 64)
	copy(header, []byte{0x7f, 'E', 'L', 'F', byte(elf.ELFCLASS64), byte(elf.ELFDATA2LSB), byte(elf.EV_CURRENT)})
	binary.LittleEndian.PutUint16(header[16:], uint16(elf.ET_EXEC))
	binary.LittleEndian.PutUint16(header[18:], uint16(machine))
	binary.LittleEndian.PutUint32(header[20:], 1)
	binary.LittleEndian.PutUint16(header[52:], 64)
	binary.LittleEndian.PutUint16(header[54:], 56)
	binary.LittleEndian.PutUint16(header[58:], 64)

	return slices.Concat(header, []byte(marker))
}

func openRoot(t *testing.T, dir string) *os.Root {
	t.Helper()

	root, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatal(err)
	}

	t.Cleanup(func() {
		closeErr := root.Close()
		if closeErr != nil {
			t.Error(closeErr)
		}
	})

	return root
}

func writeFile(t *testing.T, dir, name string, data []byte) {
	t.Helper()

	err := openRoot(t, dir).WriteFile(name, data, 0o600)
	if err != nil {
		t.Fatal(err)
	}
}

// release writes the four assets and their manifest. The named asset gets the
// given content instead, and the manifest agrees with it.
func release(t *testing.T, replace string, content []byte) string {
	t.Helper()

	dir := t.TempDir()

	var manifest strings.Builder

	for _, target := range assets() {
		data := fake(target.name)
		if target.name == replace {
			data = content
		}

		writeFile(t, dir, target.name, data)

		sum := sha256.Sum256(data)
		fmt.Fprintf(&manifest, "%s  %s\n", hex.EncodeToString(sum[:]), target.name)
	}

	writeFile(t, dir, manifestName, []byte(manifest.String()))

	return dir
}

func remove(name string) func(t *testing.T, dir string) {
	return func(t *testing.T, dir string) {
		t.Helper()

		err := openRoot(t, dir).Remove(name)
		if err != nil {
			t.Fatal(err)
		}
	}
}

func TestVerify(t *testing.T) {
	t.Parallel()

	cases := []struct {
		want   error
		mutate func(t *testing.T, dir string)
		name   string
	}{
		{nil, func(*testing.T, string) {}, "all four verify"},
		{os.ErrNotExist, remove(darwinAMD64), "missing asset"},
		{os.ErrNotExist, remove(manifestName), "missing manifest"},
		{errDigest, func(t *testing.T, dir string) {
			t.Helper()
			writeFile(t, dir, linuxARM64, fake(linuxAMD64))
		}, "digest mismatch"},
		{errUnlisted, func(t *testing.T, dir string) {
			t.Helper()
			writeFile(t, dir, manifestName, []byte(strings.Repeat("0", 64)+"  stray\n"))
		}, "unlisted asset"},
	}

	for _, scenario := range cases {
		t.Run(scenario.name, func(t *testing.T) {
			t.Parallel()

			dir := release(t, "", nil)
			scenario.mutate(t, dir)

			err := verify(dir, stamp, commit)
			if !errors.Is(err, scenario.want) {
				t.Fatalf("verify() = %v, want %v", err, scenario.want)
			}
		})
	}
}

func TestVerifyContent(t *testing.T) {
	t.Parallel()

	// A wrong CPU or a missing stamp is caught even when the manifest agrees.
	cases := map[string]struct {
		want    error
		asset   string
		content []byte
	}{
		"cpu":   {errCPU, darwinAMD64, fake(darwinARM64)},
		"stamp": {errStamp, darwinARM64, bytes.TrimSuffix(fake(darwinARM64), []byte(marker))},
		"commit": {
			errStamp,
			darwinARM64,
			bytes.ReplaceAll(fake(darwinARM64), []byte(commit), []byte(strings.Repeat("0", 40))),
		},
		"duplicate": {errStamp, darwinARM64, append(fake(darwinARM64), marker...)},
	}

	for name, scenario := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			err := verify(release(t, scenario.asset, scenario.content), stamp, commit)
			if !errors.Is(err, scenario.want) {
				t.Fatalf("verify() = %v, want %v", err, scenario.want)
			}
		})
	}
}

func TestRun(t *testing.T) {
	t.Parallel()

	var stderr bytes.Buffer

	code := run([]string{release(t, "", nil), stamp, commit}, &stderr)
	if code != 0 {
		t.Fatalf("run() = %d, stderr %q", code, stderr.String())
	}

	code = run([]string{release(t, "", nil)}, &stderr)
	if code != exitUsage {
		t.Fatalf("run() with no version = %d, want %d", code, exitUsage)
	}

	code = run([]string{t.TempDir(), stamp, commit}, &stderr)
	if code != exitFailure {
		t.Fatalf("run() on an empty directory = %d, want %d", code, exitFailure)
	}
}
