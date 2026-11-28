# vale-tbhb-dev

Shared [Vale][vale] rules and public vocabulary for `tbhb-dev` repositories.
Keep repository-specific and private vocabulary in the repository's own
`project` style or vocabulary.

## Rules

| Rule | Reports |
| --- | --- |
| `Semicolons` | Semicolons in prose. |
| `IssueReferences` | Bare `#17` references. Use `tbhb-dev/<repo>#17` or a link. |
| `LineReferences` | File and line references like `src/app.py:123`. Link to the relevant line. |
| `Acronyms` | Uppercase abbreviations without an expansion. Spell them out on first use. |

The package enables the public vocabulary under `config/vocabularies/tbhbdev/`.
[`accept.txt`][accept] accepts `NATS`. The empty [`reject.txt`][reject] supplies
terms for the built-in `Vale.Avoid` rule when `Vale` is active.
The `exceptions` list in [`Acronyms.yml`][acronyms] has a marked spot for pm's
separate migration.

Existence-only criteria stay out of the rules. Phrases like `exists` and
`is present` also describe legitimate preconditions and observable behavior.
A pattern that matches those phrases would flag both uses.

## Markdown front matter

Vale [parses front matter][frontmatter] into a `text.frontmatter.<key>` scope
for each string field and leaves lists and maps alone. The package
uses those scopes to lint `title`, `description`, `summary`, and other
prose fields. It sets [`IgnoredScopes`][ignored] for metadata such as `type`,
`tags`, `id`, `path`, and `date`. Add any repository-specific metadata scopes
to `IgnoredScopes` in the repository's `.vale.ini`.

Keep the Markdown section on Vale's built-in parser. A [View][views]
extracts prose from a structured file and takes over the parsing of files
that match its section.

## Commit messages

The `TbhbdevCommit` [TextFSM][textfsm] view captures the subject and body
and skips the `Generated-by`, `Assisted-by`, and `Merged-by` trailer lines
and their indented continuations. The template identifies these trailers
by their line prefix. Vale parses the captured prose as Markdown, which
excludes inline code and code blocks, whether fenced or indented.
TextFSM reads one line at a time. In a nested example, it can mistake an
inner fence of four or more characters for the outer closing fence and
filter trailer-like lines inside the example.

In a `commit-msg` hook, pass the message file on standard input. The `--path`
argument selects the `COMMIT_EDITMSG` section in `.vale.ini`.

```sh
#!/bin/sh
exec vale --path=COMMIT_EDITMSG < "$1"
```

[vale]: https://vale.sh
[accept]: ../config/vocabularies/tbhbdev/accept.txt
[reject]: ../config/vocabularies/tbhbdev/reject.txt
[acronyms]: Acronyms.yml
[frontmatter]: https://docs.vale.sh/formats/front-matter
[ignored]: https://docs.vale.sh/keys/ignoredscopes
[views]: https://docs.vale.sh/topics/views
[textfsm]: https://docs.vale.sh/guides/textfsm
