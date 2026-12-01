# Changelog

All notable changes to this project will be documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the
project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

No package has been published to an index. `v0.9.0` and `v0.9.1` are local git tags;
installation is from this checkout or from a wheel built here. The entries below cover
the read-only surface: the initial command batch, the agent-facing batch (commits
`2960a43..a4efee1`), and everything added up to `v0.9.1`.

## [0.9.19] - 2026-12-01

### Fixed

- A rejected server read now publishes the documented reason. The `read`,
  `read-operation` and SDK error envelope gained a bounded, redacted `detail`
  field, so a Jira 400 shows `Field 'x' does not exist ...` instead of only
  `HTTP 400: request failed.`. The message stays generic; the reason is a
  separate field, and a reason that echoes the credential is dropped whole.

### Added

- `pr-review --max-diff-chars N` caps the diff text included in the packet
  (0 keeps the server bound). The cut is marked with `text_truncated: true` and
  the returned byte count is recomputed, so a token budget is visible in the
  packet rather than silent. The rest of the packet already carries its own caps.

## [0.9.18] - 2026-11-30

### Fixed

- Invalid UTF-8 in a ZIP central-directory member name now raises one bounded
  archive error; the decoder previously escaped as `UnicodeDecodeError`.

### Changed

- The acceptance harness compares prepared JSON bodies and the frozen wire by
  type, requires `values` to be a list of compare rows, and routes every batch
  Python row through one supervisor with the row's own timeout.
- The supervisor publishes exactly one receipt: it discards a partial success
  line on timeout and emits one `blocked` or `error` row with a nonzero status
  when a row cannot start or exits without a receipt.

## [0.9.17] - 2026-11-30

### Fixed

- An undecodable UTF-8 filename in a ZIP local header now raises one bounded
  archive error instead of a `UnicodeDecodeError` traceback.
- The acceptance runner requires the `values` array for a frozen compare
  identity list, so an omitted array cannot pass as an empty result, and it
  rejects a Python row whose wall time is below the 30 s transport read limit;
  the documented outer supervisor enforces the row deadline.

## [0.9.16] - 2026-11-30

### Fixed

- A reserved DEFLATE block in a repository archive entry now raises one bounded
  error instead of a `zlib.error` traceback. The CLI regression covers a valid
  first member followed by a corrupt deflated second member.

### Changed

- The acceptance runner records the actual HTTP status and requires it to be
  200, and it no longer turns an absent `nextPageStart` into an explicit null.
  A terminal compare page with the right identities but no cursor now fails the
  frozen-field check.

## [0.9.15] - 2026-11-30

### Fixed

- A corrupt or unreadable entry in a repository ZIP archive now fails with one
  bounded error instead of escaping as a traceback; a valid first entry cannot
  leak partial success.
- `new_session(product=...)` now carries the product into transport errors, as
  the Python guide already promised.
- The quickstart names the verified `atlawire` launcher on PATH and the matching
  interpreter instead of an obsolete Python path; `page-version` uses its
  positional revision argument; the no-write claim now scopes `convert-body`
  outside the effect-free subset.

### Changed

- The acceptance harness compares the prepared request's origin as well as its
  path/query/body, binds the registry status/kind up front, and distinguishes an
  absent frozen field from an explicit null.

## [0.9.14] - 2026-11-30

### Fixed

- The Jira attachment fallback refuses raw control characters in the advertised
  URL before parsing, so an embedded tab or line break cannot be stripped into
  a different requested filename.

### Changed

- The acceptance preflight requires the receipt SHA-256 as well as the published
  file digest, fingerprints the prepared request so a URL query or JSON body
  cannot escape comparison, and treats any broad ACL grant (including read) as
  a failure.

## [0.9.13] - 2026-11-30

### Fixed

- The Jira attachment fallback now also ties an `id`-less metadata document to
  the saved deployment context. The same-origin `self` link must match the
  full `<context>/rest/api/2/attachment/{id}` path; a link for the same host
  but another context is refused before the file request.

### Changed

- The acceptance preflight requires the approved fallback path for
  `jira.attachment.content`, fingerprints installed bytecode as well as
  sources, and verifies the actual Python wire sequence against the frozen
  method, path, query and body. CLI rows keep `wire_observed=false` and use
  the frozen digest.

## [0.9.12] - 2026-11-30

### Fixed

- `jira.attachment.content` downloads attachments from Jira Server 8.22, which
  answers the versioned content route with HTTP 404 for attachments the caller
  can read. Only after that status, the named operation reads the attachment
  metadata once and downloads the same-origin `/secure/attachment/` file it
  advertises. The origin, deployment context, attachment ID and filename are
  re-validated; 401/403, redirects and transport failures never fall back, and
  the fallback makes at most three requests. Every other operation keeps its
  single registered route.

## [0.9.11] - 2026-11-30

### Added

- Windows CPython 3.14 CI job for lock freshness, a wheel build, and smoke
  tests through the installed console script and Python module.
- Runnable `--describe` examples for selected Jira, Confluence and Bitbucket
  reads, and instructions for calling any registered operation from CLI or Python.

### Fixed

- Generic Python reads now use the same declared-route inventory as the CLI.
  Jira search POST accepts documented `fields` and `validateQuery`.
- Incomplete compressed bodies, inconsistent pagination evidence and recognizable
  sign-in pages cannot be mistaken for complete reads or successful downloads.
- Saved-profile replacement requires confirmation; login refuses a visible
  prompt fallback and leaves the old profile intact if the replacement is too large.
- Repository search shares its reported decoded-byte budget across repositories
  and workers. Transfer, decompression and memory are separate from this metric.

## [0.9.10] - 2026-11-25

### Added

- `login` prints the full URL of the product's personal-access-token page before
  prompting, with one status line from a single probe: `200` open it, `302` a
  login redirect, `401`/`403` the page exists and needs a browser session, `404`
  no token page at that address. A wrong address is therefore visible before any
  typing, and nobody has to navigate product menus. The page paths were verified
  against a live deployment, and a deployment context path in the product URL is
  preserved.
- `--print-url` prints the address and exits without prompting, which needs no
  terminal and is the variant an agent can run on a human's behalf.
- README and `docs/AGENT-QUICKSTART.md` document the printed URL, the status
  meanings, the direct page path per product, and the fallback menu paths.

## [0.9.9] - 2026-11-25

### Added

- **`atlawire login --product <name>`** reads a personal access token from a
  prompt without echo and saves it as the same `<product>_url` /
  `<product>_token` pair the read commands load. The token is never an argument,
  so it cannot reach shell history, a process list, this tool's output, or an
  error message. The command verifies the token with the product's documented
  identity read unless `--no-verify` is given, and it saves only after the check
  succeeds. Entries for other products, and unrelated keys, are preserved; a
  saved file that cannot be read as a JSON object is refused instead of
  replaced, because it may hold another product's token. The write is staged
  beside the destination and renamed into place with owner-only permissions.
- `atlawire.credentials.save_credentials` exposes the same write for library
  callers, and `atlawire.file_publication.replace_file` provides the atomic
  rename with a requested mode.
- README documents how to obtain a read-only personal access token per product
  (official menu paths and links) and the four-step workflow for an agent
  helping a human save one.

### Fixed

- `login` refuses a piped or redirected stdin with an explanatory error instead
  of blocking forever. On Windows a hidden prompt reads the console directly
  rather than standard input, so a piped token was never consumed and the
  command waited indefinitely. A hidden prompt is now offered only when standard
  input is a terminal.

## [0.9.8] - 2026-11-25

### Changed

- **`atlassian-python-api` is no longer a dependency.** It supplied one header
  (`Authorization: Bearer` plus a no-op auth handler) while every request already
  went through `client.session.request`, and its 249 product methods included
  dozens of mutating calls that the shipped `ReadOnlyClient` proxy had to filter
  by name. `atlawire.sdk` now holds the base URL and the session directly, so
  mutating operations are absent by construction instead of by filtering. The
  `ReadOnlyClient` proxy, its 60-verb regex and its tests are removed. The
  project's own `atlawire.http.new_session` already disables `trust_env`, which
  makes `requests` skip `.netrc`; the library's `_ExplicitTokenAuth` guard was
  correct but redundant here.
- Dependency count drops by six: `oauthlib`, `requests_oauthlib`,
  `beautifulsoup4`, `soupsieve`, `jmespath` and `deprecated` leave with it.
  AtlaWire uses bearer tokens only, so the library's OAuth support was unused.
- `client_for` returns `ApiClient(url, session, product)` instead of a proxy over
  a library client. It exposes no product method; `README.md` explains the
  decision and when the library is still the right choice.

## [0.9.7] - 2026-11-25

### Fixed

- **A query parameter with a documented side effect is refused everywhere.**
  Jira documents `updateHistory` on `GET /issue/{key}` as adding the issue to the
  current user's issue history, which is an addition rather than a read. It is
  removed from the generated query surface, from `get_issue`, and from the
  `--update-history` CLI flag, and the name is refused by the registry, by
  `api-get`/`api-request` and by the public `request_json` before any request.
- The read-only audit no longer passes silently for the 56 operations whose
  route has no WADL documentation: for those it judges the path segments, so a
  state-changing GET of the `subtask/move` shape is reported instead of accepted.
  It also reports a declared parameter that changes state.
- `list_space_content(type=...)` keeps the `totalSize` an earlier page reported.
  A later page that omits it could make a short listing look complete.
- `bitbucket.list_repositories` validates `max_pages` by type, so a string or a
  bool raises `AtlaWireError` instead of `TypeError` or passing silently.
  `jira.search_issues_with_metadata` and `confluence.search_cql_with_metadata`
  validate that the query is text before reading it, and the three copies of the
  repository validator now share one verdict for every input.
- `api-get` and `api-request` print the canonical error envelope, so
  `body_truncated` is present. A local destination failure during a binary read is
  reported as `read_error` with exit 1 instead of a caller validation error.
- `tools/fetch_api_surface.py --check` fetches into memory, compares and writes
  nothing; it used to overwrite the artifacts and then exit 0. Confluence no
  longer issues a pointless WADL request to discover a version it does not
  expose. `tools/build_api_surface_docs.py --check` no longer creates directories.

## [0.9.6] - 2026-11-25

### Added

- **117 administrative and system reads are declared**, so a consumer no longer
  has to reach for `api-get` and lose validation, paging and the operation id.
  Each carries `scope="admin"` and `read` refuses it unless `--allow-admin` is
  passed; the refusal happens before any request. Both layers enforce it
  independently: the registry's scope gate and the transport's path validator, so
  a mistake in one is caught by the other. Live on this deployment, 11 of them
  answer 200 for the configured token and 39 answer 401/403 - the server decides,
  and we no longer hide that.
- `tools/check_read_only.py` proves the whole registry is read-only, by method and
  by the documented purpose of each route. It runs as a CI gate.

### Fixed

- Three routes that could change state are never declared: Jira
  `GET /issue/{key}/subtask/move` (a GET that moves a subtask), and two binary
  bodies (Jira `/email-templates`, Confluence `/audit/export`). They are listed in
  `admin_operations.json` under `deferred` with the reason, so the exclusion is
  auditable rather than remembered.

## [0.9.5] - 2026-11-25

### Added

- **Every query parameter the deployments document is now usable through
  `read`.** The parameters come from each server's own WADL, not from a docs
  page, so the name and type are what that deployment actually accepts.
  113 operations now declare query fields (358 in total) instead of 22, and
  `tools/check_api_surface.py` reports **zero** matched routes where the server
  documents a parameter we do not declare.
- Each described query field carries `source`: `server-wadl` for a generated
  parameter, `atlawire` for a hand-written one. A hand-written declaration always
  wins, because it can carry constraints the WADL does not state.
- `tools/build_query_surface.py` regenerates `src/atlawire/query_params.json`
  from the stored WADL, with `--check` for CI.
- `tools/wadl_surface.py`: one shared reader for the WADL, now used by all three
  tools. A normalisation bug can no longer exist in one and be fixed in another,
  which is what happened once when a trailing-placeholder strip merged distinct
  routes.

### Fixed

- The query-surface generator read the registry it feeds, so a second run treated
  its own output as a hand-written declaration and produced fewer rows. Generated
  fields are now marked, and the file is a fixed point.

## [0.9.4] - 2026-11-25

### Added

- `.development/api-surface*`: the API surface of the pinned deployments, read
  from each server's own `application.wadl`. The vendor docs site no longer
  serves those versions (Confluence `6.6` redirects to `22.x`, Jira publishes
  only `10.x`), while the WADL is generated by the running code. 375 Jira
  methods, 193 Bitbucket, 79 Confluence, split into 103 files of at most 57 KB
  so one route group can be read without loading everything. The internal host
  is replaced with `example.com` and a residual host aborts the write.
- `tools/check_api_surface.py` compares that surface with the operation
  registry: routes the server serves that we do not register, routes we register
  that the server does not serve, and matched routes whose query parameters the
  server documents but we do not declare (the `query_documented: null`
  population). Counts, the identity of both difference lists and the WADL digest
  are frozen, so a rename cannot hide behind an unchanged count.

### Fixed

- A first version of the comparison stripped a trailing path placeholder, which
  made `/attachment/{id}` equal `/attachment` and merged 15 registered Bitbucket
  routes into others. Routes are now expanded into the variants a declaration
  really covers, and a glued optional suffix (`diff{path}`) yields both forms.
- `jira.get_issue(expand=None)` no longer sends `expand`, so the server's own
  default is reachable; the library's `"renderedFields"` default is unchanged
  and documented as this library's choice.

## [0.9.3] - 2026-11-25

### Changed

- Commit rows now name fields the way the Bitbucket schema does: `id` for the
  full SHA-1 and `displayId` for the shortened form. The custom `short_id` from
  0.9.2 is gone before it ever shipped to a caller. `hash` is retained as a
  deprecated alias of `id` so code written before 0.9.2 keeps working; new code
  should read `id`, and the alias will be removed in the next major version.

## [0.9.2] - 2026-11-25

### Added

- `get_pull_request_diffs_text`: a batch form of the PR diff review view. One
  call, one header, every requested file in argument order, one session. The
  library also keeps `get_pull_request_diffs` for the ordered JSON batch.
- `atlawire pr <repo> <id> diff a.py b.py` now reads several files in one call:
  two or more PATH values print an ordered JSON array with `--json`, or one
  review view. No PATH and exactly one PATH keep the previous one-object shape,
  because the single-file form is the only one that accepts `--source-path` for
  a renamed file.

### Changed

- **Rejected requests now carry the server's documented reason** in a new
  `AtlaWireError.detail` attribute, for example `limit: "abc" is not a valid
  value for "limit"; the value should be numeric`. `str(error)` stays generic
  (`HTTP 400: request failed.`) so log records and tracebacks still never publish
  response content; the CLI prints `detail` on a second line, where it is
  useful. All three documented shapes are parsed: Jira `errorMessages` and
  `errors` object, Bitbucket `errors` array with `context`, and Confluence
  top-level `message`/`reason`. Only those fields are read, never the raw body;
  the text is bounded to 400 characters, control and bidi characters are
  escaped, repeated sentences are reported once, and a sentence that would
  disclose the bearer token is dropped whole. The typed transport and the
  adapter layer (`api-get`, `api-request`) share one parser, so `detail` matches
  whichever entry point failed. `detail` is filled only for HTTP 400, the status
  the products actually returned for a malformed request in the live run.
- `Commit` and `PrReviewCommit` rows now use the names the Bitbucket schema
  uses: `id` for the full identifier and `displayId` for the server's shortened
  form. The invented `hash` is kept as a **deprecated alias of `id`**, so code
  written before 0.9.2 keeps working unchanged; it will be removed in the next
  major version. New code should read `id` and `displayId`. One value is no
  longer reachable under two documentation names, which is what made the field
  ambiguous in the first place. The `commits` and `pr commits` TSV views print
  `id` first.

### Fixed

- The diff review header claimed `whitespace=ignore-all` even when the caller
  passed `ignore-none`; it now states the mode actually used, plus the
  truncation fact (`declared-truncation=none`). A declared truncation still
  raises `DeclaredTruncationError`, which is why the view is complete by
  contract; an undeclared server cap remains undetectable and is documented.

### Documentation

- `AGENT-SKILL.md` documents the batch diff, the Confluence page comment and
  history commands, the new error messages, and why repository `grep` is linear
  in repository size while index search is not.

## [0.9.1] - 2026-11-25

### Added

- `.development/rest-inventory.json` freezes the release denominator: 252
  documented rows, 201 required, 51 excluded with a stated reason, 0
  unresolved. `tools/build_rest_inventory.py --check` verifies both directions,
  so a required row without a registered operation, or a registered operation
  with no disposition, fails the check. One runtime operation with no
  documented row (`jira.attachment.content`) is recorded as a named addition.
- `--describe` and `list_operations()` report `query_documented: true | null`.
  `true` means query fields are declared; `null` means the route's query surface
  is not reconciled with the versioned reference yet, so `read` rejects query
  values for it and an ad-hoc parameter has to go through `api-get`. `false` is
  reserved for a verified parameter-free route and no operation claims it.

### Changed

- README states the frozen inventory numbers and the 22/180 query census
  instead of describing the inventory as unfrozen.

### Removed

- `.development/full_api_matrix.md`, a stale snapshot of an earlier commit. The
  denominator now lives in `rest-inventory.json`; `operations` and `--catalog`
  describe the public surface, and `bbk-parity.md` holds the BBK dispositions.

## [0.9.0] - 2026-11-24

### Added

- `whitespace` on every diff reader (`get_pull_request_diff`,
  `get_pull_request_diffs`, `get_pull_request_diff_text`, `get_commit_diff`,
  `get_commit_diff_text`) and `--whitespace` on `pr ... diff` and
  `commit-diff`. BBK exposed this parameter; AtlaWire now supports the same
  `ignore-all` / `ignore-trailing` / `ignore-none` values and rejects others
  before any request. All three were confirmed accepted by the live server.
- `atlawire.markdown` as a public module (`compact`, `compact_json`,
  `confluence_to_md`, `html_to_md`, `wiki_to_md`, `jira_issue_to_md`,
  `render_diff`, `page_to_md`) and the review helpers `file_links`,
  `java_members`, `red_flags`, `changed_symbols`, plus the one-call
  `pr_review.review(...)`.
- `checks/live_consumer_matrix.py`: a live read-only consumer matrix that
  discovers anchors, verifies 54 capabilities semantically, and reports
  PASS/FAIL without printing payloads or identifiers.
- `atlawire repo-search` and `repo_search.search_repositories`: cross-repository
  search with an `index` engine (one plugin call), a `bytes` engine (regex over
  default branches), and `fetch="archive"` (one zip per repository, with
  zip-slip rejection and per-entry/total caps). `engine="auto"` picks a
  predictable default. One live run returned rows from multiple repositories;
  archive mode was 2.8x faster than per-file reads.
- `--json` on every command that prints JSON. It is a no-op where JSON is the
  only output; `file --json` and `page-url --json` add real projections, and
  `issue`/`page` refuse to combine it with another format.
- `confluence.page_forms` and `jira.issue_forms`: JSON, raw source, and Markdown
  from a single read.
- `confluence.get_page_storage`, `get_page_title`, `get_page_markdown`;
  `jira.issue_url` and `get_issue_markdown`.
- `bitbucket.pr_compact` and `bitbucket.get_pull_request_diffs` (batch diffs in
  request order).
- Markdown: a plain link now keeps its destination as inert `label (url)` text,
  and runs of blank lines collapse outside fenced code. Measured on 55 live Jira
  descriptions and 21 Confluence pages: more URLs kept, zero active HTML, fewer
  blank lines than before.
- `repo_grep` reads every file of a repository through one session instead of
  opening a new connection per file.

**Initial read-only surface**

- Flat, read-only CLI and Python library for Jira, Confluence, and Bitbucket: Bitbucket
  projects, repositories, files, directories, blame, branches, commits, commit changes/diffs,
  pull requests/files/comments/commits/diffs and indexed code search; Jira JQL search, current
  user issues, issue cards, comments, statuses, and transitions; Confluence page reads, CQL
  search, spaces, and child pages; plus `whoami`, `find`, and the offline `operations` catalog.
- `atlawire --catalog` and `--describe <operation-id>` describe commands and registered reads
  without credentials or network; `atlawire read <id>` runs one registered operation and prints
  a JSON envelope.
- Standard REST reads through `atlassian-python-api==5.0.5`: `api-get`, `api-request`,
  `client_for`, `get_json`, `get_json_with_status`, `request_json`, `request_json_with_status`,
  and `download_to_file`. Only standard non-administrative GETs and four documented read-only
  POSTs are accepted; mutating and administrative routes are rejected before any request.
- Public `atlawire.http.new_session` factory with explicit redirect, environment, timeout, and
  token policy; `bearer_session` remains the strict read transport.

**Agent-facing batch**

- Structured `AtlaWireError` metadata (`product`, `operation`, `category`, `http_status`,
  `method`, `path`) with bounded, credential-free messages.
- Raw JQL and raw projections: `jira.search_raw`, `atlawire jql --fields/--expand`, and
  `atlawire issue --expand`; `atlawire cql --expand` and `atlawire page --expand` print one
  unprojected server document.
- `jira.titles` maps issue keys to summaries in batches of 50 (`key in (...)`) to keep request
  URLs bounded; `jira.resolve_user` resolves a login/display name to one identity and fails on
  ambiguity instead of guessing.
- Full-walk readers: `list_issue_worklogs`, `list_issue_changelog`, `search_all_issues`,
  `list_all_repositories`, and `get_repository_archive` (zip/tar/tar.gz/tgz, 64 MiB
  default byte bound). A budget or metadata inconsistency raises instead of returning a
  partial list.
- Jira issue subresource readers with flat projections: votes, watchers, subtasks, one comment,
  one worklog, issue properties/property, and issue link; exposed as `issue-votes`,
  `issue-watchers`, `issue-subtasks`, `issue-comment`, `issue-worklog`, `issue-properties`,
  `issue-property`, `issue-link` with `--json` (projection, default) or `--raw`.
- Bitbucket repository/PR readers: `get_project`, `get_repository`, `get_default_branch`,
  `get_repository_changes`, `list_commit_comments`, `get_commit_comment`,
  `list_repository_participants`, `list_repository_forks`, `get_related_repositories`; CLI
  commands `project`, `repository`, `default-branch`, `repo-changes`, `commit-comments`,
  `commit-comment`, `repo-participants`, `repo-forks`, `related-repos` with `--json`/`--raw`.
- Confluence space readers: `get_space` (five stable fields), `list_space_content`
  (`rows` + `truncated`), and the `space` / `space-content` commands with `--raw`.
- Truncation and completeness metadata instead of a bare list where a cap can hide rows:
  `list_issue_comments_with_metadata` (`rows`/`truncated`/`total`), `search_issues_with_metadata`,
  `search_all_issues_with_metadata`, `list_children_with_metadata`,
  `get_page_comments_with_metadata`, `get_page_attachments_with_metadata`,
  `list_tags_with_metadata` (`tags`/`limit`/`complete`), `list_commits_with_metadata`
  (`commits`/`limit`/`complete`), and `scan_repository_extensions_report`
  (`rows`/`complete`/`repositories_scanned`/`repositories_total`/`reason`).
- Agent-facing CLI aliases: `grep` (`grep-repo`), `scan` (`scan-extension`), `pr-files`,
  `pr-comments`, and `selftest` (`whoami` probe under the BBK name).
- Author filters on Bitbucket reads: `list_pull_requests(author=..., direction=...)`
  (server participant filter) and `list_commits(author=...)` (exact git author name,
  matched client-side while paging).
- `issue-comments --limit` now narrows the server request (`maxResults`) and reports a truncated
  thread as `{rows, truncated, total}` with a stderr note instead of silently trimming rows.
- Live read-only E2E and parameter-matrix checks under `checks/` (`e2e_bbk_*`, `e2e_param_matrix*`,
  `e2e_semantic_live.py`) with a short report in `checks/e2e_param_matrix_report.md`.

### Fixed

- A truncated or trailer-less gzip member is now one transport error on every
  read path: the SDK JSON reader, the SDK file download, and the text reader.
  Previously the SDK published a partial file with a normal receipt.
- The documented read-only client no longer exposes mutating library methods:
  `open_pull_request`, `reopen_pull_request`, `attach_file`, `attach_content`,
  the permission grants, `user_deactivate`, `tempo_timesheets_write_worklog`
  and `trigger_pipeline` are refused alongside the raw transport verbs.
- `read-operation` prints the same JSON `validation_error` envelope and exit
  code as the canonical `read` command instead of a legacy text error.
- `pr-review` names every shortened check list in `checks.truncated` and sets
  `profile.partial`; `checks.commits` and `checks.files_total` report the packet
  totals, and `diff.counts_complete` compares the changed list with the diff in
  both directions.
- `pr-review` rejects an oversized pull request id in a URL as a usage error
  instead of raising an uncaught `ValueError`.
- Repository grep no longer reports `truncated` when a file holds exactly the
  remaining hit budget on the last eligible file.
- A missing or malformed packaged `manifest.json` is now a fatal error instead
  of silently shrinking the advertised registry.
- Confluence and Jira Markdown conversion no longer drops link destinations, images, user
  mentions, or macro parameters; plain XHTML links and attachment macro parameters are preserved.
- Confluence paged CQL sends the correct space key.
- Repository grep handles its cooperative timeout budget and reports truthful
  `status`/`truncated`/`complete` instead of an incomplete list that looks complete.
- Jira search uses one field set for short rows and reports truncation when a known `total`
  exceeds the rows or the limit was reached without a `total`; a later page that omits `total`
  is accepted.
- `last-modified` resolves the requested ref correctly before the request.
- Bitbucket file reads accept the media type the server derives from the stored file
  (for example `text/markdown`) and reject only a JSON error document.
- Credential echo and percent-encoded administrative paths are rejected on every SDK path.
- Jira reads accept responses without `total` without claiming completeness, and a moved issue's
  canonical key is allowed after the move.
- Jira comment limits now drive the server request instead of trimming a fully read page.
- The previous read batch keeps its safety fixes: HTTP 206 partial responses are rejected, JSON is
  capped at 8 MiB after decompression, cursor-paged Bitbucket reads validate echoed `start`/`size`,
  and duplicate identities or contradictory totals fail instead of publishing partial rows.

### Changed

- `tools/build_read_manifest.py` reads the live `.development/<product>/mapping-*.json`
  inputs again and supports `--check`/`--output`; the committed manifest matches a
  fresh regeneration byte for byte.
- Ruff configuration is now committed in `pyproject.toml`: the S rule set is
  enabled, with per-file ignores only for tests and live checks.
- Jira, Confluence, and Bitbucket reads go through `atlassian-python-api==5.0.5` with guarded
  responses; the shared HTTP transport remains for functions that pin their own `requests` calls.
- The test suite was rewritten specification-first; the legacy suite was archived before the
  rewrite.
- Bitbucket file content-type handling was relaxed while keeping the 1 MiB text bound and unsafe
  control rejection.

### Removed

- `atlawire.facade.AtlaWire` and `atlawire.facade`: the second registry is gone.
  The package root still exports `AtlaWireError`; the two supported surfaces are
  the CLI and the typed product modules.
- Unused direct runtime dependencies on `keyring` and `platformdirs`.
- Marketing-style README claims, non-executable quickstart commands, duplicated quality gates,
  and a "License TBD" statement that contradicted the Apache-2.0 `LICENSE` file present in the
  repository.
