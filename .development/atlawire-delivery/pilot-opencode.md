# OpenCode guide-only pilot

Scope: three OpenCode agent sessions with the installed 0.9.18 wheel on PATH and
the saved read-only profile, each given only
[AGENT-QUICKSTART](../../docs/AGENT-QUICKSTART.md) and its linked
research-coverage note. Each round used a fresh context. No source, tests or
delivery notes were readable by a pilot, no credentials were inspected, and every
call was read-only. Fixture identities (issue keys, page and PR ids, repository
names) stay out of this file.

## Round 1 — scoped reconnaissance (5 tasks, 15 calls)

| Task | Result | Observation |
|---|---|---|
| Version and `whoami` | PASS | 0.9.18; all three products `ok`, exit 0 |
| Bounded JQL plus one exact issue read | PASS | `truncated`/`total` in the envelope; key, status and summary matched the search row |
| Bounded CQL plus one page read | PASS | page id, space key and version explicit; sub-second calls |
| Repository PR list plus one PR read | PASS | default state hid merged PRs; `--state ALL` returned them; state and commit range readable |
| Federated `find` plus one opened hit | PASS with caveat | top Confluence hit was an attachment, which no documented command opens |

Largest observed latency: one `prs --state ALL` call at ~4.4 s; the federated
`find` over three products at ~3.8 s. No traceback, token, cookie, redirect or
write was observed; the one failure was a clean `Error:` line with exit 1.

## Documentation gaps found and fixed

1. `find` can return a Confluence **attachment** row that `page <id>` refuses.
   The guide now says so and points to the parent page id and
   `read confluence.content.attachments`.
2. `issue --json` prints the server issue envelope, not the short projection the
   guide implied. Documented as an explicit exception.
3. `prs`/`my-prs` default to `--state OPEN`; merged and declined changes need an
   explicit state. Documented with the allowed values.
4. `repos PROJECT` needs the project key, and `repos` rows do not carry it.
   Documented with the `projects` → `PROJECT/slug` step.
5. A capped `jql --json` adds a truncation note on stderr. Documented.
6. `atlawire --version` was undocumented. Documented.
7. `page` given a non-page id exits 1 through an identity check, not an HTTP
   failure. Added to the exit-code contract.
8. `cql` default `--limit` (25) was missing from the caps list.

## Round 2 — extended sampling (20 tasks, 33 calls)

Result: **18/20 PASS (90%), 2 PARTIAL, 0 BLOCKED**, within a 40-call budget. The
CLI/Python split was covered by one documented Python read; the two PARTIALs were
guide gaps, not tool failures, and both are fixed below.

Covered: version and `whoami`; `--catalog` offline (byte-identical output with
all proxies pointed at a dead port); JQL with truncation note and one exact issue
read; comment page with `truncated`/`total`; `--expand changelog` replacing the
default expansion; `mine`; a registry attachment read with a byte receipt that
matched the server size; CQL plus one page read; page attachments as metadata
only; `page --markdown`; `spaces`; `projects`/`repos` and a composed `PROJECT/slug`;
PR default state versus `--state ALL`; `pr show`/`pr files`; pinned `file --at`;
pinned `grep-repo` with `truncated`/`complete`; indexed `search` with
`matchEvidence`; federated `find` with `budget`/`complete`/`errors`; and the
documented usage-error and read-failure shapes (exit 2 and exit 1, empty stdout,
one `Error:` line).

## Documentation gaps found in round 2 and fixed

1. `page --markdown` never said what it converts. Now documented as a local
   storage-XHTML to Markdown rendering with a 1,000,000-character literal
   fallback and no macro expansion.
2. The guide named no Python read call. Now documented with
   `atlawire.read_operation(...)`, `atlawire.operations.read_binary(...)`,
   `list_operations()` and `describe_operation(id)`, plus one runnable example
   that resolves the saved pair in process and prints only the key and status id.
3. `issue-comments --json` reports truncation in the envelope but adds no stderr
   note; the guide promised the note unconditionally. Corrected to the TSV form.
4. `mine` and `spaces` return bare arrays even when `--limit` cuts the result.
   Added to the completeness contract as a bounded page.
5. `--catalog.operations` lists three canonical reads, so it must not be used to
   conclude that no operation exists. Pointed at `atlawire operations`.

Verified after the edits: the documented Python example ran against the saved
profile and printed the issue key and its status id without exposing the token.

## Round 3 — option variants and the Python path (21 tasks, 45 CLI + 19 library calls)

Result: **14/21 PASS, 6 PARTIAL, 1 BLOCKED**. Every PARTIAL/BLOCKED was a guide
defect except one unrun variant; the tool itself behaved as documented on the
Python path, binary receipt, error shapes and interpreter hygiene.

Verified: `--catalog` (92 commands) versus `operations` (317); JQL JSON/TSV/
`--fields`; `issue` JSON/`--markdown`/`--wiki`/`--expand`; comment page with and
without `--json`; `mine`/`spaces` bare arrays; `read` success, malformed params
and missing path arguments; page JSON/`--storage`/`--markdown`; attachment
metadata; CQL `--limit`; PR state/order; pinned file and grep; federated `find`;
Python `read_operation` for all three products, `read_binary` with a byte and
SHA-256 receipt, `list_operations` and `describe_operation`; usage and read
failures; and `-I -B` hygiene from an unrelated directory with a bogus
`PYTHONPATH`.

## Documentation gaps found in round 3 and fixed

1. The guide called the comments variant a "TSV form" and inverted the note rule.
   The command is JSON-only; the envelope plus `# showing N of M comment(s)` goes
   to stderr unless `--json` is given. Corrected.
2. `--start` was described as applying to "Confluence paged commands". Only
   `page-attachments`, `page-comments` and `page-labels` accept it; `jql`, `mine`,
   `cql`, `spaces` and `children` do not. Corrected with the continuation rule.
3. `jql`'s truncation note appears in both JSON and TSV; the guide attributed it
   to `--json` only. Corrected.
4. `issue --markdown` was never shown. Documented with its heading/metadata shape.
5. A usage error prints Click's multi-line usage block ending in one `Error:` line,
   not a single line. Error-shape bullet corrected.
6. `read` accepts an empty `--query '{}'`/`--params '{}'` when the operation
   declares no such field; unknown names and wrong types still fail. Documented.
7. `page --markdown` adds a title heading even when the body repeats it, and macro
   bodies render from stored text (a warning panel becomes a blockquote).
   Documented.
8. The guide's `--at main` example fails on an instance whose default branch is not
   `main`. Examples now use `<full-commit-sha>` in both this guide and
   [AGENT-SKILL.md](../../docs/AGENT-SKILL.md).
9. `atlawire operations` prints ~340 KB on one line. Flagged as redirect-only.

A pilot claim that an unknown operation id and malformed `--params` share one
message was checked and rejected: the CLI prints `Unknown operation ID.` versus
`Expected a JSON object without duplicate keys.` The server's echoed `expand`
field listing available expansions is server behaviour, not a guide defect.

## Round 4 — Python path and the two changed surfaces (13 tasks, 20 CLI + 46 library calls)

Result: **13/13 PASS (100%)**, no PARTIAL or BLOCKED, on 0.9.19. Verified from
the guide alone: three saved credential pairs resolving in process; library
`read_operation` for Jira/Confluence/Bitbucket matching the CLI value for the same
operation; a declared query with `maxResults`; `read_binary` returning 35,235
bytes with a SHA-256 matching the file on disk; 317 operations listed and one
binary plus one POST operation described; an offline bounded failure exposing
`category`/`http_status`/`detail`; `pr-review` default 12,669 diff characters
versus 2,000 with `--max-diff-chars 2000` and `text_truncated: true`; a commit
carrying an 11-character display id and the 40-character hash; the `read`
envelope for a successful page and for an unknown id (exit 2); and `-I -B`
hygiene from a temporary directory with a bogus `PYTHONPATH`.

Defects found and fixed after the round:

1. The guide said `list_operations()` prints; it returns a list and the CLI
   `operations` prints. Corrected.
2. `read --query` without `--params` is refused with the generic "The read
   command line is invalid."; the guide never said `--params` is required. Now
   stated explicitly with the `--params '{}'` recipe.
3. The new `error.detail` field was absent from both envelope descriptions.
   Documented, including that it stays `null` when there is no documented reason.
4. `--markdown` reported a fixed `262144 bytes` truncation figure regardless of
   `--max-diff-chars`. The note now reports the returned and total byte counts,
   covered by an end-to-end test.

The pilot also observed the deployed wheel change under it (0.9.18 to 0.9.19)
mid-round and re-verified every task afterwards; that is a harness scheduling
lesson, not a product defect.

## Limits of this pilot

One agent per round, one Windows host, one saved read-only profile. Across the
four rounds the pilot covered 59 distinct checks (5 + 20 + 21 + 13), above the
20–30 per-host sampling target, with the Python path exercised by three library
reads, one binary read, registry introspection and offline refusals. No rollback, DSH or Command Code pilot was run
here.
