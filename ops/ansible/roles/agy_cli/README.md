# Antigravity command-line tool

This role installs a pinned release for the `agent` account on Apple silicon macOS and Linux x86_64. It checks the archive against the published hash and unpacks `antigravity` under `~/.local/share/agy/<version>/`, alongside any other versions.

Set `agy_cli_activate: true` to create `~/.local/bin/agy` when that path is free. The role preserves existing files and links. The installed binary must report the pinned version. An existing regular file at the active path must exit with status zero when run with `--version`.

Sign-in is a separate step for an authorized person. The role leaves sign-in files and directories untouched.

When updating the pin, update `agy_cli_version`, `agy_cli_build`, and `agy_cli_sha512` together using both platform manifests.

Run the Molecule scenario with `bash molecule/run.sh agy_cli` from `ops/ansible` on Linux x86_64 with Docker.
