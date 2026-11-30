# Live tester handoff for AtlaWire 0.9.11

Status: **candidate only; live execution is blocked pending the signed-off
preflight below.** The tester executes approved rows and records observations.
The maintainer reconciles the log against independent evidence and owns defect
triage and changes.

## Candidate and fixture evidence

| Input | Value |
|---|---|
| Wheel source | `d8d08f4`; Windows CPython 3.14.10, uv 0.13.10 |
| Wheel file | `atlawire-0.9.11-py3-none-any.whl` |
| Wheel SHA-256 | `500f1033bbc6fc327bc4e9f25b881af1a4f0f6c2f6baa0d867b30d222728f243` |
| Exported runtime lock SHA-256 | `5831d8569db5ea9ed03d373304d3cd9bef3dbfcef601817dccf372484dbb8e0d` |
| Installed launchers | `installed/Scripts/atlawire.exe` and `installed/Scripts/python.exe` relative to the candidate directory |
| Deployment observations | Jira Server 8.22.2; Bitbucket Server 5.10.0; Confluence deployment version unobserved; 6.6.0 is a reference only |

Discovery used direct Requests GETs and the saved PAT provider. It observed
35 requests, 34 HTTP 200 and one HTTP 404, with no retries or redirects. The
local fixture packet records distinct Jira keys, Confluence content IDs and
versions, Bitbucket repository identities and cursors, a pinned raw-file
SHA-256 for a Markdown and a Java file, and two pages of Bitbucket comparison
results. Its four input receipts and bound sheet stay local. Discovery did not
use the candidate wheel to compute expected outputs. The sheet contains 42
rows: 38 registered-read rows awaiting exact review and four blocked rows
(two Jira attachment and two BBK differential). No row is approved.
If every pending registered row is admitted, one execution of each has a
combined ceiling of 49 CLI and 19 Python requests. The four blocked rows and
the separate discovery traffic are excluded from that ceiling.

**Known gap:** on the verified Jira server the declared
`GET /rest/api/2/attachment/{id}/content` returned 404 for a metadata-confirmed
attachment. The same-origin, context-bound `/secure/attachment/{id}/…` URL
advertised by Jira returned 200, size matching metadata, and a digest.
This is a known target incompatibility of `jira.attachment.content`; its
positive row is blocked. Do not substitute the second URL as a generic
AtlaWire route or mark the binary family passed on Jira using Bitbucket data.

### Proposed Jira Server compatibility fix

Keep the public operation ID, arguments, response and successful behavior on
servers that provide the registered binary route. On a 404 only, have the named
operation read the attachment metadata once, verify the requested ID, and allow
one binary GET of the advertised attachment path. Bind it to the saved HTTPS
origin and deployment context, under `/secure/attachment/{same id}/` with one
valid filename segment and no query, fragment, redirect or encoded traversal.
Keep generic route access unchanged and reuse the existing byte, no-overwrite
and digest checks. The worst case for this named operation is three requests.

Acceptance: unchanged direct success uses one GET; the known fallback path
returns the expected digest via CLI and Python; 401/403 do not fall back;
wrong hosts, contexts, IDs or unsafe filenames stop before the binary GET;
missing metadata, interrupted bytes and destination collisions leave no new
published file. Test failure paths on loopback and independently review the
new route and ceilings before any live replay. This proposal is pending owner
approval for the route change and is not in the wheel above.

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
sheet and candidate files, including the installed runtime, before importing
AtlaWire or starting a launcher. The build receipt already records the pinned
launcher versions, import identity and offline catalog check. Use that evidence
and let the runner bind the current files before starting either launcher.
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
`load_saved_credentials(product, allow_http_loopback=False)`. For binary
use `atlawire.operations.read_binary` and a separate new destination.
For a Python row, set `$timeoutSeconds` to the row's timeout and use:

```powershell
$supervise = @'
import json
import subprocess
import sys

runner, bundle, case, approval, digest, timeout = sys.argv[1:]
argv = [sys.executable, "-I", "-S", "-B", runner, "--bundle", bundle,
        "--case", case, "--approval", approval, "--approval-sha256", digest]
try:
    completed = subprocess.run(argv, cwd=bundle, timeout=int(timeout), check=False)
except subprocess.TimeoutExpired:
    print(json.dumps({"case": case, "execution": "timeout", "wire_observed": False}))
    raise SystemExit(1) from None
raise SystemExit(completed.returncode)
'@
& $python -I -S -B -c $supervise $frozenRunner $bundle $caseId `
    $reviewedApproval $reviewedApprovalSha256 $timeoutSeconds
```

`-S` prevents site initialization until the runner has verified the installed
runtime fingerprint. The runner projects only oracle-matched values or
`<mismatch>` for selected fields and sets `wire_observed=false`. Compare the
projection to the frozen oracle and attach a separate sanitized wire trace
when available.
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

- Source suite: 1353 passed and two POSIX permission skips on CPython
  3.14.10 with `0.9.11` installed metadata visible. No Windows ACL verdict.
- Follow-up harness tests: 32 passed. The exact installed interpreter rejected
  missing approval and a runtime fingerprint mismatch; offline validation
  matched all 38 pending registered rows to their actual installed routes,
  inputs and ceilings. This was preflight verification without server calls.
- Final installed smoke on the named wheel: both executable launchers and
  Python SDK from an external directory, all 32 package files identical to
  source, 10 hash-locked runtime dependencies, and `uv pip check` passed.
  Eleven observed requests covered saved-profile resolution on loopback,
  Confluence continuation, Jira search POST and bounded GET retry, and
  Bitbucket binary bytes/receipt. This was representative installed evidence.
- Ruff, Pyright, offline lock freshness, six generated-surface checks and
  static registry audit passed. The 3.14 workflow's wheel job ran locally with
  the offline cache; no hosted Actions run has been observed.
