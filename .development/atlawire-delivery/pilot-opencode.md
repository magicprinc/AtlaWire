# OpenCode guide-only pilot

Scope: one OpenCode agent session with the installed 0.9.18 wheel on PATH and
the saved read-only profile, given only [AGENT-QUICKSTART](../../docs/AGENT-QUICKSTART.md)
and its linked research-coverage note. No source, tests or delivery notes were
readable by the pilot, no credentials were inspected, and every call was
read-only. Fixture identities (issue keys, page and PR ids, repository names)
stay out of this file.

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
profile and printed `AD-6681 6` (key and status id) without exposing the token.

## Limits of this pilot

One agent, one session, one Windows host, one saved read-only profile; 25 tasks
in total across both rounds is below the 20–30 per-host sampling the delivery
plan asks for, and Python coverage is one call. No rollback, DSH or Command Code
pilot was run here.
