# `docs/`

Repository-wide documentation, architecture notes, and decision records belong here.
Contributors and automation read `docs/`. Products depend on `lib/` only and must not use `factory/` internals. The factory must not depend on a product.

## Index

- [Project glossary](glossary.md) — Definitions of core terms used across the repository.
- [Agent models](agent-models/README.md) — Model roster and observations.
- [Constitution](constitution/README.md) — Full draft text of the factory constitution.
- [Models](models/README.md) — Formal and semi-formal system models.

## Practices

- [Standard for writing standards](standards/standards.md) — How to write and change a repository standard.
- [Human command-line experience](standards/ux-cli-human.md) — Help, flags, errors, and accessible terminal output.
