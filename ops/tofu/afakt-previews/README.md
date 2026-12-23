# Workers for afakt

OpenTofu creates three Workers. `afakt-preview-storybook` and
`afakt-preview-docs` hold pull request previews. `afakt-latest-docs` serves the
docs of afakt's `main` branch. All three return 404 until Wrangler uploads the
sites. Wrangler manages later versions because the module ignores changes to
script content.

The directory keeps the name `afakt-previews`, although `afakt-latest-docs` is
not a preview. A later rename could call it `afakt-workers`. That would also
move the companion settings folder.

## Deployment

Apply the module before the first upload. Neither `wrangler versions upload` nor
`wrangler preview` sets the URL options below, so deploy jobs can skip
`wrangler triggers deploy`.

| Worker | `workers.dev` URL | Version preview URLs |
| --- | --- | --- |
| `afakt-preview-storybook` | off | on |
| `afakt-preview-docs` | off | on |
| `afakt-latest-docs` | on | off |

The sensitive `deploy_tokens` output maps each script name to a token with
Individual Workers Editor access to that Worker alone.
