---
okf_version: "0.2"
---

# Tools docs

## Architecture

* [Architecture](architecture/index.md) - The architecture of `tbhbdev-next`, the Go command-line tool.

## Designs

* [GitHub read commands](design/gh-read-commands.md) - GitHub queries, compact output, event waits, and one rule for agent use of the command-line tool.
* [Command-line tool structure](design/structure.md) - The rules for modules, imports, layers, commands, and sizes, and the check that enforces each.
* [Configuration sources and loader](design/configuration.md) - Inventory of every CLI configuration source, the IO-free frozen models that represent them, and the single loader that reads them.

## Reference

* [GitHub administration](reference/admin.md) - Administrative REST calls, refusal codes, token scope, and audit records.
* [Decision record commands](reference/adr.md) - Drafting architecture decision records from GitHub Decision issues.
* [Frontmatter reference](reference/frontmatter.md) - The frontmatter fields of a Markdown file, their values, and how they map to commit trailers.
* [Config](reference/config.md) - The user configuration file and deployment settings.
* [Environment reference](reference/environment.md) - Environment variable bindings, defaults, owners, secret flags, and planned ports generated from the schema registry.
* [Analytics](reference/analytics.md) - Database migrations, catalog checks, connection settings, and server tests.
* [Secrets](reference/secrets.md) - Secret storage, access, and item management through 1Password.
* [`Gitleaks` check](reference/gitleaks-check.md) - Checks for secrets before posting text.
* [Prose check](reference/prose-check.md) - Runs Vale, cspell, and rumdl before posting prose.
* [Agent hosts](reference/agent-hosts.md) - Config and credentials for agent hosts.
* [Content writes](reference/content.md) - Shared GitHub content validation and writes for plugins.
* [Content model](reference/content-model.md) - Markdown normalization, source spans, and content metrics.
* [Plugins](reference/plugins.md) - Configuration from installed packages.
* [Agent commands](reference/agent-tools/commands.md) - Interim agent commands, installation, and harness hooks.
* [Agent configuration](reference/agent-tools/agent-configuration.md) - Agent settings, run requests, and host preparation.
* [Agent isolation limits](reference/agent-tools/agent-isolation-limits.md) - Agent isolation constraints, coordination, and cleanup.
* [agy brain directories](reference/agent-tools/agy-brain-directories.md) - How an agy run maps to its brain directory, and which brain files a reader may open.
* [Secret scan](reference/agent-tools/secret-scan.md) - Secret scanning for pull request and merge messages.
* [No self-approval](reference/agent-tools/no-self-approval.md) - Pull request authorship, approval guards, and closing commands.
* [Review drafts](reference/agent-tools/review-drafts.md) - Drafting and checking pull request reviews.
* [Repository settings](reference/agent-tools/repository-settings.md) - Standard repository settings and bootstrap behavior.
* [Monorepo import](reference/agent-tools/monorepo.md) - Mapping, importing and verifying a public repository's files at one commit.
* [GitHub polling](reference/agent-tools/github-polling.md) - GitHub event delivery, polling guards, and request budgets.
