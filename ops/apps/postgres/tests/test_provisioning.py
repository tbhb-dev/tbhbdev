# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Offline tests for shared Postgres provisioning SQL and vault runner."""

import os
import re
import stat
import subprocess
from pathlib import Path

APP = Path(__file__).parents[1]
PROVISION_SQL = APP / "provision.sql"
PROVISION_SH = APP / "provision.sh"
PROVISION_ENV = APP / "provision.env"

DATABASES = {
    "temporal": ("temporal", ["temporal"]),
    "temporal_visibility": ("temporal_visibility", ["temporal", "temporal_visibility"]),
    "factory": ("factory_owner", ["factory_owner", "factory_app", "factory_ro"]),
    "gateway": ("gateway_owner", ["gateway_owner", "gateway_app", "gateway_ro"]),
    "graph": ("graph_owner", ["graph_owner", "graph_app", "graph_ro"]),
}

LOGINS = list(
    dict.fromkeys(
        [
            r
            for _, roles in DATABASES.values()
            for r in roles
            if r != "temporal_visibility"
        ]
        + ["exporter_postgres", "pgbouncer_auth"]
    )
)


def test_provision_sql_databases_grants_and_revokes() -> None:
    sql = PROVISION_SQL.read_text(encoding="utf-8")
    for db, (owner, roles) in DATABASES.items():
        assert re.search(rf"CREATE DATABASE %I OWNER %I',\s*'{db}',\s*'{owner}'", sql)
        assert re.search(
            rf"REVOKE CONNECT,\s*CREATE,\s*TEMPORARY ON DATABASE {db} FROM PUBLIC;", sql
        )
        roles_re = r",\s*".join(roles)
        assert re.search(rf"GRANT CONNECT ON DATABASE {db} TO {roles_re};", sql)
        assert re.search(
            rf"\\connect {db}\b.*?REVOKE CREATE ON SCHEMA public FROM PUBLIC;",
            sql,
            re.DOTALL,
        )


def test_provision_sql_pins_extensions_and_scopes_graph_search_path() -> None:
    sql = PROVISION_SQL.read_text(encoding="utf-8")
    database_sections = re.split(r"^\\connect (\w+)\n", sql, flags=re.MULTILINE)
    extensions = {}
    for database, section in zip(
        database_sections[1::2], database_sections[2::2], strict=True
    ):
        statements = re.findall(r"^CREATE EXTENSION .*;$", section, re.MULTILINE)
        if statements:
            extensions[database] = statements

    assert extensions == {
        "factory": ["CREATE EXTENSION IF NOT EXISTS age VERSION '1.8.0';"],
        "graph": [
            "CREATE EXTENSION IF NOT EXISTS age VERSION '1.8.0';",
            "CREATE EXTENSION IF NOT EXISTS pg_textsearch VERSION '1.6.1';",
        ],
    }
    assert re.findall(r"^ALTER ROLE .*search_path.*;$", sql, re.MULTILINE) == [
        f'ALTER ROLE {role} IN DATABASE graph SET search_path = ag_catalog, "$user", public;'
        for role in DATABASES["graph"][1]
    ]


def test_provision_sql_logins_limits_timeouts_and_infra() -> None:
    sql = PROVISION_SQL.read_text(encoding="utf-8")
    assert "SET password_encryption = 'scram-sha-256';" in sql
    assert "'temporal_visibility'" in sql
    assert "GRANT temporal_visibility TO temporal;" in sql
    assert "GRANT pg_monitor TO exporter_postgres;" in sql
    assert "CREATE SCHEMA IF NOT EXISTS pgbouncer_auth" in sql
    assert "CREATE OR REPLACE FUNCTION pgbouncer_auth.get_auth(" in sql
    assert "SECURITY DEFINER" in sql
    assert "FROM pg_catalog.pg_authid" in sql
    assert (
        "GRANT EXECUTE ON FUNCTION pgbouncer_auth.get_auth(text) TO pgbouncer_auth;"
        in sql
    )

    assert "ALTER ROLE %I WITH LOGIN" in sql
    assert "CONNECTION LIMIT %s" in sql
    assert "ALTER ROLE %I SET statement_timeout =" in sql
    assert "ALTER ROLE %I SET idle_in_transaction_session_timeout =" in sql
    assert "ALTER ROLE %I SET lock_timeout =" in sql
    assert "ALTER ROLE %I SET default_transaction_read_only = on" in sql

    for role in LOGINS:
        assert re.search(
            rf"\('{role}',\s*:'{role}_password',\s*\d+,\s*'\d+s',\s*'\d+s',\s*(?:'\d+s'|NULL),\s*(?:true|false)\)",
            sql,
        )

    for client in ("factory", "gateway", "graph"):
        assert re.search(rf"\('{client}_ro',[^)]*,\s*true\)", sql)


def test_provision_sql_grants_app_and_ro_roles_on_tables() -> None:
    sql = PROVISION_SQL.read_text(encoding="utf-8")
    for client in ("factory", "gateway", "graph"):
        block = re.search(rf"\\connect {client}\n(.*?)(?=\\connect|\Z)", sql, re.DOTALL)
        assert block
        body = block.group(1)
        owner, app, ro = f"{client}_owner", f"{client}_app", f"{client}_ro"
        assert f"GRANT USAGE ON SCHEMA public TO {app}, {ro};" in body
        assert (
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public "
            f"TO {app};"
        ) in body
        assert f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {ro};" in body
        assert (
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA public "
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {app};"
        ) in body
        assert (
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA public "
            f"GRANT SELECT ON TABLES TO {ro};"
        ) in body


def _make_fake_psql(
    tmp_path: Path, exit_code: int = 0, capture: Path | None = None
) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake_psql = bin_dir / "psql"
    sink = str(capture) if capture is not None else "/dev/null"
    fake_psql.write_text(
        f"#!/usr/bin/env bash\ncat > {sink!r}\nexit {exit_code}\n",
        encoding="utf-8",
    )
    fake_psql.chmod(fake_psql.stat().st_mode | stat.S_IEXEC)
    return bin_dir


def _provision_env(
    bin_dir: Path,
    userlist_file: Path,
    pgbouncer_password: str,
    prefix: str = "dummy",
) -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["PGBOUNCER_USERLIST_FILE"] = str(userlist_file)
    for role in LOGINS:
        env[f"{role.upper()}_PASSWORD"] = f"{prefix}-{role}-secret"
    env["PGBOUNCER_AUTH_PASSWORD"] = pgbouncer_password
    return env


def _run_provision(
    env: dict[str, str], check: bool = True
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(PROVISION_SH)], check=check, env=env, capture_output=True, text=True
    )


def test_provision_env_and_runner_require_resolved_vault_refs(tmp_path: Path) -> None:
    env_text = PROVISION_ENV.read_text(encoding="utf-8")
    for role in LOGINS:
        assert (
            f"{role.upper()}_PASSWORD=op://${{POSTGRES_SECRETS_VAULT}}/{role}/password"
            in env_text
        )

    psql_input = tmp_path / "psql_input.sql"
    bin_dir = _make_fake_psql(tmp_path, capture=psql_input)
    userlist_file = tmp_path / ".secrets" / "pgbouncer_userlist"
    env = _provision_env(bin_dir, userlist_file, "op://vault/pgbouncer_auth/password")
    for role in LOGINS:
        env[f"{role.upper()}_PASSWORD"] = f"op://vault/{role}/password"

    unresolved = _run_provision(env, check=False)
    assert unresolved.returncode != 0
    assert "Unresolved vault reference" in unresolved.stderr

    ok = _run_provision(
        _provision_env(bin_dir, userlist_file, "fake-secret-value", prefix="fake")
    )
    assert "fake-secret-value" not in ok.stdout + ok.stderr
    rendered = psql_input.read_text(encoding="utf-8")
    for role in LOGINS:
        expected = (
            "fake-secret-value" if role == "pgbouncer_auth" else f"fake-{role}-secret"
        )
        assert f"\\set {role}_password '{expected}'" in rendered


def test_provision_sh_updates_pgbouncer_userlist_idempotently(tmp_path: Path) -> None:
    bin_dir = _make_fake_psql(tmp_path)
    userlist_file = tmp_path / ".secrets" / "pgbouncer_userlist"

    first = _run_provision(_provision_env(bin_dir, userlist_file, "dummy-pgbouncer-1"))
    assert "dummy-pgbouncer-1" not in first.stdout + first.stderr
    assert stat.S_IMODE(userlist_file.parent.stat().st_mode) == 0o750
    assert stat.S_IMODE(userlist_file.stat().st_mode) == 0o640
    assert userlist_file.read_text(encoding="utf-8").splitlines() == [
        '"pgbouncer_auth" "dummy-pgbouncer-1"'
    ]

    userlist_file.write_text(
        '"other_user" "other-dummy-secret"\n'
        '"pgbouncer_auth" "dummy-pgbouncer-1"\n'
        '"another_user" "another-dummy-secret"\n',
        encoding="utf-8",
    )

    second = _run_provision(
        _provision_env(bin_dir, userlist_file, 'dummy-"pgbouncer"-2')
    )
    assert 'dummy-"pgbouncer"-2' not in second.stdout + second.stderr
    lines = userlist_file.read_text(encoding="utf-8").splitlines()
    assert lines == [
        '"other_user" "other-dummy-secret"',
        '"another_user" "another-dummy-secret"',
        '"pgbouncer_auth" "dummy-""pgbouncer""-2"',
    ]
    assert sum(1 for line in lines if line.startswith('"pgbouncer_auth" ')) == 1


def test_provision_sh_does_not_write_userlist_when_psql_fails(tmp_path: Path) -> None:
    bin_dir = _make_fake_psql(tmp_path, exit_code=1)
    userlist_file = tmp_path / ".secrets" / "pgbouncer_userlist"

    result = _run_provision(
        _provision_env(bin_dir, userlist_file, "dummy-pgbouncer-fail"), check=False
    )
    assert result.returncode != 0
    assert not userlist_file.exists()


def test_postgres_gitignore_ignores_secrets() -> None:
    gitignore = (APP / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/.secrets/" in gitignore
