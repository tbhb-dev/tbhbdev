# Design

This folder is the design system for tbhb.dev projects. It's a pnpm workspace whose packages publish to npm under the `@tbhb-dev` scope.

## Packages

| Package | Directory | Status |
| --- | --- | --- |
| `@tbhb-dev/tokens` | `packages/tokens/` | Design Tokens Community Group (DTCG) documents, private, unpublished |
| `@tbhb-dev/tokens-css` | `packages/tokens-css/` | CSS custom properties, private, unpublished |
| `@tbhb-dev/tokens-js` | `packages/tokens-js/` | JavaScript modules, private, unpublished |

## Workflow

Every change lands through a pull request. See the repository's `AGENTS.md` for the setup and the rules. The folder's dependencies stay inside `lib/`.

## Checks

The TypeScript, Astro, Storybook and token checks come from `lib/rules`: `bazelisk test //lib/design/...`. The Storybook tests need a Chromium that can start, so they run in CI.
