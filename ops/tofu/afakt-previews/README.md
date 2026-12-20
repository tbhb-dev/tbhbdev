# Version previews for afakt

OpenTofu creates `afakt-preview-storybook` and `afakt-preview-docs`.
Each Worker returns 404 until Wrangler uploads the site. The module ignores
later script changes so Wrangler can manage versions.

Each script enables version preview URLs and turns off the default
`workers.dev` URL for each script. Apply these settings before the first
preview upload. Neither `wrangler versions upload` nor `wrangler preview`
sets them. The deploy job can skip `wrangler triggers deploy`.

The sensitive `deploy_tokens` output maps each script name to a token with
Individual Workers Editor access to that Worker alone.
