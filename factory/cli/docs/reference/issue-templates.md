# Issue templates and the definition of done

“The Definition of Done is a formal description of the state of the Increment when it meets the quality measures required for the product.” [Scrum Guide 2020](https://scrumguides.org/scrum-guide.html#commitment-definition-of-done)

Mountain Goat Software uses *conditions of satisfaction* for acceptance criteria, defining what must apply to a backlog item before a team marks it done. [Relationship Between Definition of Done and Conditions of Satisfaction](https://www.mountaingoatsoftware.com/agile/clarifying-the-relationship-between-definition-of-done-and-conditions-of-sa)

## Issue criteria and evidence

For most issue types, start with Outcome, one sentence stating the expected end state once the work finishes. Follow with Context and Acceptance criteria where applicable, then Verification. For a Defect, put Actual and Reproduction after Context. For a Spike, start with Question and put Decision after Context. Chores list their results in Verification. A Task starts with Description, followed by Verification.

Write 1 to 6 Reproduction steps as an ordered Markdown list. Start at `1.` and count up by one in the Markdown source. Use up to 20 visible words per step. The schema refuses bullets and `S1:`-style prefixes. If the steps are unknown, file a Task to find a reproduction.

Start each acceptance criterion and verification item with its ID, a colon, and a space, as in `- AC1: The preview opens`. Use `AC` for acceptance criteria and `V` for verification. Reserve `O` for a decision options list if a template adds one. Prefixes apply within each template. Start each list at 1 and count up by one, without leading zeros.

For issues with acceptance criteria, write one observable outcome per criterion and state the evidence in Verification. An evidence item can cover two or more criteria if the reader can tell which ones it proves.

| Issue type | Acceptance criteria | Verification | Out of scope (optional) |
| --- | --- | --- | --- |
| Feature | 2 to 5 | 1 to 3 | 1 to 3 |
| Chore | None | 1 to 3 | 1 to 3 |
| Defect | 1 to 3 | 1 to 3, including a `Regression test:` entry | 1 to 3 |
| Task | None | 1 to 3 | 1 to 3 |
| Spike | 1 to 3 | 1 to 3 | 1 to 3 |
| Plan | None | 1 to 3 | 1 to 3 |
| Research | None | 1 | 1 to 3 |
| Epic | 1 to 6 | 1 to 3 | 1 to 3 |
| Initiative | 1 to 6 | 1 to 3 | 1 to 3 |

Out of scope names what the issue deliberately leaves out. When there are exclusions, add the section after Verification and write 1 to 3 bullets of 3 to 20 visible words each, without ID prefixes. Omit the section when there are no exclusions. The section allows up to 60 visible words and 480 source characters.

Each criterion and verification item has 2 to 20 visible words, including its ID. The ID leaves room for 1 to 19 words of text. The Defect label `Regression test:` takes two of those words. The Reproduction section allows up to 1,100 source characters, and a Defect draft allows up to 260 visible words and 2,200 source characters.

A Spike's criteria describe what the findings must establish for the decision. Epic criteria describe observable parts of a capability, and Initiative criteria describe measurable results.

Initiatives have no parent, while an Epic requires an Initiative parent and a Feature requires an Epic parent. A Defect, Chore, or Spike can appear without a parent or under one. A Task requires a parent of any issue type except Task, and its draft allows up to 160 visible words and 1,300 source characters.

A Plan sequences related issues and has the same sections as a Chore, with Outcome, optional Context, Verification, and optional Out of scope, but it takes no work type. The draft allows up to 150 visible words and 1,500 source characters.

Research is an investigation that delivers a written report without a build or experiment, whereas a Spike runs an experiment. After a title that ends with a question mark, a Research issue requires Question, Decision, Scope, Deliverable location, and Verification in that order. The one Verification item states that the report exists at the stated deliverable location. A Research issue can appear without a parent or under an Epic or Initiative. The draft allows up to 170 visible words and 1,200 source characters.

For this repository, close completed work with evidence on the issue, such as a work note that links to a merged pull request or a recorded decision. In Verification, use `ci_enforced` with a reference to the continuous integration (CI) workflow or check that covers the outcome. At closure, link to the run that supplies the evidence.

## Related work

Put related GitHub issues in the optional `relates_to` front matter list.

```yaml
relates_to:
  - owner/repo#12
  - owner/other-repo#34
```

The filing code resolves each reference to the node ID of a GitHub Issue. After creating the issue, call the GraphQL mutation `addRelatesTo` with the node ID of the new issue as `issueId` and the node ID of each related issue as `relatedIssueId`. GitHub exposes the relationship through `Issue.relatesTo`. Both endpoints must be issues.

Put pull requests, commits, discussions, and web pages in an optional `## Related` section. Place it immediately after Out of scope if present, or after Verification otherwise. Write 1 to 8 dash bullets, each on one line. Start each bullet with an `https://` URL, a pull request reference in `owner/repo#N` form, or a commit reference in `owner/repo@sha` form with 4 to 40 hexadecimal digits. You can append a colon and a space followed by 1 to 12 visible words. The section counts toward the draft's word and character limits.

```markdown
## Related

- https://github.com/owner/repo/pull/17
- owner/repo#18: Follow-up pull request
- owner/repo@0123abc: Retry prototype
- https://github.com/owner/repo/discussions/19
- https://example.org/reports: Reader guide
```

The schema refuses GitHub issue URLs in Related. A bare `owner/repo#N` can refer to either kind of GitHub object, so use it in Related only for a pull request.

## Schema and rendering

Issue variants load the tools schemas alongside the local definitions in `factory/cli/schemas/issue-sections.cue`. Shared criterion and verification item rules require 2 to 20 visible words and reject standalone restatements such as “Tests pass.” Out of scope uses `#OutOfScopeSection` for every issue type, with its own item word floor and ordinary bullets. [Shared schemas](../../schemas/issue.cue)

Use `source` for provenance because issue body sections outside the imported variant refuse provenance sentences and can refuse hyphenated wiki links even in code, while slugs without hyphens pass.

Render the template with the supplied keys. Add optional sections in the preceding order when you have content for them. Add the Out of scope heading and its bullets together when there are exclusions.

Shared rules for titles cap length and reject ticket prefixes. Each Spike title must end with a question mark. Use an outcome for Initiative and a capability noun phrase for Epic. Feature uses `<Role> can <action>`, Task and Chore start with an imperative verb, and Defect uses `<Thing> <does wrong> when <condition>`. Separately, the kernel can check `#KernelChecks.titleShape` to warn about phrasing.

Use the imported variant only for the tracker import. It takes an assignee list and accepts Initiative, Epic, Feature, Defect, Chore, and Task as issue types. Area and role labels, parent, and `blocked_by` and `relates_to` references are optional. Set Source to the origin of the work. Import preserves the original Context, and refinement moves relationship prose to front matter or Related. Refinement keeps the Source value and assigns Work type and Priority as needed. Titles need at least one word and allow up to 256 visible characters. Required Context sections allow up to 450 visible words, 2,600 source characters, and 40 lines of code, and drafts allow up to 460 visible words and 2,700 source characters.

## Issue review

The schema checks each parent reference format. Next, the kernel fetches the parent to confirm its type. A reviewer still checks whether each criterion states one observable outcome and whether evidence covers the criteria and meets the Definition of Done.

When reviewing a draft, ask for an Out of scope section only if the work has explicit exclusions. Check that Related follows Verification when the draft has no exclusions. Ask authors to move prose labeled `Related work:` or `Related:` to front matter or the Related section as appropriate. Authors can quote literal labels using inline code or a code block.
