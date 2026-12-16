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
	"io/fs"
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

	"github.com/golang-migrate/migrate/v4"
	"github.com/lib/pq"
	"github.com/rogpeppe/go-internal/testscript"

	_ "github.com/golang-migrate/migrate/v4/source/file"

	embeddedpostgres "github.com/fergusstrange/embedded-postgres/v2"

	"go.tbhb.dev/tbhbdev/factory/db/internal/schema"
)

const (
	startTimeout = 5 * time.Minute
	portEnv      = "TBHBDEV_DB_TEST_PORT"
	dockerfile   = "ops/apps/postgres/Dockerfile"
	registry     = "https://registry-1.docker.io/v2/library/postgres/"
	ownerRole    = "factory_owner"
	appRole      = "factory_app"
	roRole       = "factory_ro"
	ownerURL     = "postgres://" + ownerRole + ":owner@127.0.0.1:%s/%s?sslmode=disable"
	appURL       = "postgres://" + appRole + ":app@127.0.0.1:%s/%s?sslmode=disable"
	roURL        = "postgres://" + roRole + ":ro@127.0.0.1:%s/%s?sslmode=disable"
	adminURL     = "postgres://postgres:postgres@127.0.0.1:%s/postgres?sslmode=disable"
	supervisor   = "https://github.com/fergusstrange/embedded-postgres/releases/download/v2.0.1/"
	// Pinned by the digest of the release's checksums.txt, for linux on amd64 and arm64.
	supervisorSums = "amd64=7053a004dc24ba58b053253f2dd9b5bf760e250f15c8258d746d1ac9ec910c73 " +
		"arm64=7102b41f10d0d84d6f3dab0c2153f8335d358e5592e774e43d10505279a1ef05"
)

// authURL asks the registry for an anonymous pull grant.
const authURL = "https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/postgres:pull"

var (
	errNoPin  = errors.New("no postgres:19 digest pin")
	errStatus = errors.New("unexpected status")
	errDigest = errors.New("digest mismatch")

	imagePin = regexp.MustCompile(
		`(?m)^FROM \$\{POSTGRES_UPSTREAM\}/library/postgres:19@(sha256:[0-9a-f]{64}) AS builder$`,
	)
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
		Provider(embeddedpostgres.ProviderFunc(image(filepath.Join(dir, "image")))).
		Storage(embeddedpostgres.Storage{CacheDir: "", WorkDir: filepath.Join(dir, "run"), DataDir: ""}).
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

// image makes the provider that unpacks the image into root.
func image(root string) func(context.Context, embeddedpostgres.BinaryRequest) (*embeddedpostgres.Installation, error) {
	return func(ctx context.Context, _ embeddedpostgres.BinaryRequest) (*embeddedpostgres.Installation, error) {
		return unpackImage(ctx, root)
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

	for pair := range strings.FieldsSeq(supervisorSums) {
		if arch, sum, ok := strings.Cut(pair, "="); ok && arch == runtime.GOARCH {
			want = sum
		}
	}

	name := "embedded-postgres_linux_" + runtime.GOARCH

	data, err := get(ctx, supervisor+name, "", "sha256:"+want)
	if err != nil {
		return "", err
	}

	err = writeExecutable(dest, data)
	if err != nil {
		return "", fmt.Errorf("write the supervisor: %w", err)
	}

	return dest, nil
}

// writeExecutable writes data to the file at dest, which only its owner can run.
func writeExecutable(dest string, data []byte) error {
	root, err := os.OpenRoot(filepath.Dir(dest))
	if err != nil {
		return fmt.Errorf("open the folder: %w", err)
	}

	err = root.WriteFile(filepath.Base(dest), data, 0o700)

	return errors.Join(err, root.Close())
}

// unpackImage fetches the digest-pinned postgres:19 image of ops/apps/postgres and unpacks the Postgres
// binaries, libraries and share files into root, as an embedded-postgres installation.
func unpackImage(ctx context.Context, root string) (*embeddedpostgres.Installation, error) {
	pin, err := imageDigest()
	if err != nil {
		return nil, err
	}

	var reply struct{ Token string }

	err = getJSON(ctx, authURL, "", "", &reply)
	if err != nil {
		return nil, err
	}

	var index struct {
		Manifests []struct {
			Digest   string
			Platform struct{ OS, Architecture string }
		}
	}

	err = getJSON(ctx, registry+"manifests/"+pin, reply.Token, pin, &index)
	if err != nil {
		return nil, err
	}

	var manifest struct{ Layers []struct{ Digest string } }

	for _, entry := range index.Manifests {
		if entry.Platform.OS == "linux" && entry.Platform.Architecture == runtime.GOARCH {
			err = getJSON(ctx, registry+"manifests/"+entry.Digest, reply.Token, entry.Digest, &manifest)
			if err != nil {
				return nil, err
			}
		}
	}

	err = os.MkdirAll(root, 0o700)
	if err != nil {
		return nil, fmt.Errorf("make the image folder: %w", err)
	}

	files, err := os.OpenRoot(root)
	if err != nil {
		return nil, fmt.Errorf("open the image folder: %w", err)
	}

	defer func() { warn("close the image folder", files.Close()) }()

	for _, layer := range manifest.Layers {
		err = extractLayer(ctx, files, layer.Digest, reply.Token)
		if err != nil {
			return nil, fmt.Errorf("layer %s: %w", layer.Digest, err)
		}
	}

	return &embeddedpostgres.Installation{Dir: filepath.Join(root, "usr/lib/postgresql/19"), Release: nil}, nil
}

// imageDigest reads the postgres image digest from the Dockerfile that builds the shared image.
func imageDigest() (string, error) {
	dir, err := os.Getwd()
	if err != nil {
		return "", fmt.Errorf("find the test folder: %w", err)
	}

	for {
		text, readErr := fs.ReadFile(os.DirFS(dir), dockerfile)
		if readErr == nil {
			match := imagePin.FindSubmatch(text)
			if match == nil {
				return "", fmt.Errorf("%w in %s", errNoPin, dockerfile)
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

// open starts a GET of url, with a bearer token when there is one.
func open(ctx context.Context, url, token string) (io.ReadCloser, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return nil, fmt.Errorf("build the request: %w", err)
	}

	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}

	req.Header.Set("Accept", "application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json")

	res, err := http.DefaultClient.Do(req)
	if err != nil {
		return nil, fmt.Errorf("get %s: %w", url, err)
	}

	if res.StatusCode != http.StatusOK {
		warn("close the response", res.Body.Close())

		return nil, fmt.Errorf("get %s: %w: %s", url, errStatus, res.Status)
	}

	return res.Body, nil
}

// get reads url in full. When digest is set the bytes must hash to it.
func get(ctx context.Context, url, token, digest string) ([]byte, error) {
	body, err := open(ctx, url, token)
	if err != nil {
		return nil, err
	}

	defer func() { warn("close the response", body.Close()) }()

	data, err := io.ReadAll(body)
	if err != nil {
		return nil, fmt.Errorf("read %s: %w", url, err)
	}

	sum := sha256.Sum256(data)
	if got := "sha256:" + hex.EncodeToString(sum[:]); digest != "" && got != digest {
		return nil, fmt.Errorf("%s: %w: %s, want %s", url, errDigest, got, digest)
	}

	return data, nil
}

// getJSON decodes the JSON document at url, which must hash to digest when it is set.
func getJSON(ctx context.Context, url, token, digest string, out any) error {
	data, err := get(ctx, url, token, digest)
	if err != nil {
		return err
	}

	err = json.Unmarshal(data, out)
	if err != nil {
		return fmt.Errorf("decode %s: %w", url, err)
	}

	return nil
}

// extractLayer downloads one image layer, verifies it, and unpacks what Postgres needs into root.
func extractLayer(ctx context.Context, root *os.Root, digest, token string) error {
	body, err := open(ctx, registry+"blobs/"+digest, token)
	if err != nil {
		return err
	}

	defer func() { warn("close the layer", body.Close()) }()

	hash := sha256.New()
	tee := io.TeeReader(body, hash)

	zipped, err := gzip.NewReader(tee)
	if err != nil {
		return fmt.Errorf("unzip: %w", err)
	}

	reader := tar.NewReader(zipped)

	for {
		header, nextErr := reader.Next()
		if errors.Is(nextErr, io.EOF) {
			break
		}

		if nextErr != nil {
			return fmt.Errorf("read the layer: %w", nextErr)
		}

		err = extractEntry(root, header, reader)
		if err != nil {
			return fmt.Errorf("%s: %w", header.Name, err)
		}
	}

	_, err = io.Copy(io.Discard, tee)
	if err != nil {
		return fmt.Errorf("finish the layer: %w", err)
	}

	if got := "sha256:" + hex.EncodeToString(hash.Sum(nil)); got != digest {
		return fmt.Errorf("%w: %s, want %s", errDigest, got, digest)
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
		return fmt.Errorf("make the folder: %w", err)
	}

	switch header.Typeflag {
	case tar.TypeReg:
		file, openErr := root.OpenFile(name, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, os.FileMode(header.Mode&0o777)|0o200)
		if openErr != nil {
			return fmt.Errorf("create the file: %w", openErr)
		}

		_, err = io.CopyN(file, reader, header.Size)

		return errors.Join(err, file.Close())
	case tar.TypeSymlink:
		warn("replace the symlink", root.RemoveAll(name))

		err = root.Symlink(header.Linkname, name)
	case tar.TypeLink:
		warn("replace the link", root.RemoveAll(name))

		err = root.Link(path.Clean(header.Linkname), name)
	default:
	}

	if err != nil {
		return fmt.Errorf("link: %w", err)
	}

	return nil
}

// createOwner creates the login that owns each test database: it cannot be a superuser or create roles or databases.
func createOwner(ctx context.Context, port string) error {
	admin, err := sql.Open("postgres", fmt.Sprintf(adminURL, port))
	if err != nil {
		return fmt.Errorf("open admin connection: %w", err)
	}

	defer func() { warn("close admin connection", admin.Close()) }()

	for _, role := range []struct{ name, pw string }{
		{ownerRole, "owner"},
		{appRole, "app"},
		{roRole, "ro"},
	} {
		_, err = admin.ExecContext(
			ctx,
			"CREATE ROLE "+role.name+" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '"+role.pw+"'",
		)
		if err != nil {
			return fmt.Errorf("create role %s: %w", role.name, err)
		}
	}

	return nil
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
		err = schema.Up(t.Context(), url)
		if err != nil {
			t.Fatalf("up: %v", err)
		}
	}

	state, err = schema.Status(url)
	if want := (schema.State{Version: 5, Latest: 5, Dirty: false}); err != nil || state != want ||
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

func TestCommandReportsSchemaVersion(t *testing.T) {
	t.Parallel()

	url, _ := newDatabase(t)
	binary := filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("DB_TEST_BINARY"))

	var params testscript.Params

	params.Dir = "testdata"
	params.Setup = func(env *testscript.Env) error {
		appAddr := fmt.Sprintf(appURL, os.Getenv(portEnv), strings.ToLower(t.Name()))

		root, err := os.OpenRoot(env.WorkDir)
		if err != nil {
			return fmt.Errorf("open work dir: %w", err)
		}

		writeErr := root.WriteFile("database_url", []byte(appAddr+"\n"), 0o600)
		closeErr := root.Close()

		err = errors.Join(writeErr, closeErr)
		if err != nil {
			return fmt.Errorf("write app database url: %w", err)
		}

		env.Setenv("DATABASE_URL", url)
		env.Setenv("APP_DATABASE_URL_FILE", filepath.Join(env.WorkDir, "database_url"))
		env.Setenv("DB_BINARY", binary)
		env.Setenv("HOME", env.WorkDir)
		env.Setenv("PATH", "")

		return nil
	}

	testscript.Run(t, params)
}

// TestSessionTables expects the user to be unique per provider identity, a session to need a user, and
// deleting a user to delete its sessions.
func TestSessionTables(t *testing.T) {
	t.Parallel()

	url, conn := newDatabase(t)

	err := schema.Up(t.Context(), url)
	if err != nil {
		t.Fatalf("up: %v", err)
	}

	var user string

	err = conn.QueryRowContext(
		t.Context(),
		"INSERT INTO users (provider, provider_user_id, login) VALUES ('github', '1', 'octocat') RETURNING id",
	).Scan(&user)
	if err != nil {
		t.Fatalf("insert user: %v", err)
	}

	_, err = conn.ExecContext(
		t.Context(),
		"INSERT INTO users (provider, provider_user_id, login) VALUES ('github', '1', 'other')",
	)

	var pqErr *pq.Error
	if !errors.As(err, &pqErr) || pqErr.Constraint != "users_provider_provider_user_id_key" {
		t.Fatalf("duplicate user: error %v, want constraint users_provider_provider_user_id_key", err)
	}

	_, err = conn.ExecContext(t.Context(), insertSession, "00000000-0000-4000-8000-000000000000")
	if !errors.As(err, &pqErr) || pqErr.Constraint != "user_sessions_user_id_fkey" {
		t.Fatalf("session without user: error %v, want constraint user_sessions_user_id_fkey", err)
	}

	_, err = conn.ExecContext(t.Context(), insertSession, user)
	if err != nil {
		t.Fatalf("insert session: %v", err)
	}

	_, err = conn.ExecContext(t.Context(), "DELETE FROM users WHERE id = $1", user)
	if err != nil {
		t.Fatalf("delete user: %v", err)
	}

	var sessions int

	err = conn.QueryRowContext(t.Context(), "SELECT count(*) FROM user_sessions").Scan(&sessions)
	if err != nil || sessions != 0 {
		t.Fatalf("sessions after deleting the user: %d, error %v, want 0", sessions, err)
	}
}

const insertSession = `INSERT INTO user_sessions (id, user_id, expires_at, access_token_sealed, access_expires_at,
	refresh_token_sealed, refresh_expires_at, key_id)
	VALUES ('11111111-1111-4111-8111-111111111111', $1, now(), '\x00', now(), '\x00', now(), 'k1')`

func TestEntityOwners(t *testing.T) {
	t.Parallel()

	url, conn := newDatabase(t)

	err := schema.Up(t.Context(), url)
	if err != nil {
		t.Fatalf("migrate a fresh database: %v", err)
	}

	checkEntityOwners(t, conn)
}

func TestEntityOwnersUpgrade(t *testing.T) {
	t.Parallel()

	url, conn := newDatabase(t)

	migrator, err := migrate.New("file://migrations", url)
	if err != nil {
		t.Fatalf("open version 2 migrations: %v", err)
	}

	err = migrator.Migrate(2)
	sourceErr, databaseErr := migrator.Close()

	err = errors.Join(err, sourceErr, databaseErr)
	if err != nil {
		t.Fatalf("migrate to version 2: %v", err)
	}

	const existingUser = "22222222-2222-4222-8222-222222222222"

	_, err = conn.ExecContext(t.Context(), `INSERT INTO users (id, provider, provider_user_id, login)
		VALUES ($1, 'github', '2', 'existing')`, existingUser)
	if err != nil {
		t.Fatalf("insert existing user: %v", err)
	}

	_, err = conn.ExecContext(t.Context(), insertSession, existingUser)
	if err != nil {
		t.Fatalf("insert existing session: %v", err)
	}

	err = schema.Up(t.Context(), url)
	if err != nil {
		t.Fatalf("upgrade a version 2 database: %v", err)
	}

	var user, key string

	err = conn.QueryRowContext(t.Context(), `SELECT user_id, key_id FROM user_sessions
		WHERE id = '11111111-1111-4111-8111-111111111111'`).Scan(&user, &key)
	if err != nil || user != existingUser || key != "k1" {
		t.Fatalf("existing session after upgrade: user %q, key %q, error %v", user, key, err)
	}

	checkEntityOwners(t, conn)
}

func checkEntityOwners(t *testing.T, conn *sql.DB) {
	t.Helper()

	const (
		first  = "33333333-3333-4333-8333-333333333333"
		second = "44444444-4444-4444-8444-444444444444"
		issue  = "issue"
		repo   = "example/project"
	)

	_, err := conn.ExecContext(t.Context(), `INSERT INTO users (id, provider, provider_user_id, login)
		VALUES ($1, 'github', '3', 'first'), ($2, 'github', '4', 'second')`, first, second)
	if err != nil {
		t.Fatalf("insert prospective owners: %v", err)
	}

	const insertOwner = `INSERT INTO entity_owners (entity_kind, repo, number, user_id) VALUES ($1, $2, $3, $4)`

	for _, test := range []struct {
		name, kind, repo, owner, constraint string
		number                              int
	}{
		{"first owner", issue, repo, first, "", 1},
		{"second owner for same issue", issue, repo, second, "entity_owners_entity_kind_repo_number_key", 1},
		{"same number in another kind", "pull_request", repo, second, "", 1},
		{"same number in another repo", issue, "example/other", second, "", 1},
		{"another number in same repo", issue, repo, second, "", 2},
		{"unknown owner", issue, repo, "00000000-0000-4000-8000-000000000000", "entity_owners_user_id_fkey", 3},
		{"unknown kind", "comment", repo, first, "entity_owners_entity_kind_check", 3},
		{"empty repo", issue, "", first, "entity_owners_repo_check", 3},
		{"nonpositive number", issue, repo, first, "entity_owners_number_check", 0},
	} {
		_, err = conn.ExecContext(t.Context(), insertOwner, test.kind, test.repo, test.number, test.owner)
		if test.constraint == "" {
			if err != nil {
				t.Fatalf("%s: insert owner: %v", test.name, err)
			}

			continue
		}

		var pqErr *pq.Error
		if !errors.As(err, &pqErr) || pqErr.Constraint != test.constraint {
			t.Errorf("%s: insert owner: error %v, want constraint %s", test.name, err, test.constraint)
		}
	}

	_, err = conn.ExecContext(t.Context(), insertOwner, issue, repo, 3, nil)

	var pqErr *pq.Error
	if !errors.As(err, &pqErr) || pqErr.Code != "23502" || pqErr.Column != "user_id" {
		t.Errorf("missing owner: error %v, want a not-null violation on user_id", err)
	}

	var timestamps int

	err = conn.QueryRowContext(t.Context(), `SELECT count(*) FROM pg_attribute a
		JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
		WHERE a.attrelid = 'entity_owners'::regclass AND a.attname IN ('created_at', 'updated_at')
		AND a.atttypid = 'timestamptz'::regtype AND a.attnotnull AND pg_get_expr(d.adbin, d.adrelid) = 'now()'`,
	).Scan(&timestamps)
	if err != nil || timestamps != 2 {
		t.Errorf(
			"owner timestamps: %d matching columns, error %v, want 2 timestamptz NOT NULL DEFAULT now()",
			timestamps,
			err,
		)
	}
}

func TestWriteReceiptScope(t *testing.T) {
	t.Parallel()

	url, conn := newDatabase(t)

	err := schema.Up(t.Context(), url)
	if err != nil {
		t.Fatalf("up: %v", err)
	}

	const (
		env       = "test"
		principal = "cli"
		operation = "update"
		target    = "task:1"
		key       = "12345678-1234-4234-8234-123456789abc"
		insert    = `INSERT INTO write_receipts (env, principal, subject, operation, target, key, request_hash)
			VALUES ($1, $2, $3, $4, $5, $6, decode(repeat('ab', 32), 'hex'))`
	)

	for _, test := range []struct {
		name, env, principal, operation, target, key string
		subject                                      any
		want                                         string
	}{
		{"original", env, principal, operation, target, key, nil, ""},
		{"duplicate without subject", env, principal, operation, target, key, nil, "23505"},
		{"environment", "other", principal, operation, target, key, nil, ""},
		{"principal", env, "worker", operation, target, key, nil, ""},
		{"operation", env, principal, "create", target, key, nil, ""},
		{"target", env, principal, operation, "task:2", key, nil, ""},
		{"subject", env, principal, operation, target, key, "user:1", ""},
		{"duplicate with subject", env, principal, operation, target, key, "user:1", "23505"},
		{"another subject", env, principal, operation, target, key, "user:2", ""},
		{"another key", env, principal, operation, target, "12345678-1234-4234-8234-123456789abd", nil, ""},
		{"wrong version", env, principal, operation, target, "12345678-1234-7234-8234-123456789abc", nil, "23514"},
		{"wrong variant", env, principal, operation, target, "12345678-1234-4234-7234-123456789abc", nil, "23514"},
	} {
		_, insertErr := conn.ExecContext(
			t.Context(), insert, test.env, test.principal, test.subject, test.operation, test.target, test.key,
		)
		if test.want == "" {
			if insertErr != nil {
				t.Errorf("%s: %v", test.name, insertErr)
			}

			continue
		}

		var pgErr *pq.Error
		if !errors.As(insertErr, &pgErr) || string(pgErr.Code) != test.want {
			t.Errorf("%s: insert error %v, want SQLSTATE %s", test.name, insertErr, test.want)
		}
	}
}

func TestWriteReceiptRetention(t *testing.T) {
	t.Parallel()

	url, conn := newDatabase(t)

	err := schema.Up(t.Context(), url)
	if err != nil {
		t.Fatalf("up: %v", err)
	}

	var retained bool

	err = conn.QueryRowContext(t.Context(), `
		INSERT INTO write_receipts (env, principal, operation, target, key, request_hash)
		VALUES ('test', 'cli', 'update', 'task:1', gen_random_uuid(), decode(repeat('ab', 32), 'hex'))
		RETURNING expires_at >= created_at + interval '24 hours'`).Scan(&retained)
	if err != nil || !retained {
		t.Fatalf("default retention at least 24 hours = %t, error %v", retained, err)
	}

	_, err = conn.ExecContext(t.Context(), "UPDATE write_receipts SET expires_at = created_at + interval '23 hours'")

	var pgErr *pq.Error
	if !errors.As(err, &pgErr) || pgErr.Constraint != "write_receipts_expires_at_created_at_check" {
		t.Fatalf("shorten retention: error %v, want the minimum retention constraint", err)
	}
}

// TestCheckFailsWhenDirty marks the schema dirty and expects the check to fail while Status still reads it.
func TestCheckFailsWhenDirty(t *testing.T) {
	t.Parallel()

	url, conn := newDatabase(t)

	err := schema.Up(t.Context(), url)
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
			version,
			user,
			super,
			createDB,
			createRole,
			err,
			ownerRole,
		)
	}

	_, err = conn.ExecContext(t.Context(), "CREATE EXTENSION file_fdw")

	var pqErr *pq.Error
	if !errors.As(err, &pqErr) || pqErr.Code != "42501" {
		t.Fatalf("create extension: error %v, want permission denied (42501)", err)
	}
}

// catalogQuery lists each breach of database-007, database-022 and database-025 in the public schema as
// "<rule> <subject>". Table, constraint and index names must be <table>_<columns>_<suffix> (a primary key is
// <table>_pkey), each foreign key needs an index that leads with its first column, and each table needs
// created_at timestamptz NOT NULL DEFAULT now(). golang-migrate's schema_migrations table is out of scope.
const catalogQuery = `
WITH tables AS (
	SELECT c.oid, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
	WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND c.relname <> 'schema_migrations'
)
SELECT 'database-007', t.relname || '.' || c.conname
FROM tables t JOIN pg_constraint c ON c.conrelid = t.oid AND c.contype IN ('p', 'u', 'f', 'c', 'x')
LEFT JOIN LATERAL (
	SELECT array_agg(a.attname ORDER BY k.ord) AS names
	FROM unnest(c.conkey) WITH ORDINALITY AS k(num, ord)
	JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = k.num
) AS cn ON true
WHERE c.conname <> CASE WHEN c.contype = 'p' THEN t.relname || '_pkey' ELSE
	t.relname || '_' || coalesce(array_to_string(cn.names, '_') || '_', '') ||
	(CASE c.contype WHEN 'u' THEN 'key' WHEN 'f' THEN 'fkey' WHEN 'c' THEN 'check' ELSE 'excl' END) END
UNION ALL
SELECT 'database-007', t.relname || '.' || i.relname
FROM tables t JOIN pg_index x ON x.indrelid = t.oid JOIN pg_class i ON i.oid = x.indexrelid
WHERE NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conindid = x.indexrelid AND c.contype IN ('p', 'u', 'x'))
AND i.relname <> t.relname || '_' || array_to_string(ARRAY(
	SELECT a.attname FROM unnest(x.indkey::int2[]) WITH ORDINALITY AS k(num, ord)
	JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = k.num
	WHERE k.ord <= x.indnkeyatts ORDER BY k.ord), '_') || '_idx'
UNION ALL
SELECT 'database-022', t.relname || '.' || c.conname
FROM tables t JOIN pg_constraint c ON c.conrelid = t.oid AND c.contype = 'f'
WHERE NOT EXISTS (SELECT 1 FROM pg_index x WHERE x.indrelid = t.oid AND x.indisvalid AND x.indkey[0] = c.conkey[1])
UNION ALL
SELECT 'database-025', t.relname
FROM tables t
WHERE NOT EXISTS (
	SELECT 1 FROM pg_attribute a JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
	WHERE a.attrelid = t.oid AND a.attname = 'created_at' AND a.atttypid = 'timestamptz'::regtype
	AND a.attnotnull AND pg_get_expr(d.adbin, d.adrelid) = 'now()')
ORDER BY 1, 2`

// badCatalog breaks database-007 (children_parent), database-022 (no index on children.parent_id) and
// database-025 (children has no created_at). Table sound follows all three rules.
const badCatalog = `
CREATE TABLE parents (
	id uuid CONSTRAINT parents_pkey PRIMARY KEY,
	created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE children (
	id uuid CONSTRAINT children_pkey PRIMARY KEY,
	parent_id uuid NOT NULL CONSTRAINT children_parent REFERENCES parents (id)
);
CREATE TABLE sound (
	id uuid CONSTRAINT sound_pkey PRIMARY KEY,
	parent_id uuid NOT NULL CONSTRAINT sound_parent_id_fkey REFERENCES parents (id),
	created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sound_parent_id_idx ON sound (parent_id);
`

// catalogFindings returns the breaches that catalogQuery finds in the database behind conn.
func catalogFindings(t *testing.T, conn *sql.DB) []string {
	t.Helper()

	rows, err := conn.QueryContext(t.Context(), catalogQuery)
	if err != nil {
		t.Fatalf("read the catalog: %v", err)
	}

	defer func() { warn("close the rows", rows.Close()) }()

	var found []string

	for rows.Next() {
		var rule, subject string

		err = rows.Scan(&rule, &subject)
		if err != nil {
			t.Fatalf("scan a finding: %v", err)
		}

		found = append(found, rule+" "+subject)
	}

	err = rows.Err()
	if err != nil {
		t.Fatalf("read the findings: %v", err)
	}

	return found
}

// TestCatalogPassesMigrations expects the migrated schema to breach none of database-007, database-022
// and database-025.
func TestCatalogPassesMigrations(t *testing.T) {
	t.Parallel()

	url, conn := newDatabase(t)

	err := schema.Up(t.Context(), url)
	if err != nil {
		t.Fatalf("up: %v", err)
	}

	if found := catalogFindings(t, conn); len(found) != 0 {
		t.Fatalf("migrated catalog: findings %q, want none", found)
	}
}

// TestCatalogFlagsBreaches expects a misnamed constraint, a foreign key with no index and a table with no
// created_at to be found, and the sound table to pass.
func TestCatalogFlagsBreaches(t *testing.T) {
	t.Parallel()

	_, conn := newDatabase(t)

	_, err := conn.ExecContext(t.Context(), badCatalog)
	if err != nil {
		t.Fatalf("create the fixture: %v", err)
	}

	want := "database-007 children.children_parent, database-022 children.children_parent, database-025 children"

	if got := strings.Join(catalogFindings(t, conn), ", "); got != want {
		t.Fatalf("fixture catalog: findings %q, want %q", got, want)
	}
}
