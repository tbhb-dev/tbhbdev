# Workers for docs

OpenTofu creates two Workers on tbhb.dev's Cloudflare account. Both return
404 until Wrangler uploads the docs. Wrangler manages later script versions.

## Deployment

Use a dedicated backend key when initializing this root. Apply the module
before the first upload so OpenTofu can configure both Workers' URLs.

| Worker | Serves | `workers.dev` URL | Version preview URLs |
| --- | --- | --- | --- |
| `awerk-preview-docs` | Pull request docs | off | on |
| `awerk-latest-docs` | Docs from `main` | on | off |

The sensitive `deploy_tokens` output maps each script name to a token with
Individual Workers Editor access to that Worker alone.
