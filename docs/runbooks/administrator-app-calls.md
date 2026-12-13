# Make administrator calls

Use `tbhbdev admin` to make policy-checked GitHub API calls through the administrator App. The command needs an `enabled` marker in its audit directory and access to the App's key through 1Password Connect.

## Configure access

Set these keys in the `[admin]` table. Replace the example values with your vault and item. For the file location, see [User configuration](../../factory/cli/docs/reference/config.md).

```toml
[admin]
vault = "vault-admin"
item = "item-admin"
protected_repositories = ["tbhb-dev/widget"]
```

- `vault` stores the name or ID of the 1Password vault that holds the App's key item. `--vault` overrides it.
- `item` stores the name or ID of the item whose `private_key` field holds the App's key. `--item` overrides it.
- `protected_repositories` is an optional list of `OWNER/REPO` strings. The command refuses to archive these repositories and the monorepo.

## Set and read a repository variable

Replace `tbhb-dev/widget` with the repository you intend to change. The `variable` command updates the GitHub Actions variable or creates it if it doesn't exist.

```sh
tbhbdev admin variable tbhb-dev/widget RELEASE_CHANNEL stable \
  --reason 'Set the release channel'
tbhbdev admin call GET /repos/tbhb-dev/widget/actions/variables/RELEASE_CHANNEL \
  --reason 'Verify the release channel'
```

In the JSON response from `GET`, check that `name` is `RELEASE_CHANNEL` and `value` is `stable`.

## Call another endpoint

Use `tbhbdev admin call METHOD PATH --reason 'Describe the purpose'`. Start `PATH` with a slash (`/`), as in `/repos/tbhb-dev/widget`. Supply a request body with `--json FILE` or use `--json -` to read it from standard input. Add `--dry-run` to check policy without sending the request to GitHub.

See the [GitHub administration reference](../../factory/cli/docs/reference/admin.md) for the endpoint policy and audit behavior.
