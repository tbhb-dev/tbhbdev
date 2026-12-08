# cspell:ignore rustfsadmin
"""The init command against a filesystem fake and shared o11y CLI test fixtures."""

import io
import os
import stat
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import override

import pytest
import tbhbops_cli.o11y.init as init_command
from tbhbops.o11y import init
from tbhbops_cli import cli
from tbhbops_cli.common import CliError
from tbhbops_cli.o11y import filesystem

DATA = Path("/data")
SOURCE = Path("/stack")
ALERTING = (
    "uid: discord\n"
    "# @O11Y_ALERT_EMAIL@ begin\n"
    "type: email\n"
    "addresses: $__env{O11Y_ALERT_EMAIL_TO}\n"
    "# @O11Y_ALERT_EMAIL@ end\n"
    "# @O11Y_ALERT_EMAIL@ off begin\n"
    "deleteContactPoints: email\n"
    "# @O11Y_ALERT_EMAIL@ off end\n"
)


@dataclass
class Fake:
    files: dict[Path, str] = field(default_factory=dict)
    modes: dict[Path, int] = field(default_factory=lambda: {DATA: stat.S_IFDIR | 0o755})
    owners: dict[Path, tuple[int, int]] = field(default_factory=dict)
    denied: set[Path] = field(default_factory=set)
    denied_calls: set[tuple[str, Path]] = field(default_factory=set)
    calls: list[tuple[object, ...]] = field(default_factory=list)

    def temporary_directory(self) -> Path:
        self.mkdir(Path("/temporary"))
        return Path("/temporary")

    def check(self, operation: str, path: Path) -> None:
        if (operation, path) in self.denied_calls or (
            "open",
            path,
        ) in self.denied_calls:
            msg = "sensitive exception text"
            raise PermissionError(msg)

    def prepare_output(self, path: Path) -> Path:
        for directory in (*reversed(path.parents), path):
            self.mkdir(directory)
        return path

    def lstat(self, path: Path) -> os.stat_result | None:
        self.check("lstat", path)
        if path in self.modes:
            return os.stat_result(
                (
                    self.modes[path],
                    0,
                    0,
                    1,
                    0,
                    0,
                    len(self.files.get(path, "")),
                    0,
                    0,
                    0,
                )
            )
        return None

    def socket_lstat(self, path: Path) -> os.stat_result | None:
        return self.lstat(path)

    def read_text(self, path: Path) -> str:
        self.check("read_text", path)
        if path in self.denied:
            msg = "sensitive exception text"
            raise PermissionError(msg)
        return self.files[path]

    def read_bytes(self, path: Path) -> bytes:
        return self.read_text(path).encode("latin1")

    def write_atomic(self, path: Path, text: str | bytes, mode: int) -> None:
        self.calls.append(("write", path, mode))
        self.files[path] = text.decode("latin1") if isinstance(text, bytes) else text
        self.modes[path] = stat.S_IFREG | mode

    def mkdir(self, path: Path) -> None:
        self.calls.append(("mkdir", path))
        self.modes[path] = stat.S_IFDIR | 0o700

    def chown(self, path: Path, uid: int, gid: int) -> None:
        self.calls.append(("chown", path, uid, gid))
        self.owners[path] = uid, gid

    def chmod(self, path: Path, mode: int) -> None:
        self.calls.append(("chmod", path, mode))
        self.modes[path] = stat.S_IFMT(self.modes[path]) | mode

    def list_dir(self, path: Path) -> tuple[str, ...]:
        self.check("list_dir", path)
        return tuple(sorted(p.name for p in self.modes if p.parent == path))

    def unlink(self, path: Path) -> None:
        self.calls.append(("unlink", path))
        del self.files[path]
        del self.modes[path]

    def rmdir(self, path: Path) -> None:
        self.calls.append(("rmdir", path))
        del self.modes[path]

    def rename(self, source: Path, target: Path) -> None:
        self.calls.append(("rename", source, target))
        for path in list(self.modes):
            if path == source or source in path.parents:
                new = target / path.relative_to(source)
                self.modes[new] = self.modes.pop(path)
                if path in self.files:
                    self.files[new] = self.files.pop(path)


def world(fs: Fake, uid: int = 0) -> cli.System:
    return replace(
        cli.real_system(), filesystem=fs, euid=uid, choice=lambda charset: charset[0]
    )


def render_fixture(fs: filesystem.Filesystem, source: Path = SOURCE) -> None:
    fs.mkdir(source)
    fs.mkdir(source / "config")
    fs.mkdir(source / "config/grafana")
    fs.mkdir(source / "config/grafana/provisioning")
    fs.mkdir(source / "config/loki")
    fs.mkdir(source / "config/loki/empty")
    fs.write_atomic(source / "compose.yaml", b"compose\r\n", 0o644)
    fs.write_atomic(source / "compose.tools.yaml", b"tools\n", 0o644)
    fs.write_atomic(
        source / "config/grafana/provisioning/alerting.yaml", ALERTING, 0o644
    )
    fs.write_atomic(
        source / "config/grafana/rules.yaml",
        "@O11Y_DISK_RESERVE_GB@ @O11Y_DISK_RESERVE_BYTES@\n",
        0o644,
    )
    fs.write_atomic(source / "config/loki/config.yaml", b"loki\x00\xff", 0o600)
    fs.write_atomic(source / "config/loki/executable", b"executable", 0o710)


def run(fs: Fake, *args: str, uid: int = 0) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = cli.run(
        ["o11y", "init", "--data-dir", str(DATA), *args], world(fs, uid), out, err
    )
    return code, out.getvalue(), err.getvalue()


GATEWAY_FILES = ("alert_gateway_url", "alert_gateway_secret")


def test_fresh_and_rerun() -> None:
    fs = Fake()
    code, out, err = run(fs)
    assert (code, err) == (0, "")
    assert out == "".join(f"init: generated {s.name}\n" for s in init.SECRETS) + (
        "init: wrote a placeholder alert_discord_webhook_url\n"
        "init: wrote an empty alert_smtp_password\n"
        "init: wrote a placeholder alert_gateway_url\n"
        "init: wrote a placeholder alert_gateway_secret\ninit: ok\n"
    )
    for s in init.SECRETS:
        p = DATA / "secrets" / s.name
        assert fs.files[p] == s.charset[0] * s.length + "\n"
        assert fs.owners[p] == (s.uid, s.gid)
        assert fs.modes[p] == stat.S_IFREG | 0o400
        assert fs.files[p].strip() not in out + err
    assert (
        fs.files[DATA / "secrets/s3.env"]
        == "AWS_ACCESS_KEY_ID="
        + "A" * 20
        + "\nAWS_SECRET_ACCESS_KEY="
        + "a" * 40
        + "\n"
    )
    assert fs.owners[DATA / "secrets/s3.env"] == (0, 0)
    assert fs.modes[DATA / "secrets/s3.env"] == stat.S_IFREG | 0o600
    assert fs.files[DATA / "secrets" / init.WEBHOOK] == init.PLACEHOLDER
    assert fs.files[DATA / "secrets" / init.SMTP] == ""
    assert_gateway_files(fs)
    for d in init.DIRECTORIES:
        assert fs.modes[DATA / d.name] == stat.S_IFDIR | d.mode
        assert fs.owners[DATA / d.name] == (d.uid, d.gid)
    before = fs.files.copy()
    assert run(fs) == (0, "init: ok\n", "")
    assert fs.files == before
    facts = init_command.gather(fs, DATA, 1)
    for s in init.SECRETS:
        assert fs.files[DATA / "secrets" / s.name].strip() not in repr(facts)


def assert_gateway_files(fs: Fake) -> None:
    url, secret = (DATA / "secrets" / name for name in GATEWAY_FILES)
    assert fs.files[url] == "http://127.0.0.1:9"
    assert fs.files[secret]
    for path in (url, secret):
        assert fs.modes[path] == stat.S_IFREG | 0o400
        assert fs.owners[path] == (472, 472)


def test_gateway_files_are_backfilled_and_configured_values_are_preserved() -> None:
    fs = Fake()
    assert run(fs)[0] == 0
    paths = [DATA / "secrets" / name for name in GATEWAY_FILES]
    for path in paths:
        fs.files.pop(path, None)
        fs.modes.pop(path, None)
    fs.modes[DATA / "grafana/grafana.db"] = stat.S_IFREG
    before = fs.files.copy()
    assert run(fs)[0] == 0
    assert_gateway_files(fs)
    assert {path: fs.files[path] for path in before} == before

    configured = dict(
        zip(paths, ("https://gateway.example.invalid", "configured"), strict=True)
    )
    for path, value in configured.items():
        fs.write_atomic(path, value, 0o600)
    assert run(fs) == (0, "init: ok\n", "")
    for path, value in configured.items():
        assert fs.files[path] == value
        assert fs.modes[path] == stat.S_IFREG | 0o400
        assert fs.owners[path] == (472, 472)


@pytest.mark.parametrize("name", GATEWAY_FILES)
def test_gateway_directory_is_refused_and_preserved(name: str) -> None:
    fs = Fake()
    assert run(fs)[0] == 0
    path = DATA / "secrets" / name
    fs.files.pop(path, None)
    fs.mkdir(path)
    fs.write_atomic(path / "keep", "keep", 0o600)
    before = fs.calls.copy()
    code, out, err = run(fs)
    assert (code, out) == (1, "")
    assert name in err and "expected a regular file" in err
    assert stat.S_ISDIR(fs.modes[path])
    assert fs.files[path / "keep"] == "keep"
    assert fs.calls == before


def test_root_and_dry_run() -> None:
    fs = Fake()
    assert run(fs, uid=1) == (1, "", "tbhbops o11y init: init requires root\n")
    assert fs.calls == []
    code, out, err = run(fs, "--dry-run", uid=1)
    assert (code, err) == (0, "")
    expected = init.plan(init_command.gather(fs, DATA, 1), (0, 0))
    assert isinstance(expected, init.Plan)
    assert out == "".join(f"{s}\n" for s in expected.steps)
    assert fs.calls == []


@pytest.mark.parametrize("status", ["missing", "invalid", "unreadable"])
def test_refusal_changes_nothing(status: str) -> None:
    name = "grafana_admin_password"
    fs = Fake()
    run(fs)
    p = DATA / "secrets" / name
    if status == "missing":
        fs.unlink(p)
    elif status == "invalid":
        fs.files[p] = "broken"
    else:
        fs.denied.add(p)
    fs.modes[DATA / "grafana/grafana.db"] = stat.S_IFREG
    fs.unlink(DATA / "secrets/rustfs.access_key")
    before = fs.files.copy(), fs.modes.copy(), fs.calls.copy()
    code, out, err = run(fs, "--dry-run", uid=1) if status == "unreadable" else run(fs)
    assert code == (3 if status == "unreadable" else 1)
    assert name in out + err
    assert (fs.files, fs.modes, fs.calls) == before
    assert "sensitive exception text" not in err


@pytest.mark.parametrize("status", ["missing", "invalid", "ok"])
def test_upgrade_from_grafana_owner_release(status: str) -> None:
    fs = Fake()
    run(fs)
    password = DATA / "secrets/grafana_agents_password"
    if status == "missing":
        fs.unlink(password)
    elif status == "invalid":
        fs.files[password] = "broken"
    fs.modes[DATA / "grafana/grafana.db"] = stat.S_IFREG
    before = fs.files.copy()
    facts = init_command.gather(fs, DATA, 0)
    assert facts.statuses == ("ok", "ok", "ok", status)
    assert facts.guards == (False, False, True, False)
    code, out, err = run(fs)
    assert (code, err) == (0, "")
    notice = {
        "missing": "init: generated grafana_agents_password\n",
        "invalid": "init: regenerated grafana_agents_password (invalid)\n",
        "ok": "",
    }[status]
    assert out == notice + "init: ok\n"
    assert fs.files[password] == "a" * 32 + "\n"
    assert fs.owners[password] == (472, 472)
    assert fs.modes[password] == stat.S_IFREG | 0o400
    assert {p: value for p, value in fs.files.items() if p != password} == {
        p: value for p, value in before.items() if p != password
    }


SYMLINKS = [
    DATA,
    Path("/"),
    *(DATA / d.name for d in init.DIRECTORIES),
    *(DATA / s.guard for s in init.SECRETS if s.guard is not None),
    *(
        DATA / "secrets" / n
        for n in [
            *(s.name for s in init.SECRETS),
            init.WEBHOOK,
            init.SMTP,
            *GATEWAY_FILES,
            "s3.env",
            ".tmp.s3.env",
            ".tmp.unknown",
            ".tmp.unsafe\nname",
        ]
    ),
]


@pytest.mark.parametrize("path", SYMLINKS)
def test_symlinks_are_refused(path: Path) -> None:
    fs = Fake()
    run(fs)
    fs.modes[path] = stat.S_IFLNK
    before = fs.calls.copy()
    assert run(fs) == (
        1,
        "",
        (
            "tbhbops o11y init: init: data dir must already exist and be a directory\n"
            if path == DATA
            else (
                f"tbhbops o11y init: refusing symlink {str(path)!r}; "
                "nothing was changed\n"
            )
        ),
    )
    assert fs.calls == before


def test_only_regular_leftovers_are_removed() -> None:
    fs = Fake()
    run(fs)
    fs.write_atomic(DATA / "secrets/.tmp.old", "interrupted", 0o600)
    fs.modes[DATA / "secrets/.tmp.directory"] = stat.S_IFDIR
    fs.write_atomic(DATA / "secrets/keep", "keep", 0o600)
    assert run(fs)[0] == 0
    assert DATA / "secrets/.tmp.old" not in fs.files
    assert DATA / "secrets/.tmp.directory" in fs.modes
    assert fs.files[DATA / "secrets/keep"] == "keep"


def test_empty_webhook_and_nonempty_smtp() -> None:
    fs = Fake()
    run(fs)
    fs.files[DATA / "secrets" / init.WEBHOOK] = ""
    fs.files[DATA / "secrets" / init.SMTP] = "smtp-test-value"
    assert run(fs) == (
        0,
        "init: wrote a placeholder alert_discord_webhook_url\ninit: ok\n",
        "",
    )
    assert fs.files[DATA / "secrets" / init.SMTP] == "smtp-test-value"


def test_generated_values_are_revalidated_and_bounded() -> None:
    fs = Fake()
    out = io.StringIO()
    step = init.GenerateSecret(init.Secret("test", "rustfsadminX", 11, "guard", 0, 0))
    values = iter("rustfsadmin" + "X" * 11)
    init_command.generate(step, fs, DATA, lambda _: next(values), out)
    assert fs.files[DATA / "secrets/test"] == "X" * 11 + "\n"
    assert fs.calls == [("write", DATA / "secrets/test", 0o600)]
    fs.calls.clear()
    draws = []

    def invalid_choice(charset: str) -> str:
        draws.append(charset)
        return "!"

    with pytest.raises(CliError, match=r"^could not generate a valid secret$"):
        init_command.generate(step, fs, DATA, invalid_choice, out)
    assert draws == [step.secret.charset] * (10 * step.secret.length)
    assert fs.calls == []


@pytest.mark.parametrize("error", [OSError, ValueError, OverflowError, UnicodeError])
def test_io_errors_do_not_quote_exception_text(error: type[Exception]) -> None:
    class Broken(Fake):
        @override
        def lstat(self, path: Path) -> os.stat_result | None:
            msg = f"sensitive exception text {path}"
            raise error(msg)

    assert run(Broken()) == (
        1,
        "",
        f"tbhbops o11y init: init: Gather . failed: {error.__name__}\n",
    )


@pytest.mark.parametrize("argv", [["o11y"], ["o11y", "init"]])
def test_required_arguments(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.parser().parse_args(argv)
    assert exc.value.code == 2


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        ([], "o11y prepare the observability stack"),
        (["o11y"], "init prepare host data directories and secrets"),
        (["o11y"], "render build a content-addressed release"),
    ],
)
def test_help(
    argv: list[str], expected: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.parser().parse_args([*argv, "--help"])
    assert exc.value.code == 0
    assert expected in " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize(
    ("value", "status"),
    [
        (None, "missing"),
        ("broken", "invalid"),
        ("A" * 19 + "X\n", "ok"),
        ("A" * 20 + " \n", "invalid"),
    ],
)
def test_gather_statuses(value: str | None, status: init.Status) -> None:
    fs = Fake()
    if value is not None:
        fs.write_atomic(DATA / "secrets/rustfs.access_key", value, 0o400)
    facts = init_command.gather(fs, DATA, 1)
    assert facts.statuses == (status, "missing", "missing", "missing")
    assert facts.guards == (False, False, False, False)


def test_unreadable_status_and_plan_incomplete() -> None:
    fs = Fake()
    run(fs)
    fs.denied.add(DATA / "secrets/rustfs.secret_key")
    assert init_command.gather(fs, DATA, 1).statuses == ("ok", "unreadable", "ok", "ok")
    assert run(fs, "--dry-run", uid=1) == (
        3,
        ("can't read rustfs.secret_key without root; plan incomplete\n"),
        "",
    )


def test_placeholder_writes_are_private() -> None:
    fs = Fake()
    for name in (init.WEBHOOK, init.SMTP, *GATEWAY_FILES):
        init_command.execute(
            init.WritePlaceholder(name), fs, DATA, lambda _: "!", io.StringIO()
        )
        assert fs.calls[-1] == ("write", DATA / "secrets" / name, 0o600)


def test_s3_env_preserves_keys_ending_in_x() -> None:
    fs = Fake()
    for s in init.SECRETS:
        fs.write_atomic(DATA / "secrets" / s.name, "X" * s.length + "\n", 0o400)
    init_command.execute(init.WriteS3Env(0, 0), fs, DATA, lambda _: "!", io.StringIO())
    assert (
        fs.files[DATA / "secrets/s3.env"]
        == "AWS_ACCESS_KEY_ID="
        + "X" * 20
        + "\nAWS_SECRET_ACCESS_KEY="
        + "X" * 40
        + "\n"
    )


def test_symlink_facts_have_only_the_unsafe_path() -> None:
    fs = Fake(modes={DATA: stat.S_IFLNK})
    assert init_command.gather(fs, DATA, 1) == init.Facts(
        (),
        (),
        webhook_empty=False,
        smtp_exists=False,
        leftovers=(),
        symlinks=(str(DATA),),
    )


@pytest.mark.parametrize("value", ["broken", "X" * 20 + " \n"])
def test_keys_that_change_after_gathering_cannot_enter_s3_env(value: str) -> None:
    fs = Fake()
    run(fs)
    fs.files[DATA / "secrets/rustfs.access_key"] = value
    fs.calls.clear()
    with pytest.raises(CliError, match=r"^canonical key changed during init$"):
        init_command.execute(
            init.WriteS3Env(0, 0), fs, DATA, lambda _: "!", io.StringIO()
        )
    assert fs.calls == []


def test_dry_run_never_prints_existing_values() -> None:
    fs = Fake()
    run(fs)
    values = ["X" * s.length for s in init.SECRETS]
    for spec, value in zip(init.SECRETS, values, strict=True):
        fs.files[DATA / "secrets" / spec.name] = value
    for args in [("--dry-run",), ()]:
        code, out, err = run(fs, *args)
        assert (code, err) == (0, "")
        for value in values:
            assert value not in out + err


@pytest.mark.parametrize(
    ("operation", "relative"),
    [
        ("lstat", "rustfs/.rustfs.sys"),
        ("lstat", "secrets/rustfs.access_key"),
        ("list_dir", "secrets"),
        ("open", "grafana/grafana.db"),
        ("open", "secrets"),
        ("read_text", "secrets/rustfs.access_key"),
    ],
)
@pytest.mark.parametrize("uid", [0, 1])
def test_inaccessible_facts(operation: str, relative: str, uid: int) -> None:
    fs = Fake()
    assert run(fs)[0] == 0
    fs.denied_calls.add((operation, DATA / relative))
    before = fs.calls.copy()
    code, out, err = run(fs, "--dry-run", uid=uid)
    if uid == 0:
        assert (code, out, err) == (
            1,
            "",
            "tbhbops o11y init: init: Gather . failed: PermissionError\n",
        )
    else:
        assert (code, err) == (3, "")
        assert "plan incomplete" in out
        assert relative in out or Path(relative).name in out
    assert "sensitive exception text" not in out + err
    assert fs.calls == before


@pytest.mark.skipif(
    filesystem.effective_uid() == 0, reason="requires a non-root process"
)
def test_non_root_inaccessible_directory(tmp_path: Path) -> None:
    data = tmp_path.resolve()
    private = data / "grafana"
    private.mkdir(mode=0o700)
    private.chmod(0)
    try:
        out, err = io.StringIO(), io.StringIO()
        code = cli.run(
            ["o11y", "init", "--data-dir", str(data), "--dry-run"],
            cli.real_system(),
            out,
            err,
        )
        assert code == 3
        assert err.getvalue() == ""
        assert (
            out.getvalue()
            == "init: can't inspect 'grafana/grafana.db'; plan incomplete\n"
        )
    finally:
        private.chmod(0o700)


@pytest.mark.parametrize("mode", [None, stat.S_IFREG, stat.S_IFLNK])
def test_data_directory_must_exist(mode: int | None) -> None:
    fs = Fake()
    if mode is None:
        del fs.modes[DATA]
    else:
        fs.modes[DATA] = mode
    for args in [(), ("--dry-run",)]:
        assert run(fs, *args) == (
            1,
            "",
            "tbhbops o11y init: init: data dir must already exist and be a directory\n",
        )
    assert fs.calls == []


@pytest.mark.parametrize("invalid", [False, True])
def test_generation_notice(invalid: bool) -> None:
    fs = Fake()
    assert run(fs)[0] == 0
    path = DATA / "secrets/grafana_admin_password"
    if invalid:
        fs.files[path] = "broken"
    else:
        fs.unlink(path)
    expected = (
        "regenerated grafana_admin_password (invalid)"
        if invalid
        else "generated grafana_admin_password"
    )
    assert run(fs) == (0, f"init: {expected}\ninit: ok\n", "")


def test_error_names_execution_step() -> None:
    class Broken(Fake):
        @override
        def chown(self, path: Path, uid: int, gid: int) -> None:
            if path == DATA / "secrets/grafana_admin_password":
                msg = "sensitive exception text"
                raise PermissionError(msg)
            super().chown(path, uid, gid)

    code, out, err = run(Broken())
    assert code == 1
    assert (
        err == "tbhbops o11y init: init: SetOwnerMode secrets/grafana_admin_password "
        "failed: PermissionError\n"
    )
    assert "sensitive exception text" not in out + err


@pytest.mark.parametrize(
    ("relative", "occurrence"),
    [
        (".", 1),
        ("..", 1),
        ("secrets", 2),
        ("secrets/.tmp.old", 1),
        ("secrets/rustfs.access_key", 2),
        ("rustfs/.rustfs.sys", 2),
        ("secrets/alert_discord_webhook_url", 2),
        ("secrets/alert_smtp_password", 2),
        ("secrets/alert_gateway_url", 2),
        ("secrets/alert_gateway_secret", 2),
    ],
)
@pytest.mark.parametrize("uid", [0, 1])
def test_each_fact_inspection_names_relative_path(
    relative: str, occurrence: int, uid: int
) -> None:
    class Denied(Fake):
        seen: int = 0

        @override
        def lstat(self, path: Path) -> os.stat_result | None:
            if path == (DATA / relative).resolve():
                self.seen += 1
                if self.seen == occurrence:
                    raise PermissionError
            return super().lstat(path)

    fs = Denied()
    fs.modes[DATA / "secrets"] = stat.S_IFDIR
    fs.modes[DATA / "secrets/.tmp.old"] = stat.S_IFREG
    expected = (
        (1, "", "tbhbops o11y init: init: Gather . failed: PermissionError\n")
        if uid == 0
        else (3, f"init: can't inspect {relative!r}; plan incomplete\n", "")
    )
    assert run(fs, "--dry-run", uid=uid) == expected
    assert fs.calls == []


@pytest.mark.parametrize(
    ("step", "path"),
    [
        (init.EnsureDir("loki", 10001, 10001), "loki"),
        (init.RemoveLeftover("secrets/.tmp.old"), "'secrets/.tmp.old'"),
        (init.GenerateSecret(init.SECRETS[0]), "secrets/rustfs.access_key"),
        (init.WritePlaceholder(init.WEBHOOK), "secrets/alert_discord_webhook_url"),
        (init.WriteS3Env(0, 0), "secrets/s3.env"),
        (init.SetOwnerMode("secrets/s3.env", 0, 0, 0o600), "secrets/s3.env"),
    ],
)
def test_io_error_context_for_each_step(
    step: init.Step, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def planned(_facts: init.Facts, _owner: tuple[int, int]) -> init.Plan:
        return init.Plan((step,))

    monkeypatch.setattr(init, "plan", planned)

    def fail(*_args: object) -> None:
        raise PermissionError

    monkeypatch.setattr(init_command, "execute", fail)
    assert run(Fake()) == (
        1,
        "",
        (
            f"tbhbops o11y init: init: {type(step).__name__} {path} "
            "failed: PermissionError\n"
        ),
    )


def test_init_help_reports_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.parser().parse_args(["o11y", "init", "--help"])
    assert exc.value.code == 0
    assert (
        "Prepare an existing data directory. Exit 3 means the plan is incomplete; "
        "refusal or I/O errors exit 1, usage errors exit 2."
        in " ".join(capsys.readouterr().out.split())
    )


def test_leftover_error_escapes_entry_name() -> None:
    class Broken(Fake):
        @override
        def unlink(self, path: Path) -> None:
            raise PermissionError

    fs = Broken()
    assert run(fs)[0] == 0
    name = "secrets/.tmp.unsafe\nname\x1b"
    fs.write_atomic(DATA / name, "interrupted", 0o600)
    code, _out, err = run(fs)
    assert code == 1
    assert err == (
        f"tbhbops o11y init: init: RemoveLeftover {name!r} failed: PermissionError\n"
    )
    assert name not in err
    assert err.count("\n") == 1
