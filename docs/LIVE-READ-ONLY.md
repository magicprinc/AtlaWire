# Read-only end-to-end checks

Use this runbook to verify the installed CLI on a target deployment. It does not
authorize writes, load tests, discovery outside the selected scopes, or credential
migration. The default offline test suite never runs these live checks.
This runbook describes the existing nine-check runner. For local-release
acceptance on the installed wheel, first complete the artifact and read-only
preflight in the [delivery plan](../.development/atlawire-delivery/PLAN.md).
A run that is not bound to that reviewed wheel and case list is a smoke check,
not acceptance evidence.

## Run the nine-check gate

Run [checks/live_read_only.py](../checks/live_read_only.py) from the repository root
using the approved CPython 3.14 or later installation. Supply the three product
URL/token pairs used by the [quickstart](AGENT-QUICKSTART.md), or use the saved
profile described below, plus the fixture variables further down.
Inject credentials locally, not in command arguments or reports. Prefer tokens scoped
to the fixture project, space, and repository. Never test writes on real servers.

```shell
python -P -B checks/live_read_only.py --live
python -P -B checks/live_read_only.py --live --saved
```

The runner refuses to start without `--live`. Without `--saved` it also requires a
valid URL/token pair for all three products. With `--saved` it requires no product
pair at all: each child resolves its own product through the existing provider,
which reads `BBK_CREDENTIALS` (absolute) or the per-user BBK file, and the runner
forwards only that override plus an allowlist of ordinary OS variables. The saved
token is never copied into the parent's argv, stdout or stderr.

Either mode uses at most nine CLI processes and 27 HTTP requests; `--timeout
SECONDS` bounds each process (5–300 seconds; default 30). The request ceiling is a
property of the fixed case list, not of this sentence: verify it for the reviewed
cases you actually run. The runner emits fixed labels and categories, never
captured output, settings, queries, IDs, or exception text.

| Check | Expected evidence |
| --- | --- |
| `jira.discovery` | Scoped JQL returns the known issue key within ten results |
| `jira.issue` | Returned issue has the expected key and readable fields |
| `jira.comments` | Expected comment ID and a nonblank body on a complete single page |
| `confluence.search_page` | Scoped CQL returns the known page ID within ten results |
| `confluence.page` | Expected page ID and nonblank storage body |
| `bitbucket.indexed_search` | Repository-scoped search highlights the expected Java path |
| `bitbucket.pull_request` | Expected PR ID, title, and state are readable |
| `bitbucket.pull_request_files` | Expected changed path is present |
| `bitbucket.java_file` | Exact bytes at the pinned commit match the independent SHA-256 |

Both modes require the same fixtures. In saved mode the child reads its own
profile; nothing needs to be exported for the three products except
`BBK_CREDENTIALS` when the store is not the default path.

| Fixture environment variable | Value |
| --- | --- |
| `ATLAWIRE_LIVE_JIRA_JQL` | Approved, narrow discovery query |
| `ATLAWIRE_LIVE_JIRA_ISSUE` | Independently checked issue key |
| `ATLAWIRE_LIVE_JIRA_COMMENT_ID` | Independently checked comment with a nonblank body; choose an issue whose visible thread fits one page |
| `ATLAWIRE_LIVE_CONFLUENCE_CQL` | Approved, narrow discovery query |
| `ATLAWIRE_LIVE_CONFLUENCE_PAGE_ID` | Independently checked page ID |
| `ATLAWIRE_LIVE_CONFLUENCE_MARKER` | Optional independently checked storage text |
| `ATLAWIRE_LIVE_BITBUCKET_REPO` | `PROJECT/slug` with indexed, read-only access |
| `ATLAWIRE_LIVE_BITBUCKET_SEARCH_QUERY` | Exact indexed term |
| `ATLAWIRE_LIVE_BITBUCKET_SEARCH_PATH` | Known indexed default-branch Java path |
| `ATLAWIRE_LIVE_BITBUCKET_PR_ID` | Independently checked PR ID |
| `ATLAWIRE_LIVE_BITBUCKET_PR_PATH` | Expected changed path |
| `ATLAWIRE_LIVE_BITBUCKET_FILE_PATH` | Java path at the pinned commit |
| `ATLAWIRE_LIVE_BITBUCKET_FILE_REF` | Full 40-hex commit ID |
| `ATLAWIRE_LIVE_BITBUCKET_FILE_SHA256` | SHA-256 of those bytes, obtained independently of AtlaWire |

Exit `0` means all nine checks passed. Exit `1` means a check failed or timed out.
Exit `2` means configuration or arguments are absent or invalid. No skipped check
counts as a pass.

## Verify pagination and failures separately

The bounded gate does not prove pagination. Pick a scoped fixture that crosses a real
server page boundary. Independently read the expected IDs in server order, including
the next page, and compare them with the CLI result. Use offline fixtures for induced
later-page failure and cap exhaustion; those paths must fail without partial stdout.

`find-repos` is deliberately bounded by `--limit`: it reads the visible project
list in full first, then pages each project's repositories in server order and
stops repository paging once the requested number of actual matches is reached.
It neither reorders rows nor requests another repository page to prove that no
later match exists. Treat a limited result as a prefix and report the limit; do
not use it as evidence of absence.

For cursor-paged Bitbucket reads, a present echoed `start` or `size` that
disagrees with the requested cursor or returned row count is a failed read with
no rows; an omitted echo is accepted. Cover that offline rather than assuming
every 5.10 response echoes both fields.

Record only the tested revision, sanitized command scope, fixed result labels, and
counts. A single valid page is not evidence for all pagers. Use the
[feedback template](FEEDBACK.md) for failures; do not attach payloads or raw logs.
