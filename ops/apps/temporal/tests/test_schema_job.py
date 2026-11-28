import os
import re
import stat
import subprocess
from pathlib import Path

APP_DIR = Path(__file__).parents[1]
SCHEMA_JOB = APP_DIR / "schema-job.sh"
ROLES_SQL = APP_DIR / "roles.sql"


def _write_fake_sql_tool(tmp_path: Path, body: str) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tool = bin_dir / "temporal-sql-tool"
    tool.write_text("#!/bin/sh\nset -eu\n" + body)
    tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    return bin_dir


def _run_schema_job(
    bin_dir: Path, extra_env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "POSTGRES_SEEDS": "db-host-placeholder",
        "POSTGRES_USER": "app-user-placeholder",
        "POSTGRES_PWD": "app-password-placeholder",
    }
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        ["sh", str(SCHEMA_JOB)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_schema_job_exists_and_starts_with_set_eu() -> None:
    assert SCHEMA_JOB.is_file()
    lines = SCHEMA_JOB.read_text().splitlines()
    assert lines[0] == "#!/bin/sh"
    non_comment = [
        line.strip()
        for line in lines[1:]
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert non_comment[0] == "set -eu"


def test_files_name_no_host_domain_or_address() -> None:
    for path in (SCHEMA_JOB, ROLES_SQL):
        text = path.read_text()
        assert not re.search(r"--ep\s+(?!\"\$)[A-Za-z0-9._-]+", text)
        assert not re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text)
        assert not re.search(
            r"\b[a-z0-9-]+\.(?:com|net|org|dev|io|ts\.net|internal|local)\b",
            text,
            re.IGNORECASE,
        )
        assert not re.search(r"https?://", text)


def test_schema_job_creates_sets_up_and_updates_both_databases(
    tmp_path: Path,
) -> None:
    log = tmp_path / "calls.log"
    bin_dir = _write_fake_sql_tool(
        tmp_path,
        f'printf "%s|%s\\n" "$SQL_PASSWORD" "$*" >> "{log}"\n',
    )

    result = _run_schema_job(bin_dir)

    assert result.returncode == 0, result.stderr
    assert log.read_text().splitlines() == [
        "app-password-placeholder|--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal create",
        "app-password-placeholder|--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal setup-schema -v 0.0",
        "app-password-placeholder|--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal update-schema -d /etc/temporal/schema/postgresql/v12/temporal/versioned",
        "app-password-placeholder|--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal_visibility create",
        "app-password-placeholder|--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal_visibility setup-schema -v 0.0",
        "app-password-placeholder|--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal_visibility update-schema -d /etc/temporal/schema/postgresql/v12/visibility/versioned",
    ]


def test_schema_job_is_safe_on_already_setup_database(tmp_path: Path) -> None:
    log = tmp_path / "calls.log"
    bin_dir = _write_fake_sql_tool(
        tmp_path,
        f"""\
printf "%s|%s\\n" "$SQL_PASSWORD" "$*" >> "{log}"
case " $* " in
  *" create "*)
    echo 'pq: database already exists' >&2
    exit 1
    ;;
esac
""",
    )

    result = _run_schema_job(bin_dir, {"SQL_PASSWORD": "sql-password-placeholder"})

    assert result.returncode == 0, result.stderr
    assert log.read_text().splitlines() == [
        "sql-password-placeholder|--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal create",
        "sql-password-placeholder|--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal update-schema -d /etc/temporal/schema/postgresql/v12/temporal/versioned",
        "sql-password-placeholder|--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal_visibility create",
        "sql-password-placeholder|--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal_visibility update-schema -d /etc/temporal/schema/postgresql/v12/visibility/versioned",
    ]


def test_schema_job_sets_up_precreated_empty_database(tmp_path: Path) -> None:
    log = tmp_path / "calls.log"
    marker_dir = tmp_path / "markers"
    marker_dir.mkdir()
    bin_dir = _write_fake_sql_tool(
        tmp_path,
        f"""\
printf "%s\\n" "$*" >> "{log}"
db=""
prev=""
for arg in "$@"; do
  if [ "$prev" = "--db" ]; then
    db=$arg
  fi
  prev=$arg
done
case " $* " in
  *" create "*)
    echo "pq: database \\"$db\\" already exists" >&2
    exit 1
    ;;
  *" setup-schema "*)
    : > "{marker_dir}/$db"
    ;;
  *" update-schema "*)
    if [ ! -f "{marker_dir}/$db" ]; then
      echo 'pq: relation "schema_version" does not exist' >&2
      exit 1
    fi
    ;;
esac
""",
    )

    result = _run_schema_job(bin_dir)

    assert result.returncode == 0, result.stderr
    assert log.read_text().splitlines() == [
        "--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal create",
        "--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal update-schema -d /etc/temporal/schema/postgresql/v12/temporal/versioned",
        "--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal setup-schema -v 0.0",
        "--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal update-schema -d /etc/temporal/schema/postgresql/v12/temporal/versioned",
        "--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal_visibility create",
        "--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal_visibility update-schema -d /etc/temporal/schema/postgresql/v12/visibility/versioned",
        "--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal_visibility setup-schema -v 0.0",
        "--plugin postgres12 --ep db-host-placeholder -p 5432 -u app-user-placeholder --db temporal_visibility update-schema -d /etc/temporal/schema/postgresql/v12/visibility/versioned",
    ]


def test_schema_job_fails_on_unexpected_database_error(tmp_path: Path) -> None:
    bin_dir = _write_fake_sql_tool(
        tmp_path,
        """\
echo 'dial tcp: connection refused' >&2
exit 1
""",
    )

    result = _run_schema_job(bin_dir)

    assert result.returncode != 0
    assert "connection refused" in result.stderr


def test_roles_sql_defines_first_run_roles() -> None:
    assert ROLES_SQL.is_file()
    sql = ROLES_SQL.read_text()
    assert "SET password_encryption = 'scram-sha-256';" in sql
    assert "CREATE ROLE temporal LOGIN CREATEDB PASSWORD :'temporal_password';" in sql
    assert "CREATE ROLE temporal_exporter LOGIN PASSWORD :'exporter_password';" in sql
    assert "GRANT pg_monitor TO temporal_exporter;" in sql
