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
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

const stamp = "1.2.3-test"

// fake returns the smallest valid ELF or Mach-O header for an asset, then the stamp.
func fake(goos, goarch string) []byte {
	var buf bytes.Buffer

	switch goos {
	case "linux":
		machine := map[string]elf.Machine{"amd64": elf.EM_X86_64, "arm64": elf.EM_AARCH64}[goarch]
		header := elf.Header64{Type: uint16(elf.ET_EXEC), Machine: uint16(machine), Version: 1, Ehsize: 64, Phentsize: 56, Shentsize: 64}
		copy(header.Ident[:], []byte{0x7f, 'E', 'L', 'F', byte(elf.ELFCLASS64), byte(elf.ELFDATA2LSB), byte(elf.EV_CURRENT)})
		_ = binary.Write(&buf, binary.LittleEndian, header)
	default:
		cpu := map[string]macho.Cpu{"amd64": macho.CpuAmd64, "arm64": macho.CpuArm64}[goarch]
		_ = binary.Write(&buf, binary.LittleEndian, []uint32{macho.Magic64, uint32(cpu), 0, uint32(macho.TypeExec), 0, 0, 0, 0})
	}

	buf.WriteString(stamp)

	return buf.Bytes()
}

func writeFile(t *testing.T, dir, name string, data []byte) {
	t.Helper()

	if err := os.WriteFile(filepath.Join(dir, name), data, 0o600); err != nil {
		t.Fatal(err)
	}
}

// release writes the four assets and their manifest, with one entry replaced
// by the given content when replace is set (the manifest agrees with it).
func release(t *testing.T, replace string, content []byte) string {
	t.Helper()

	dir := t.TempDir()

	var manifest strings.Builder

	for _, a := range assets {
		data := fake(a.goos, a.goarch)
		if a.name() == replace {
			data = content
		}

		writeFile(t, dir, a.name(), data)

		sum := sha256.Sum256(data)
		fmt.Fprintf(&manifest, "%s  %s\n", hex.EncodeToString(sum[:]), a.name())
	}

	writeFile(t, dir, manifestName, []byte(manifest.String()))

	return dir
}

func TestVerify(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name   string
		mutate func(t *testing.T, dir string)
		want   string
	}{
		{name: "all four verify", mutate: func(*testing.T, string) {}},
		{name: "missing asset", want: "darwin_amd64", mutate: func(t *testing.T, dir string) {
			t.Helper()

			if err := os.Remove(filepath.Join(dir, "tbhbdev-next_darwin_amd64")); err != nil {
				t.Fatal(err)
			}
		}},
		{name: "missing manifest", want: manifestName, mutate: func(t *testing.T, dir string) {
			t.Helper()

			if err := os.Remove(filepath.Join(dir, manifestName)); err != nil {
				t.Fatal(err)
			}
		}},
		{name: "digest mismatch", want: "digest", mutate: func(t *testing.T, dir string) {
			t.Helper()
			writeFile(t, dir, "tbhbdev-next_linux_arm64", fake("linux", "amd64"))
		}},
		{name: "unlisted asset", want: "is not in " + manifestName, mutate: func(t *testing.T, dir string) {
			t.Helper()
			writeFile(t, dir, manifestName, []byte(strings.Repeat("0", 64)+"  stray\n"))
		}},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()

			dir := release(t, "", nil)
			tc.mutate(t, dir)

			err := verify(dir, stamp)
			if tc.want == "" && err != nil {
				t.Fatalf("verify() = %v, want nil", err)
			}

			if tc.want != "" && (err == nil || !strings.Contains(err.Error(), tc.want)) {
				t.Fatalf("verify() = %v, want error containing %q", err, tc.want)
			}
		})
	}
}

func TestVerifyContent(t *testing.T) {
	t.Parallel()

	// A wrong CPU or a missing stamp is caught even when the manifest agrees.
	cases := map[string]struct {
		asset   string
		content []byte
	}{
		"cpu":   {"tbhbdev-next_darwin_amd64", fake("darwin", "arm64")},
		"stamp": {"tbhbdev-next_darwin_arm64", bytes.TrimSuffix(fake("darwin", "arm64"), []byte(stamp))},
	}

	for want, tc := range cases {
		t.Run(want, func(t *testing.T) {
			t.Parallel()

			if err := verify(release(t, tc.asset, tc.content), stamp); err == nil || !strings.Contains(err.Error(), want) {
				t.Fatalf("verify() = %v, want error containing %q", err, want)
			}
		})
	}
}

func TestRun(t *testing.T) {
	t.Parallel()

	var stderr bytes.Buffer

	if code := run([]string{release(t, "", nil), stamp}, &stderr); code != 0 {
		t.Fatalf("run() = %d, stderr %q", code, stderr.String())
	}

	if code := run([]string{release(t, "", nil)}, &stderr); code != 2 {
		t.Fatalf("run() with no version = %d, want 2", code)
	}

	if code := run([]string{t.TempDir(), stamp}, &stderr); code != 1 {
		t.Fatalf("run() on an empty directory = %d, want 1", code)
	}
}
