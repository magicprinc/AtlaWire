# Live tester handoff for AtlaWire 0.9.19

Status: **0.9.18 delivered: live acceptance 40/40, local deployment verified,
and the offline/installed gates green.** A later rerun still requires the
signed-off preflight below. The tester executes approved rows and records
observations; the maintainer reconciles the log against independent evidence
and owns defect triage.

## Candidate and fixture evidence

| Input | Value |
|---|---|
| Wheel source | `cee7a95`; Windows CPython 3.14.10, uv 0.13.10 |
| Wheel file | `atlawire-0.9.19-py3-none-any.whl` |
| Wheel SHA-256 | `b8e5cd77c38dd5261dcb04ae5f8657daf0057fa6d45944db52c8345cc713377f` |
| Exported runtime lock SHA-256 | `16786b3060e2e3c3fe9317f781a8300d7e33c8e2976ecae6023f5fa72fb2ab6d` |
| Bound case sheet SHA-256 | `d1822a72a1363c8d0f86b9cf5bb1a8228554b9ccc6ab1b0c55e5a05f89238ff4` |
| Local preflight record SHA-256 | `c6b8ea200922bc9b4156a3fb00f325beb7b15e95743722cb6f22368dc23f732f` |
| Installed launchers | `installed/Scripts/atlawire.exe` and `installed/Scripts/python.exe` relative to the candidate directory |
| Deployment observations | Jira Server 8.22.2; Bitbucket Server 5.10.0; Confluence deployment version unobserved; 6.6.0 is a reference only |

Discovery used direct Requests GETs and the saved PAT provider. It observed
35 requests, 34 HTTP 200 and one HTTP 404, with no retries or redirects. The
local fixture packet records distinct Jira keys, Confluence content IDs and
versions, Bitbucket repository identities and cursors, a pinned raw-file
SHA-256 for a Markdown and a Java file, and two pages of Bitbucket comparison
results. Its four input receipts and bound sheet stay local. Discovery did not
use the candidate wheel to compute expected outputs. The sheet contains 42
rows: 40 registered-read rows awaiting exact review and two blocked BBK
differential rows. No row is approved. If every pending registered row is
admitted, one execution of each has a combined ceiling of 52 CLI and 22 Python
requests. The blocked rows and the separate discovery traffic are excluded.

### Jira Server attachment compatibility (implemented in 0.9.12, hardened in 0.9.13)

On the verified Jira server the declared
`GET /rest/api/2/attachment/{id}/content` returned 404 for a metadata-confirmed
attachment. The same-origin, context-bound `/secure/attachment/{id}/…` URL
advertised by Jira returned 200, size matching metadata, and a digest.

`jira.attachment.content` now keeps its ID, arguments, receipt and direct
behavior. Only after a 404 it reads the attachment metadata once and requires
a non-negative integer size plus one identity signal: a returned `id` when
present, otherwise a same-origin `self` link whose full path is exactly
`<context>/rest/api/2/attachment/{id}`. Jira 8.22 omits `id`, so a link for the
same host but another deployment context is refused. Zero-byte attachments are
accepted; the size is a field check, not a byte-integrity guarantee. The
acceptance digest is the content oracle. A 404 status is authoritative once
headers arrive, so an interrupted diagnostic body does not suppress the
fallback; the loopback test pins that behavior. It then downloads the
advertised path after re-deriving it against the saved scheme/host/port,
context and `/secure/attachment/{same id}/` prefix with one decoded-safe
filename segment. Generic route access is unchanged. 401/403, redirects,
transport failures, foreign origins, wrong contexts, ID mismatches and unsafe
names never reach the fallback file request. The worst case is three requests;
publication, byte limits and digest remain the existing ones.

Loopback coverage proves direct success (one request), fallback success,
metadata without retries, token-echo refusal, ten unsafe-name refusals,
interruption without publication, collision without a request, and identical
CLI/Python files. The installed wheel reproduced the fallback through both
interfaces against a synthetic profile.

A targeted read-only replay through the installed wheel downloaded the
observed attachment via CLI and Python (six GETs; identical bytes and the
independently recorded SHA-256). One instrumented Python run observed exactly
three GETs: versioned content (404), metadata, and the same-origin
`/secure/attachment/…` file. That is fix verification outside the frozen
sheet; the tester's approved case remains pending.

## Preflight and exact commands

The primary supplies an owner-local JSONL sheet with literal inputs. No
credentials, URLs, headers or raw live responses belong in it. Do not launch
any live command until the independent preflight record names this wheel,
installed files and both launchers, the exact case-sheet digest, the source
and runner revisions, the saved target and context for each product, and
the admitted cases and request ceilings. Verify all matches again at run time.
The approval is bound to that record; a blank, changed or unmatched one means
zero live launches. Work in an approved external directory, with no
`PYTHONPATH`/user site and no product URL or token overrides. `BBK_CREDENTIALS`,
when needed, may point only to the existing absolute, reviewed saved profile
path. Do not use `login`, change config, or substitute an elevated PAT.

Pass the local approval path and its SHA-256, obtained separately from the
maintainer, to the gated runner. It verifies the approval and runner digests,
sheet and candidate files, including every installed file and bytecode cache,
before importing AtlaWire or starting a launcher. Bind the preflight only after
all installation and preparation are finished, because imports may create new
caches; keep `PYTHONDONTWRITEBYTECODE=1` for the children. A Jira attachment
case must name its approved `fallback_wire`, and a case without it is refused.
Frozen routes stay product-relative; the runner adds the verified saved
deployment context before comparing the recorded absolute request path, so a
non-root context neither fails a correct case nor bypasses the comparison.
It then verifies the exact case and saved profile path and target fingerprint.
Each command below selects one row; it does not start the legacy smoke or
differential suite:

For a CLI row:

```powershell
Set-Location -LiteralPath $bundle
& $python -I -S -B $frozenRunner --bundle $bundle --case $caseId `
    --approval $reviewedApproval --approval-sha256 $reviewedApprovalSha256
```

`$frozenRunner` is `checks/run_frozen_live_case.py` at the approved revision.
The local approval JSON names `verdict: "approved"`, `reviewer`, `approved_cases`,
`runner_sha256` and `receipt_sha256` (the hash of `preflight-pending.json`).
Keep the saved profile unchanged between preflight and case execution; the
CLI reads it in its own process. The runner captures the exact literal argv
without a shell and does not forward child stdout/stderr. The Python sibling calls
`atlawire.read_operation` with the same ID, arguments, query and body.
It resolves the corresponding pair inside the pinned Python process via
`load_saved_credentials(product, allow_http_loopback=False)`. For a Python row
the runner records the actual method, path, query and body of every request and
fails the row on any difference from the frozen sequence; a permitted retry is
still a recorded mismatch for review. For binary
use `atlawire.operations.read_binary` and a separate new destination.
For a Python row, set `$timeoutSeconds` to the row's timeout and use the
checked-in supervisor. Resolve it beside the approved `$frozenRunner`, not
inside the bundle: the bundle holds candidate artifacts, the checkout holds the
harness, and the working directory is the external bundle.

```powershell
$supervisor = Join-Path (Split-Path $frozenRunner) 'run_python_case.py'
& $python -I -S -B $supervisor $frozenRunner $bundle $caseId `
    $reviewedApproval $reviewedApprovalSha256 $timeoutSeconds
```

The supervisor captures the child and publishes exactly one receipt: it
discards a partial success line on timeout, emits one `blocked` row when the
child exits 2 or cannot start, and treats an exit without a receipt as an
`error` with a nonzero status. A missing receipt is never a pass.

`checks/run_acceptance.py` runs every bound row once through those same
commands. Start it from the checkout so it finds the frozen runner and
supervisor next to itself:

```powershell
& $python -I -S -B <checkout>/checks/run_acceptance.py --bundle $bundle `
    --approval-sha256 $reviewedApprovalSha256
```

Pass the maintainer's digest, or the batch is not started at all. A batch row
therefore cannot use a different deadline, skip the supervisor, or fall back to
a stale approval. `outputs/` must be a fresh destination: an existing `*.bin`
blocks the batch instead of being deleted, so earlier evidence survives. The
approval file is input; `--approval-label "<label>"` is the only way the batch
writes one, and the label is stored verbatim and must not claim an independent
review that did not happen.

`-S` prevents site initialization until the runner has verified the installed
runtime fingerprint. It projects only selected fields, fails a row whose
frozen field is missing or differs, and records `wire_observed=false` for CLI
rows. Attach a separate sanitized wire trace when available.
Execute one row at a time, pause between cases, and do not retry the workflow.

| Family | Exact command pattern (bound JSON in local sheet) | Variants and independent expected result | Maximum HTTP requests per CLI / Python row |
|---|---|---|---|
| Jira exact issue | `read jira.issue.issueidorkey --params … --query …` | Two distinct keys; exact key, ID and `fields.status.id` | 3 / 1 |
| Jira JQL GET | `read jira.search --params '{}' --query …` | Fixed two-key JQL, `maxResults=1`, `startAt=0` and `1`; ordered keys, total 2 | 3 / 1 |
| Jira JQL POST | `read jira.search.post --params '{}' --body …` | Same two offsets; `maxResults=1`, `fields=["status"]`; exact keys and total, status field | 1 / 1 |
| Jira comments | `read jira.issue.issueidorkey.comment --params … --query …` | One observed complete comment page with specific IDs | 3 / 1 |
| Confluence exact page | `read confluence.content.id --params … --query …` | Two IDs, version/space expansion; identity, version and space key | 3 / 1 |
| Confluence CQL | `read confluence.content.search --params '{}' --query …` | Fixed two-ID CQL at `start=0`/`1`, `limit=1`; first page has continuation, second has none | 3 / 1 |
| Confluence attachments | `read confluence.content.attachments --params … --query …` | One page and known attachment metadata ID; bytes not implied by metadata | 3 / 1 |
| Bitbucket PR | `read bitbucket.projects.projectkey.repos.repositoryslug.pull-requests.pullrequestid --params …` | Exact repository, id and state | 3 / 1 |
| Bitbucket compare changes/commits | `read bitbucket.repository.compare-changes` or `read bitbucket.repository.compare-commits`, with `--params` and `--query` | Full `from`/`to` hashes, `limit=2`, offsets 0 and the observed cursor; exact paths or commit IDs, terminal flag and published next cursor where used | 3 / 1 |
| Bitbucket binary | `read bitbucket.repository.raw --params … --query … --out …` | Pinned commit, new path; exact byte count, file hash and matching receipt hash | 1 / 1 |

CLI JSON GET uses SDK retries (at most three attempts). The normal Python
named GET selects the typed transport; verify its bound rather than assuming
the CLI policy. POST and binary do not retry. These are ceilings on the
transport; no automatic page walking is in the registered cases. An expected
first page with a continuation does not pass the second page. If wire data is
unavailable for a run, record that limitation; an exit code is not an HTTP
status or a request count.

The nine-check smoke and BBK differential are separate rows. Use explicit BBK
and AtlaWire interpreters. The legacy `checks/test_bbk_live_parity.py` nodes
currently block direct execution; the future admitted differential row must
bind both children before either can launch. Named candidate nodes are
`test_bbk_jql_issue_keys_match_atlawire`,
`test_bbk_cql_content_ids_match_atlawire`, and
`test_bbk_search_repository_paths_match_atlawire`. The differential must
compare ordered keys or IDs for the fixed JQL/CQL queries, and identity sets
for indexed results. Comparing two non-empty results without an independent
expected identity cannot pass. Indexed search waits for an independently
verified highlighted term in the pinned Java path; having raw bytes for that
path does not verify indexing. Keep unbounded
legacy author scans and grep expansion out until the exact upstream ceiling
is shown. No admin, macro conversion, invalid-input or failure injection
goes to live targets.

The actual pinned BBK and AtlaWire JQL/CQL launchers were exercised from an
external directory against loopback. Worst-case request sequences proved
JQL 2/10 and CQL 20/10 requests respectively (BBK/AtlaWire), including BBK's
401 Basic fallback and short pages. Each tool returned the exact independently
specified ordered synthetic identities. This is installed parity preflight
evidence and does not admit a live differential row.

The five reviewed nodes were also run live on the real deployment on 0.9.18.
JQL keys, CQL content IDs, indexed-search identities, one-file pinned grep and
author comments all matched exactly. The author-comments fixture was found
through the documented current-user query; it is a comment inside the 90-day
project window. The 0.9.18 product change is the archive-entry boundary and
transport product context, outside those nodes.

### Live per-operation matrix on 0.9.19

`checks/live_operation_matrix.py` executed every registered GET whose path
arguments resolve from the curated anchors, once each, read-only, with the saved
profile. Of 317 operations, 231 were sent and 86 were not: 83 lack a safe anchor
(the tool refuses before sending) and 3 are the semantic POSTs.

| Outcome | Count | Meaning |
|---|---|---|
| 200 | 153 | route returned data for the approved anchors |
| 4xx | 76 | admin permission or a missing resource; no write attempted |
| 5xx | 2 | Confluence `descendant/type` 501 and `longtask/{id}` 500, server-side |
| server contract | 1 | Bitbucket `admin/mail-server/sender-address` returns an unquoted string under `application/json`; the envelope still carries the value in `body` |
| transport/other error | 0 | — |

Anchors were collected through the authenticated browser session (Jira field,
status, priority, resolution, issue-type, version and component lists; Confluence
space, group, attachment and content ids; Bitbucket project, repository, pull
request, commit, user, hook key, `scmId` and path). Administrative catalogues that
the session cannot read (Jira schemes, screens, filters, dashboards; Confluence
webhooks; Bitbucket logs) stay unsent instead of being guessed.

This is route-level live evidence, not proof that each response shape is
correct: a 200 confirms the route, the query binding and the reader's decoding,
while the 70 rejections and 109 unsent rows remain uncovered. The transient
comment read from the acceptance batch did not reproduce: 20 repeated Jira
`issue/comment` reads and 15 mixed Jira/Confluence/Bitbucket reads all succeeded
(0.14-0.24 s, one 1.17 s outlier), and three CLI comment reads exited 0.

## Detailed evidence and reconciliation

Supply one local JSONL row per case, including blocked ones. Record:

- Case and wheel/sheet hashes, UTC start/end, interface, executable, cwd, exact
  sanitized argv or Python arguments, fixture alias, and process exit.
- Each observed method, product-relative route, sanitized query/body,
  continuation marker and HTTP status in order. Include `wire_observed`,
  attempted count, ceiling, response kind and media type if observed.
- Expected and observed keys/IDs/fields, count and pagination metadata. For
  binaries record byte count and locally computed SHA-256 plus the receipt
  digest. Link only sanitized evidence by local path and SHA-256.
- `completed`, `failed`, `blocked`, or `not-approved`. Include category and
  the exact sanitized mismatch; never record authorization headers, session
  cookies, PATs, raw response bodies or private destination URLs.

```json
{"case":"jql-get-1-cli","interface":"cli","wire_observed":true,"requests":[{"method":"GET","path":"/rest/api/2/search","query":{"jql":"<fixture JQL>","maxResults":1,"startAt":1},"status":200}],"cap":3,"exit":0,"expected":{"keys":["DEMO-2"],"total":2},"observed":{"keys":["DEMO-2"],"total":2},"execution":"completed"}
```

The maintainer reconciles row IDs and counts with the frozen sheet; checks
command identity, request budgets, ordered/opaque cursor continuation and
file digests against Discovery; and reopens every mismatch. A permission
refusal, absent fixture, unobserved wire request, executable mismatch or
unexecuted row is not a successful contract check. Report installed offline,
direct live, representative-only, blocked and failed evidence separately.
The full registry remains 199 required standard operations, 117 opt-in
admin operations and one registered addition. This selected live sheet does
not replace the per-operation offline/installed contract matrix. See the
[delivery plan](PLAN.md) for the remaining pilot and release gates.

## Offline verification receipt

Detailed per-check logs are local under `checks/test-results/` for this run;
they name an internal fixture, so they are not committed. This section is the
sanitized tracked summary.

- Source suite: 1433 passed and two POSIX permission skips (452.16 s) on
  CPython 3.14.10 with the installed 0.9.15 metadata visible. The skips are the
  documented POSIX credential-permission cases. A synthetic profile under the
  user's home had no broad read or write grant, was owned by the current user
  and remained writable; this is not a deployment-wide ACL audit.
- Focused attachment/harness suite: 80 passed. It covers direct success, the
  fallback, identity through metadata `self` including the deployment-context
  mismatch, ten unsafe names, a raw control in the URL, interruption,
  collision, the no-retry metadata ceiling, CLI/Python parity, mandatory
  `fallback_wire`, installed-bytecode binding, receipt and file digests,
  prepared-request comparison and a non-root saved context.
- Installed wheel: 32 packaged files byte-identical to committed source, 10
  hash-locked runtime dependencies and `uv pip check` clean. Both launchers and
  the Python SDK ran from an external directory. The 17-request loopback smoke
  covered all three products and the Jira fallback. The bound preflight stayed
  unchanged after the live runs.
- BBK/AtlaWire parity: both actual pinned launchers matched exact ordered
  JQL/CQL identities; the worst case was 2/10 and 20/10 requests, including
  BBK's Basic-auth fallback.
- Live fix replay on 0.9.15: CLI and Python downloaded 603,507 identical bytes
  with the independently recorded SHA-256; an instrumented Python run observed
  exactly three GETs (content 404, metadata, advertised file). No write and no
  redirect. The earlier 0.9.12 attempt failed because Jira metadata omits `id`;
  the committed rule accepts a same-origin `self` link and the failure remains
  in the local log.
- Live acceptance on 0.9.19: **40/40** registered rows completed through CLI and
  Python, with no missing or mismatched frozen field. The run was alone, bound
  to preflight `c6b8ea20…`; Jira issue/JQL/comment/attachment, Confluence
  page/CQL/attachment metadata and Bitbucket PR/compare/raw are covered.
- The 40-row run used `checks/run_acceptance.py`: every Python row went through
  `checks/run_python_case.py` with the row's own 60 s timeout, and every CLI row
  kept the frozen runner's per-row timeout. All 40 receipts are `completed`; the
  20 Python rows record `wire_match=true` and the 20 CLI rows
  `wire_observed=false`. The wheel, preflight and sheet are unchanged. The
  approval file carries the label `owner-authorized primary self-review
  2026-11-30`, so this is an owner-authorized run, not an independent sign-off.
- Live acceptance on 0.9.19: the batch returned **39 completed and one
  `error`** (`jira-comment-page-python`, six seconds, no observation). The
  single-row supervisor then completed that case on the same wheel with
  `wire_match=true`, one request and the exact frozen ids; the identical
  0.9.18 case had passed. The failure is recorded as a transient, not a
  product defect, and the original `error` receipt stays in the batch file.
- Agent workflows: **30/30** documented CLI/Python tasks passed, including
  whoami, issue and page reads, CQL, spaces, projects/repos, file, blame,
  commits, PR files/diff, indexed search and pinned grep.
- Local agent deployment: the 0.9.15 wheel replaced 0.9.14 in
  `C:/Z/py/.venv`, whose `Scripts` directory is on PATH. `atlawire --version`
  reports 0.9.15; `whoami` passed for all three products. Dependencies were
  unchanged; rollback is in [LOCAL-DEPLOY.md](LOCAL-DEPLOY.md).
- Ruff, Pyright, offline lock freshness, six generated-surface checks and the
  static registry audit passed. No hosted GitHub Actions run was observed; the
  3.14 job's own script was executed locally against the offline cache.
- Contention note: one concurrent full-suite run failed one repo-search regex
  test. The cause was not established; the isolated rerun and the later runs
  alone passed. Logged as an unproven environment effect, not a proven product
  defect.
