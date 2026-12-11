// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package schema_test

import (
	"archive/tar"
	"compress/gzip"
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"runtime"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/lib/pq"

	embeddedpostgres "github.com/fergusstrange/embedded-postgres/v2"

	"go.tbhb.dev/tbhbdev/factory/db/internal/schema"
)

const (
	startTimeout = 5 * time.Minute
	portEnv      = "TBHBDEV_DB_TEST_PORT"
	dockerfile   = "ops/apps/postgres/Dockerfile"
	registry     = "https://registry-1.docker.io/v2/library/postgres/"
	ownerRole    = "factory_owner"
	ownerURL     = "postgres://" + ownerRole + ":owner@127.0.0.1:%s/%s?sslmode=disable"
	adminURL     = "postgres://postgres:postgres@127.0.0.1:%s/postgres?sslmode=disable"
	supervisor   = "https://github.com/fergusstrange/embedded-postgres/releases/download/v2.0.1/"
	// Pinned by the digest of the release's checksums.txt, for linux on amd64 and arm64.
	supervisorSums = "amd64=7053a004dc24ba58b053253f2dd9b5bf760e250f15c8258d746d1ac9ec910c73 " +
		"arm64=7102b41f10d0d84d6f3dab0c2153f8335d358e5592e774e43d10505279a1ef05"
)

var (
	imagePin = regexp.MustCompile(`(?m)^FROM postgres:19@(sha256:[0-9a-f]{64}) AS builder$`)
	// The image's own C library and loader stay out: the host supplies them.
	hostLibs = regexp.MustCompile(`^(ld-linux|lib(c|m|dl|pthread|rt|resolv|util|nsl|nss_[a-z]+))[.-]`)
)

// TestMain starts Postgres 19 from the binaries of the image that ops/apps/postgres builds on. It needs no Docker.
func TestMain(m *testing.M) {
	os.Exit(runWithPostgres(m))
}

func runWithPostgres(m *testing.M) int {
	dir, err := os.MkdirTemp("", "tbhbdev-db-*")
	if err != nil {
		fmt.Fprintln(os.Stderr, "make a temporary folder:", err)

		return 1
	}

	defer func() { warn("remove the temporary folder", os.RemoveAll(dir)) }()

	var lc net.ListenConfig

	listener, err := lc.Listen(context.Background(), "tcp", "127.0.0.1:0")
	if err != nil {
		fmt.Fprintln(os.Stderr, "reserve a port:", err)

		return 1
	}

	_, text, err := net.SplitHostPort(listener.Addr().String())
	if err != nil {
		fmt.Fprintln(os.Stderr, "read the port:", err)

		return 1
	}

	port, err := strconv.ParseUint(text, 10, 32)
	if err != nil {
		fmt.Fprintln(os.Stderr, "parse the port:", err)

		return 1
	}

	warn("release the port", listener.Close())
	warn("share the port", os.Setenv(portEnv, text))

	ctx, cancel := context.WithTimeout(context.Background(), startTimeout)
	defer cancel()

	helper, err := fetchSupervisor(ctx, filepath.Join(dir, "supervisor"))
	if err != nil {
		fmt.Fprintln(os.Stderr, "fetch the supervisor:", err)

		return 1
	}

	config := embeddedpostgres.DefaultConfig().
		Version("19.0.0").
		Port(uint32(port)).
		Supervisor(helper).
		Provider(embeddedpostgres.ProviderFunc(func(ctx context.Context, _ embeddedpostgres.BinaryRequest) (*embeddedpostgres.Installation, error) {
			return unpackImage(ctx, filepath.Join(dir, "image"))
		})).
		Storage(embeddedpostgres.Storage{WorkDir: filepath.Join(dir, "run")}).
		Environment("LD_LIBRARY_PATH=" + filepath.Join(dir, "image/usr/lib", triplet())).
		StartTimeout(startTimeout)

	server := embeddedpostgres.NewDatabase(config)

	err = server.StartContext(ctx)
	if err != nil {
		fmt.Fprintln(os.Stderr, "start postgres 19:", err)

		return 1
	}

	defer func() { warn("stop postgres 19", server.Stop()) }()

	err = createOwner(ctx, text)
	if err != nil {
		fmt.Fprintln(os.Stderr, "create the owner role:", err)

		return 1
	}

	return m.Run()
}

// warn prints a cleanup failure, which does not fail the run.
func warn(what string, err error) {
	if err != nil {
		fmt.Fprintf(os.Stderr, "%s: %v\n", what, err)
	}
}

// triplet names the image's library folder for this architecture.
func triplet() string {
	if runtime.GOARCH == "arm64" {
		return "aarch64-linux-gnu"
	}

	return "x86_64-linux-gnu"
}

// fetchSupervisor downloads the embedded-postgres supervisor and checks it against the pinned digest.
func fetchSupervisor(ctx context.Context, dest string) (string, error) {
	var want string

	for _, pair := range strings.Fields(supervisorSums) {
		if arch, sum, ok := strings.Cut(pair, "="); ok && arch == runtime.GOARCH {
			want = sum
		}
	}

	name := "embedded-postgres_linux_" + runtime.GOARCH

	body, err := get(ctx, supervisor+name, "", "")
	if err != nil {
		return "", err
	}

	defer func() { warn("close the supervisor download", body.Close()) }()

	data, err := readVerified(body, "sha256:"+want)
	if err != nil {
		return "", fmt.Errorf("%s: %w", name, err)
	}

	return dest, os.WriteFile(dest, data, 0o700)
}

// unpackImage fetches the digest-pinned postgres:19 image of ops/apps/postgres and unpacks the Postgres
// binaries, libraries and share files into root, as an embedded-postgres installation.
func unpackImage(ctx context.Context, root string) (*embeddedpostgres.Installation, error) {
	pin, err := imageDigest()
	if err != nil {
		return nil, err
	}

	token, err := registryToken(ctx)
	if err != nil {
		return nil, err
	}

	var index struct {
		Manifests []struct {
			Digest   string `json:"digest"`
			Platform struct{ OS, Architecture string }
		}
	}

	err = getJSON(ctx, "manifests/"+pin, token, pin, &index)
	if err != nil {
		return nil, err
	}

	var manifest struct{ Layers []struct{ Digest string } }

	for _, entry := range index.Manifests {
		if entry.Platform.OS == "linux" && entry.Platform.Architecture == runtime.GOARCH {
			err = getJSON(ctx, "manifests/"+entry.Digest, token, entry.Digest, &manifest)
			if err != nil {
				return nil, err
			}
		}
	}

	err = os.MkdirAll(root, 0o700)
	if err != nil {
		return nil, err
	}

	files, err := os.OpenRoot(root)
	if err != nil {
		return nil, err
	}

	defer func() { warn("close the image root", files.Close()) }()

	for _, layer := range manifest.Layers {
		err = extractLayer(ctx, files, layer.Digest, token)
		if err != nil {
			return nil, fmt.Errorf("layer %s: %w", layer.Digest, err)
		}
	}

	return &embeddedpostgres.Installation{Dir: filepath.Join(root, "usr/lib/postgresql/19")}, nil
}

// imageDigest reads the postgres image digest from the Dockerfile that builds the shared image.
func imageDigest() (string, error) {
	dir, err := os.Getwd()
	if err != nil {
		return "", err
	}

	for {
		text, readErr := os.ReadFile(filepath.Join(dir, dockerfile))
		if readErr == nil {
			match := imagePin.FindSubmatch(text)
			if match == nil {
				return "", fmt.Errorf("%s has no postgres:19 digest pin", dockerfile)
			}

			return string(match[1]), nil
		}

		if parent := filepath.Dir(dir); parent != dir {
			dir = parent

			continue
		}

		return "", fmt.Errorf("find %s: %w", dockerfile, readErr)
	}
}

func registryToken(ctx context.Context) (string, error) {
	var reply struct{ Token string }

	err := getJSON(
		ctx,
		"https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/postgres:pull",
		"",
		"",
		&reply,
	)

	return reply.Token, err
}

// get opens url, with a bearer token when there is one.
func get(ctx context.Context, url, token, accept string) (io.ReadCloser, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return nil, err
	}

	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}

	req.Header.Set("Accept", accept)

	res, err := http.DefaultClient.Do(req)
	if err != nil {
		return nil, err
	}

	if res.StatusCode != http.StatusOK {
		warn("close the response", res.Body.Close())

		return nil, fmt.Errorf("get %s: %s", url, res.Status)
	}

	return res.Body, nil
}

// getJSON decodes a registry document. A relative path is read from the postgres repository and its bytes
// must hash to digest.
func getJSON(ctx context.Context, url, token, digest string, out any) error {
	if digest != "" {
		url = registry + url
	}

	body, err := get(ctx, url, token, "application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json")
	if err != nil {
		return err
	}

	defer func() { warn("close the response", body.Close()) }()

	data := []byte(nil)

	if digest == "" {
		data, err = io.ReadAll(body)
	} else {
		data, err = readVerified(body, digest)
	}

	if err != nil {
		return err
	}

	return json.Unmarshal(data, out)
}

// readVerified reads all of r and fails unless its bytes hash to the sha256 digest.
func readVerified(r io.Reader, digest string) ([]byte, error) {
	data, err := io.ReadAll(r)
	if err != nil {
		return nil, err
	}

	sum := sha256.Sum256(data)
	if got := "sha256:" + hex.EncodeToString(sum[:]); got != digest {
		return nil, fmt.Errorf("digest %s, want %s", got, digest)
	}

	return data, nil
}

// extractLayer downloads one image layer, verifies it, and unpacks what Postgres needs into root.
func extractLayer(ctx context.Context, root *os.Root, digest, token string) error {
	body, err := get(ctx, registry+"blobs/"+digest, token, "")
	if err != nil {
		return err
	}

	defer func() { warn("close the layer", body.Close()) }()

	hash := sha256.New()

	zipped, err := gzip.NewReader(io.TeeReader(body, hash))
	if err != nil {
		return err
	}

	reader := tar.NewReader(zipped)

	for {
		header, nextErr := reader.Next()
		if errors.Is(nextErr, io.EOF) {
			break
		}

		if nextErr != nil {
			return nextErr
		}

		err = extractEntry(root, header, reader)
		if err != nil {
			return fmt.Errorf("%s: %w", header.Name, err)
		}
	}

	_, err = io.Copy(io.Discard, zipped)
	if err != nil {
		return err
	}

	if got := "sha256:" + hex.EncodeToString(hash.Sum(nil)); got != digest {
		return fmt.Errorf("digest %s, want %s", got, digest)
	}

	return nil
}

// extractEntry writes one tar entry under usr/lib or usr/share/postgresql, skipping the image's C library.
func extractEntry(root *os.Root, header *tar.Header, reader io.Reader) error {
	name := path.Clean(header.Name)
	if !strings.HasPrefix(name, "usr/lib/") && !strings.HasPrefix(name, "usr/share/postgresql/") ||
		hostLibs.MatchString(path.Base(name)) {
		return nil
	}

	err := root.MkdirAll(path.Dir(name), 0o755)
	if err != nil {
		return err
	}

	switch header.Typeflag {
	case tar.TypeDir:
		return root.MkdirAll(name, 0o755)
	case tar.TypeReg:
		file, openErr := root.OpenFile(name, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, os.FileMode(header.Mode&0o777)|0o200)
		if openErr != nil {
			return openErr
		}

		_, err = io.Copy(file, reader)

		return errors.Join(err, file.Close())
	case tar.TypeSymlink:
		warn("replace the symlink", root.RemoveAll(name))

		return root.Symlink(header.Linkname, name)
	case tar.TypeLink:
		warn("replace the link", root.RemoveAll(name))

		return root.Link(path.Clean(header.Linkname), name)
	default:
		return nil
	}
}

// createOwner creates the login that owns each test database: it cannot be a superuser or create roles or databases.
func createOwner(ctx context.Context, port string) error {
	admin, err := sql.Open("postgres", fmt.Sprintf(adminURL, port))
	if err != nil {
		return err
	}

	defer func() { warn("close admin connection", admin.Close()) }()

	_, err = admin.ExecContext(
		ctx,
		"CREATE ROLE "+ownerRole+" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD 'owner'",
	)

	return err
}

// newDatabase creates an empty database owned by the owner role and returns its address as that role
// and a connection to it.
func newDatabase(t *testing.T) (string, *sql.DB) {
	t.Helper()

	admin, err := sql.Open("postgres", fmt.Sprintf(adminURL, os.Getenv(portEnv)))
	if err != nil {
		t.Fatalf("open admin connection: %v", err)
	}

	defer func() { warn("close admin connection", admin.Close()) }()

	name := strings.ToLower(t.Name())

	_, err = admin.ExecContext(t.Context(), "CREATE DATABASE "+name+" OWNER "+ownerRole)
	if err != nil {
		t.Fatalf("create database: %v", err)
	}

	url := fmt.Sprintf(ownerURL, os.Getenv(portEnv), name)

	conn, err := sql.Open("postgres", url)
	if err != nil {
		t.Fatalf("open database: %v", err)
	}

	t.Cleanup(func() { warn("close database", conn.Close()) })

	return url, conn
}

// TestUpThenCheck expects an empty database to fail the check, then Up to create schema_info
// and the check to pass at the latest version, and a second Up to change nothing.
func TestUpThenCheck(t *testing.T) {
	t.Parallel()

	url, conn := newDatabase(t)

	state, err := schema.Status(url)
	if err != nil || !errors.Is(state.Check(), schema.ErrBehind) {
		t.Fatalf("empty database: state %+v, error %v, want a behind schema", state, err)
	}

	for range 2 {
		err = schema.Up(url)
		if err != nil {
			t.Fatalf("up: %v", err)
		}
	}

	state, err = schema.Status(url)
	if want := (schema.State{Version: 1, Latest: 1, Dirty: false}); err != nil || state != want ||
		state.Check() != nil {
		t.Fatalf(
			"after up: state %+v, error %v, check %v, want %+v and a passing check",
			state,
			err,
			state.Check(),
			want,
		)
	}

	var rows int

	err = conn.QueryRowContext(t.Context(), "SELECT count(*) FROM schema_info").Scan(&rows)
	if err != nil || rows != 1 {
		t.Fatalf("schema_info rows %d, error %v, want 1 row", rows, err)
	}
}

// TestCheckFailsWhenDirty marks the schema dirty and expects the check to fail while Status still reads it.
func TestCheckFailsWhenDirty(t *testing.T) {
	t.Parallel()

	url, conn := newDatabase(t)

	err := schema.Up(url)
	if err != nil {
		t.Fatalf("up: %v", err)
	}

	_, err = conn.ExecContext(t.Context(), "UPDATE schema_migrations SET dirty = true")
	if err != nil {
		t.Fatalf("mark dirty: %v", err)
	}

	state, err := schema.Status(url)
	if err != nil || !state.Dirty || !errors.Is(state.Check(), schema.ErrDirty) {
		t.Fatalf("dirty schema: state %+v, error %v, want a dirty state that fails the check", state, err)
	}
}

// TestOwnerIsNotPrivileged expects the migration login to own its database without any superuser right, and a
// migration that runs CREATE EXTENSION to fail as that login.
func TestOwnerIsNotPrivileged(t *testing.T) {
	t.Parallel()

	_, conn := newDatabase(t)

	var version, user string

	var super, createDB, createRole bool

	err := conn.QueryRowContext(
		t.Context(),
		`SELECT current_setting('server_version_num'), current_user, rolsuper, rolcreatedb, rolcreaterole
		FROM pg_roles WHERE rolname = current_user`,
	).Scan(&version, &user, &super, &createDB, &createRole)
	if err != nil || !strings.HasPrefix(version, "19") || user != ownerRole || super || createDB || createRole {
		t.Fatalf(
			"version %s, user %s, super %t, createdb %t, createrole %t, error %v, want postgres 19 and %s with no right",
			version, user, super, createDB, createRole, err, ownerRole,
		)
	}

	_, err = conn.ExecContext(t.Context(), "CREATE EXTENSION file_fdw")

	var pqErr *pq.Error
	if !errors.As(err, &pqErr) || pqErr.Code != "42501" {
		t.Fatalf("create extension: error %v, want permission denied (42501)", err)
	}
}
