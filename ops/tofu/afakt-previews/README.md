# Version previews for afakt

OpenTofu creates `afakt-preview-storybook` and `afakt-preview-docs`.
Both Workers return 404 until Wrangler uploads the sites. Wrangler manages
subsequent versions because the module ignores changes to script content.

## Deployment

Apply the module before the first upload to enable preview URLs for each
version and turn off the default `workers.dev` URLs. Neither
`wrangler versions upload` nor `wrangler preview` sets these options.
Deploy jobs can skip `wrangler triggers deploy`.

The sensitive `deploy_tokens` output maps each script name to a token with
Individual Workers Editor access to that Worker alone.
