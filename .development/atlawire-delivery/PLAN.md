# AtlaWire: local delivery and acceptance

Revision 3 · 2026-11-30 · Execution plan for the local Windows release.
This is the current plan. The older plans and reports are preserved as decision,
contract and evidence sources; their commands, counts and release mechanics are historical.
The starting-point counts below are audit history. Current scope adjustments
are recorded separately from the starting evidence.

## Scope and starting point

AtlaWire must let OpenCode, DSH and Command Code agents **search, inspect, verify
and compare** data on the owner's existing Jira, Confluence and Bitbucket
servers. Ship the CLI and Python library as first-class interfaces. Use PATs
from the existing local configuration; only a human changes server state.
Use CPython 3.14+ and `uv`, verify on Windows, and keep portable code where
practical. The release is local. MCP is optional and has no dependency on the
critical path. Retain the useful existing read functionality and BBK workflows.

### Approved adjustments

- `ci_111`: add a Windows CPython 3.14 job in `.github/workflows/ci.yml` for
  lock freshness, wheel build and isolated installed verification.
- `examples_112`: provide runnable `argv` templates for a selection of useful
  operations and agent-facing documentation for every operation. This
  supersedes the all-operation runnable `argv` requirement.
- `live_113`: bounded read-only Discovery using the existing saved profile or
  browser is authorized to obtain independent case fixtures. Discovery has its
  own recorded requests and ceilings; it is neither acceptance nor agent-host
  activation. Acceptance still requires the independently reviewed preflight.
- `budget_114`: research the byte budget in both fetch modes and with parallel
  workers, then decide and verify an accurate public contract.
- `version_115`: increment the package version for a changed wheel and update
  the release documentation to match. The next candidate is `0.9.15`.

Starting revision: `28f825f` (audit fixes on `ed25863`); package version
`0.9.10`. The existing `dist/` wheel and [prior receipt](../../checks/VERIFICATION-RECEIPT.md)
predate the fixes. A same-version wheel is not the same artifact. The existing
registry exposes 317 operations (199 required standard reads, 117 opt-in admin
reads, one addition), including seven binary operations (six required). The
catalog has 92 top-level commands, and only three required IDs currently
provide an example `argv` through `--describe`. The
[frozen inventory](../rest-inventory.json) counts 252 documented rows, 53
excluded and zero unresolved under its rules. All 199 required rows are
registered; 150 declare generic JSON and 88 have no declared query fields.
These are review inputs, not a verified coverage claim. The WADL snapshot
records Jira 8.22.2 and Bitbucket 5.10.0, and no observed Confluence version.
Confluence 6.6 is a reference, not a deployment or PAT-version claim.

## Audit findings and work order

The operating model is one local owner and their agents, sometimes in parallel,
against existing installations. Start with the **P0 boundary** items. Then fix
**P1 incorrect evidence and unsupported required contracts** in independent
slices. P2 items need bounded verification or an observed compatibility need.
Keep working command names, JSON shapes and read workflows unless a necessary
safety change or approved contract change requires otherwise. Static findings
are not claims of reproduced live failures.

| ID | Finding on `28f825f` | Executor task and decisive acceptance |
| --- | --- | --- |
| RO-01 · P0 | The CLI's shape match is in `operations.require_declared_route`, while Python `sdk.request_json_with_status` and `sdk.download_to_file` only check method/path and a coarse admin guard. The registry deliberately excludes at least one documented GET with a write effect. The generic CLI also accepts caller-supplied query values instead of enforcing the selected operation's contract. | Reuse a shared policy for supported generic calls based on product, method, canonical path, validated parameters, privileged scope and semantic POST rules. Preserve intended identifiers and approved multi-segment file routes; ambiguous matches must not weaken scope. Give callers a migration path before changing the raw Python contract. On public CLI, Python JSON and Python binary paths require zero requests for unapproved input and exact dispatch for approved equivalents. Use synthetic fixtures only for refusals of unsafe operations. |
| RO-02 · P0 | `tools/check_read_only.py:142–181` approves POST by ID alone and permits unaudited GETs that lack an obvious verb. It does not inspect request owners outside the registry. `confluence_conversion.py:15–19` documents possible macro effects absent from the checker's verdict. The SDK permits a Bitbucket preview POST outside the registry; indexed search uses a separate plugin POST. | Inventory actual request owners: registry JSON and binary, typed adapters, login/identity, plugin search and conversion. Pin semantic exceptions to product, method, route, constrained inputs and evidence. Keep the heuristic as a lint signal. Add a negative control that binds a known semantic-read ID to another synthetic route. Independently approve the effect-free subset before real PATs. An uncertain converter/plugin stays outside the live agent allowlist until justified; agree on its compatibility path. |
| SEC-01 · P0 | `SdkRequestError` retains raw excerpts and media headers; only serialized `body` gets the new redaction (`sdk.py:180–215`, `:987–1002`, `:1108–1129`). `download_to_file` publishes bytes and returns the raw media header, unlike the credential-echo check on the other attachment path (`bitbucket_attachment.py:110–123`). | Sanitize at the point where diagnostics and receipt metadata become public; retain useful status/category and non-sensitive detail. Test echo rejection on the public exception, CLI error JSON and both binary paths before publication. Confirm documented binary media; refuse known login/error representations without globally rejecting valid files. |
| SEC-02 · P0 | `confluence_markdown._is_safe_destination` checks normalized input, but `_escaped_destination` can emit entity syntax the Markdown consumer interprets again. Current regressions inspect strings rather than parsed destinations. | Require renderer-level acceptance for anchors, `ri:url` links and images. Preserve legitimate labels, safe addresses, relative paths and Confluence/attachment pseudo-links. No executable scheme after the supported renderer's decoding. |
| INTEGRITY-01 · P1 | Typed JSON GET/POST in `http.py:661–671` and `:747–755` still call `_read_limited`; strict gzip trailer validation at `:894–949` covers the SDK/text/binary callers. Existing incomplete-gzip tests cover those other paths. A parseable prefix is not a complete response. | Reuse the validating reader where the contract promises completeness. Reject incomplete bodies that would otherwise parse, with no success output and accurate error/status taxonomy. Positive controls: identity and complete gzip, exact/over decoded cap. Determine the target's other content encodings before changing their support. |
| INTEGRITY-02 · P1 | `_read_all_issues` (`jira.py:1837–1851`) uses only the current page's total; an earlier total disappears when a later page omits it, and a subsequent empty or changed-total page can close the walk early. `_read_search` already retains and validates totals. In Confluence, `_page_has_more` (`confluence.py:1276–1280`) prefers `totalSize` even when a valid next link says more rows exist, contradicting the CQL metadata promise at `:593–601`. | Preserve the earlier Jira total across omitted echoes; reject changed totals and early EOF, with missing-echo and no-total success controls. Ensure conflicting Confluence metadata cannot yield a complete result; test exact limit with a valid continuation, retain validated offset/destination rules. Preserve each product's pagination protocol. |
| OUTPUT-01 · P1 | Named CLI checks argument names before loading credentials, but checks binary `--out`, scope and typed constraints later (`cli.py:1161–1269`, `:1294–1332`). Generic CLI resolves credentials before route validation (`:1363–1393`, `:1453–1484`). Local errors can look different depending on whether credentials exist. | Validate scope, bounded arguments and output requirements before credential access where possible. Pin machine exit/error behavior against actual callers; preserve legacy output deliberately. Pair no-credential/no-request assertions with positive saved-provider cases. |
| RELEASE-01 · P1 | A successful `--check` or import does not prove a complete installed registry. `_install_manifest_operations` and `_install_admin_operations` skip some bad rows even when their container parses; subprocess tests can force checkout `src`. Earlier green evidence did not use the final wheel. | Verify installed operation identities and declared surfaces against independent frozen expectations. Prove the checks detect a missing packaged row and an accidental checkout import. Pin build input, installed app and external runner identities separately. |
| SETUP-01 · P1 | The Windows enrollment path stages and replaces credentials in the destination directory (`credentials.py:205–220`); the effective protection is that directory's ACL (`file_publication.py:97–108`). POSIX permission tests skip Windows. A forward of a relative `BBK_CREDENTIALS` from an external cwd can also select a different store (`credentials.py:54–66`). | Verify effective access to both the staged and replacement synthetic file in the supported private Windows directory. Preserve the original configured target across the cwd switch without logging the path; a two-directory synthetic test with distinct files must prove the actual provider selection. Do not add ACL management or re-enroll working live credentials. |
| SETUP-02 · P1 | `login` checks terminal input but calls Click's hidden prompt without trapping `GetPassWarning` (`cli.py:1640–1658`). Click delegates to `getpass`, whose fallback can read with echo. The command also directly replaces the saved pair without the confirmation in the prior delivery contract. | Stop before visible input and require confirmation before replacing a configured pair. Preserve the original store on cancellation or failed verification. Keep the documented single-writer rule; the current lock is process-local. Use a supported owner-private staging directory. Cover Confluence anonymous-200 refusal through `login`, with an authenticated positive control. |
| RUN-01 · P1 | Both the [nine-check runner](../../checks/live_read_only.py) and [BBK differential](../../checks/test_bbk_live_parity.py) parse `jql --json` as an array, but CLI emits a metadata object (`cli.py:4867–4869`). CQL and comment checks also assume arrays and mishandle capped output. Earlier runner test files referenced in audit slice E are absent from the default suite. | Reconcile each validator with each tool's actual shape. Add default offline runner contracts using actual CLI output: known IDs, complete and capped pages, malformed output and missing fixture. Do not classify valid output rejected by an outdated oracle as a product or server failure. |
| FILE-01 · P2 | `file_publication.publish_new_file` commits by a no-overwrite link. Cleanup is best-effort (`:60–63`, `:78–87`), despite unconditional language in download contracts. The inspected tests do not establish final publication collision in both CLI paths or Windows ACL policy for retained staging material. | Test collision between staging and publish, unsupported filesystem and cleanup failure. Preserve pre-existing bytes and truthful post-commit status. Document cleanup guarantees and supported destinations; do not add any overwriting fallback. |

### Repository search work package

Fix truthful outcomes and pinning first, then align option compatibility and
real work limits. Keep index, files, archive, `grep-repo` and `scan-extension`
available. Reuse existing pagers and match logic, with no new scheduler unless
the accepted concurrency contract requires one.

| ID | Finding | Decisive acceptance |
| --- | --- | --- |
| SEARCH-01 · P1 | Index mode drops `path_glob` and case intent, and does not receive work limits beyond `limit` (`repo_search.py:171–197`, `:248–314`). The literal `auto` branch can select index for a case-sensitive request. CLI help implies the limits apply (`cli.py:2114–2124`). | Keep defaults if compatible. Recommend honoring path filters where the plugin evidence permits and routing `auto` to bytes for semantics the index cannot prove. Refuse an explicit incompatible option or implement it; never accept and drop it. Distinct file types and case variants should produce correct rows or an explicit local error through CLI and Python. Test exact requests for supported caps. |
| SEARCH-02 · P1 | Post-read checking added in the audit still leaves expiry between the check and matching; `_match_rows` can return no rows for an unsearched file. A helper timeout induced by the remaining search budget is reported as a hard regex failure and loses earlier hits (`:597–620`, `:679–713`, `:752–770`). | With a controlled clock and helper, cover expiry before, during and after the match boundary in both file and archive modes. Completed work survives a search deadline as documented, unsearched files do not increment counters, and a true regex failure stays distinguishable. Reject non-finite time budgets. |
| SEARCH-03 · P1 | The deadline starts after repository enumeration, and resolve/list/archive calls may begin or continue without a budget check (`:364–396`, `:483–529`, `:567–572`, `:648–657`). `max_pages` only reaches repository enumeration; the file walk uses a separate implicit cap. | Define the start, scope and accounting of the timeout and page caps. Recommend a cooperative deadline covering all stages, no new upstream work after expiry, and a disclosed bound for already-started I/O. Make `max_pages`' scope and diagnostic remedy agree with the real pager. Synthetic tests count requests across listing, ref, files, archive and helpers. |
| SEARCH-04 · P1 | Each worker receives the full `max_bytes` (`:383–396`, `:603–609`, `:648–696`); archive download and decoded entry limits share the same number. A total can exceed `--max-bytes`; compressed payloads are buffered per worker. Per-entry archive errors and non-text skips differ from files mode. | Decide the public scope before editing. State per-call vs per-repository vs per-entry and compressed vs decoded units, and whether non-text is skipped or rejected. Show two repositories, exact/over cap, large entry and mixed valid/non-text files through both fetch modes. Keep completed matches for agreed budget outcomes and no success data for integrity failures. Verify the aggregate resource bound with one and several workers. |
| SEARCH-05 · P1 | Index fallback emits context-only snippets as match lines; it drops the plugin's explicit `matchEvidence`. `files_eligible` counts output lines and `files_scanned` includes results removed by the repo filter (`:285–328`; `bitbucket_search.py:272–289`). Default-branch selection only checks that `latestCommit` is nonempty (`:534–549`). | Distinguish confirmed line matches from file leads; define count units and scope without deriving coverage of an inventory from index hits. Test a no-highlight result, multiple lines per file, a filtered repository and an invalid commit before the first file request. Preserve the committed upstream-file and output-row cap regressions. |
| SEARCH-06 · P2 | Parallel mode submits all targets immediately and waits after a failure; only output order is stable under concurrent time cutoffs (`:470–480`). The inspected `test_spec_repo_search.py` cases call Python; the historical live index/`path_glob` case checks no substantive filter result. The plugin's `hitCount` vs returned snippets and archive path conventions are deployment questions. | Add at least one real CLI entry-point regression for each disputed option family. Do not infer exhaustive line coverage from snippets. Validate plugin/archives on scoped fixtures; consider cancellation of still-paused work only with a concrete workload or contract. Document deterministic ordering separately from the completion set under timeout. |

The previous fixes still protect their tested cases: CLI admin scope, BOM
normalization, non-interactive login, local staging failure and index cap
reporting. They do not discharge the findings above.

### Phase 1: Reconcile scope and fix demonstrated gaps
**Status:** pending

- [ ] **R2 / REST coverage.** Use the inventory, the checked-in WADLs and
  versioned references as the starting denominator. Reconcile in both
  directions with the registry, including normalized aliases, plugin reads,
  non-REST download paths and the recorded exclusions/deferred routes. For
  each row record source/version and anchor, method and route, operation ID,
  side-effect/permission evidence, parameters (including constraints, defaults
  and body), statuses/media, important fields and continuation. Separate
  semantics (read/mutating/unresolved), privilege (ordinary/explicit),
  scope (required/approved exclusion), and evidence (offline/direct live/
  representative/inconclusive). A read can be privileged, required and
  inaccessible to the current PAT at the same time. Explain the 53 exclusions and their
  overlap with admin reads; do not add the totals as if disjoint or drop a
  useful read because it was absent from the denominator. Review deferred
  binary/admin reads and Confluence attachment **bytes**, separately from
  metadata. Implement an established in-scope read with the existing bounded
  primitives; escalate genuinely ambiguous side effects, permissions or scope.
- [ ] **R2 / verify real contracts.** Distinguish `no documented query fields`
  from `not verified`; compare with WADL, version-matched documentation and
  existing target observations. Obtain fresh live evidence only after the
  Phase 4 preflight. WADL agreement alone does not prove optionality or
  response shape. Generic JSON is fine where the contract permits it;
  pin meaningful status, kind, evidence fields and exact request rather
  than inventing DTOs. Use existing generators; document precedence of
  reviewed manual constraints, preserve fixed points, and require independent
  fixture expectations. Adjudicate open items from
  [the live tester](../../checks/TEST-FINDINGS.md) and its
  [retest](../../checks/TESTER-REVIEW-2026-11-27.md) as fixed with a test, current
  defect, fixture/permission/version limitation, or unsupported claim; do
  not copy their historical aggregates into a current receipt.
- [ ] **R3 / seal the read boundary.** Resolve RO-01/02 and SEC-01/02 first.
  Keep the adapters, registry, synchronous Requests transport and current
  output contracts. Verify product/context, placeholder overlap, case rules,
  and query side effects across typed and generic paths. Preserve
  D-14: named admin reads remain explicit opt-in where already supported;
  permissions still come from the PAT. No added admin privileges to get a
  green gate. An arbitrary same-account Python process is outside the
  library's enforcement boundary. Agree on a compatibility path for the
  lower-level SDK and `client_for` export before altering public calls;
  mere absence of the public name `session` does not prove restricted
  transport. Keep agent instructions on the approved entry points.
- [ ] **R3 / verify truthful evidence.** Apply INTEGRITY-01/02, OUTPUT-01
  and the SEARCH work package. Reuse the audit regressions and check exact
  nodes for each distinct guarantee. Preserve retirement of `updateHistory`; do not test it on
  real servers. Verify `failFast` only by safe documented evidence and state
  any unobserved effect. Carry forward the fixture/runner issues from
  [audit follow-up, slice E](audit-follow-up.md#work-order-for-the-implementer):
  reach the bad cursor before the exact cap, test non-launchable argv in
  Python, use independently invalid late-row IDs and rendered semantics,
  and verify runner argument checks, Windows `SystemRoot`, explicit child
  interpreter, credential isolation and actual subprocess coverage.
- [ ] **R4 / owner setup and local output.** Close SETUP-01/02 and document
  FILE-01. Verify URL binding and override precedence for per-product
  commands, `read`, `api-get`, `api-request`, `find` and `whoami`; they do
  not consume saved-mode environment overrides uniformly. Preserve the
  intended interface or document command differences. For invalid output
  destinations, cover early validation and the later atomic no-overwrite
  check. The two file commands currently differ on missing-parent creation
  and local error format; keep or change those contracts explicitly.
- [ ] **R1/R4 / align the shipped guide before freezing the build.** README owns
  local install/status and exact tested compatibility; `docs/API.md` owns Python;
  quickstart owns CLI behavior; `docs/AGENT-SKILL.md` owns command selection;
  registry owns per-ID metadata; live runbook owns verification; migration guide
  owns BBK differences; CHANGELOG owns visible changes. Correct stale Python
  paths, generic CLI admin/route and semantic-POST claims. For Python examples
  resolve the selected local pair inside the process; no credential appears
  in an agent prompt, command line or example output. Prepare the usage guide
  and any version/README changes before building, since README is wheel metadata.
   For each registered ID, `--describe` is the operation reference: canonical
   command, declared inputs, scope and result kind. The agent guide explains
   query/body, pagination and binary output (`--out` / Python `read_binary`),
   including where deployment or permission evidence is still needed. Check
   the selected runnable `argv` templates with synthetic fixture substitutions.
   Keep one registry.

**Exit:** each required, privileged and excluded candidate has a reason and
named verification work; no known unsafe default or unresolved side-effect
classification in any path the agent can select. Record evidence-dependent
version/permission questions for Phase 4 instead of inventing answers here.
Fixed defects have distinguishing tests. Preserve justified exclusions and
record owner decisions before material scope or API changes.

### Phase 2: Prove source contracts and preserve agent workflows
**Status:** pending

Maintain three coverage lists: **R2** REST inventory/contracts, **R1/R3/R4**
public CLI and Python entry points/aliases, and **R5** BBK workflows. Give
each item a test or check ID, expected outcome, runner/owner and separate
source, installed and live result. Reuse existing artifacts and evidence
tables; one test may cover several rows. Do not conflate registration with a
contract result, or absence of a fixture with an exclusion.
Prepare the bounded live-runner changes specified in Phase 4 before the
Phase 3 source freeze. Test them first with synthetic fixtures here and
repeat the artifact-identity preflight before using the real configuration.
Close RUN-01 here. Freeze small, named case definitions and a self-test seam;
do not make live auto-discovery or the whole historical suite part of the CLI.
Prepare a safe-case manifest before the freeze: fixed entry point, product,
fixture class, independently expected result, request ceiling (including
retries and nested reads), secret-handling rule and synthetic proof per case.
Keep fixture values in the approved local input channel; tracked files contain
only names, rules, fixture-free templates and sanitized evidence. Confirm
availability using existing evidence or with the owner before doing expensive
work around a case. In particular, confirm a positive CQL fixture and known
IDs for real continuation before freezing; older reports include an empty CQL
index. If the owner cannot identify a suitable fixture, document the blocked
  gate before the freeze; an exact page GET does not verify CQL. Use only the
  separately authorized Discovery lane to observe candidate fixtures here.

| Coverage area | Decisive checks and existing starting points |
| --- | --- |
| Discovery / CLI–Python | `test_spec_read_operation_{contract,e2e}.py`, `test_spec_cli_error_contract.py`, `test_spec_public_exports_e2e.py`. Offline help, brief/full catalog, `operations`, `--describe`, unknown ID and action conflicts with no credentials/network. Execute advertised argv on a synthetic fixture; compare it with `read_operation` for JSON, `read_binary` for binaries, and a typed call for the same resource where available. Keep useful typed CLI and Python workflows and document compatibility forms instead of renaming them. |
| REST / paging | One independently specified exact-wire and response case per required ID; explicit local coverage for every privileged ID. Document source of expected method, path, query/body and identity. Shared tests cover wrong type, repeated values, encoding, wrong product/context, empty success, late bad rows, missing optional totals, opaque next cursor and page-first semantics. Check Jira offset, Confluence continuation and Bitbucket cursor separately; distinguish bounded full scans from single pages. |
| Transport / local files | `test_spec_transport_safety.py`, `test_spec_error_shapes.py`, `test_spec_declared_route_scope.py`. Cover 200, declared 204, refused 206, wrong media/shape, finite JSON, interrupted/gzip bodies, exact/over cap, protection from redirect on GET/semantic POST and credential echo. Pin HTTP status versus no response, sole retry owner, cumulative waits and TLS/POST terminal behavior. For both binary file entry points exercise known bytes/hash, final collision after staging, interruption, no receipt, preserved destination and temp cleanup. |
| Setup / errors | `test_spec_login_command.py`, `test_spec_cli_credentials_contract.py`. Verify saved and explicit env pairs, non-interactive/no-prompt paths, URL binding, authenticated probe (including Confluence anonymous-200 refusal), cancellation/failure, atomic single-writer save and preservation of other entries. Document the tested `login` path per deployment; no live token creation/revocation in automated checks. Preserve machine vs legacy error output (JSON envelopes, exits 0/1/2, stderr and sanitized detail) as tested. |
| Jira / Confluence | JQL/CQL and continuation; exact issue/page/version, comments/worklogs/history/metadata/attachment bytes, author resolution and listing transitions only. Validate raw, JSON and Markdown forms, one-fetch reuse, link safety, panels/code/tables/mentions and effect-free conversion where supported. Keep the current converters; compare with prior BBK behavior on safe fixtures. |
| Bitbucket / federated | Projects, repositories, refs/branch case, exact file/raw/archive, commit and PR review packets/comments/diffs, renamed/forked paths, explicit truncation and bounded fallback. Search plugin vs pinned bytes/files/archive, retained prefix and caps. `find` distinguishes absent pair, true empty, failed term, exhausted budget including extra pages and all-failed; successful terms survive but failed page sequences do not become partial successes. Check `whoami` and `selftest` per product. |
| BBK and practical adoption | Reconcile the [39-command baseline and test dispositions](../review/2026-11-20_BBK_PARITY_BASELINE.md), [function mapping](bbk-parity.md), [migration guide](../../docs/MIGRATION-FROM-BBK.md) and [broader tester](../../checks/TEST-FINDINGS.md); these cover different surfaces. Inventory CLI flags, Python-only helpers and applicable historical tests, including content forms, compact converters, search, review and attachments. Record equivalent/improved/deliberately different/out of scope with evidence; port only missing discriminating cases. Preserve BBK until the owner separately approves retirement. |

Run source checks from the repository root with the approved CPython 3.14
toolchain. Use synthetic credential settings, no inherited live flags, and an
owned test scratch directory. Start a restricted child environment; preserve
required Windows process variables (including `SystemRoot`) and explicitly
allow only the intended Python/launch paths and synthetic configuration. Do
not use real saved configuration or rely on clearing one token variable.
In fresh Git Bash set `PY314` to the approved absolute development Python
path; check interpreter identity before proceeding. Stop on errors and record
actual exits and skips. Existing CI uses Python 3.15 and an editable install;
its receipt cannot pass this Python-floor or wheel gate.

```bash
"$PY314" -B -c 'import sys; assert sys.version_info[:2] == (3, 14); print(sys.executable, sys.version.split()[0])' || exit
uv lock --check --offline || exit
"$PY314" -m ruff check src tests checks tools || exit
"$PY314" -m ruff format --check src tests checks tools || exit
"$PY314" -m pyright src || exit
export PYTHONPATH=src
for script in build_rest_inventory build_read_manifest build_query_surface build_admin_surface check_api_surface build_api_surface_docs; do
    "$PY314" -B "tools/$script.py" --check || exit
done
"$PY314" -B tools/check_read_only.py || exit
unset PYTHONPATH
"$PY314" -B -m pytest -q -p no:cacheprovider --cov=atlawire \
    --cov-config=.development/coverage-subprocess.ini --cov-report=term-missing tests
```

Confirm branch coverage includes a known child-only path; a green suite or a
percent without this check is not coverage evidence. No new percentage floor.
PR fallback and review packets are not snapshots (`bitbucket.py:1182–1187`,
`pr_review.py:517–523`): keep the documented limitation, and have the pilot
verify a particular claim against pinned commit evidence. Do not reinterpret
a clear `partial` flag or an unflagged server cap as proof of completeness.
Record unchanged tests rejecting the historical or controlled fault and
passing the candidate at critical boundaries; don't create a mutant for each
route. Keep faulty variants in an approved isolated snapshot. Audit locked
third-party dependencies with `uv audit --locked --no-build --no-python-downloads`
if advisory access is approved, and inspect candidate/staged files and wheel
contents for secrets, private data and provenance.

**Exit:** full offline and static gates pass; no unexpected skip, unresolved
critical regression or required operation without a decisive case. Retain the
test-depth and negative-control oracles from the
[historical test program](test-plan.md#3-required-scenarios-and-what-each-test-must-reject)
where applicable; use current files, not the expired command snippets.

### Phase 3: Build and prove one clean wheel with uv
**Status:** pending

Freeze a clean, reviewed source revision, package version, lock and exact
already installed CPython 3.14 executable before the build. Use a new
owner-approved scratch directory outside the checkout; the development
environment and the existing agent installation are separate. Prefer a
dedicated `uv` environment for both the generated console launcher and the
Python API. Use the same hashed artifact and pinned runtime dependencies for
handoff. Do not reinstall into the Windows shared development environment.

From the pinned checkout, with `$scratch` an absolute new approved directory
and `$python314` the absolute approved interpreter, use PowerShell syntax
(`uv` is the standalone executable; check every exit):

```powershell
uv build --wheel --offline --no-python-downloads --python $python314 --out-dir "$scratch/dist"
uv export --locked --offline --no-dev --no-extra dev --no-emit-project --output-file "$scratch/runtime.txt"
uv venv --no-python-downloads --python $python314 "$scratch/installed"
```

Set `$wheel` to the only wheel produced in this new `dist` and
`$installedPython` to `"$scratch/installed/Scripts/python.exe"`. Record a
SHA-256 of `$wheel` and `runtime.txt` and the build/dependency tool versions.
Verify the runtime export contains hashed runtime requirements and excludes
the editable project and its dev extra.
If the offline cache misses, record the missing artifact and obtain approval
for fetching the reviewed pinned inputs; no editable fallback or lock refresh.
Record the actual isolated Hatchling build dependency environment separately
from the exported runtime lock; `uv build` can resolve a build environment
that is not covered by `runtime.txt`.

```powershell
uv pip install --offline --only-binary :all: --require-hashes --python $installedPython -r "$scratch/runtime.txt"
uv pip install --offline --no-deps --python $installedPython $wheel
uv pip check --python $installedPython
```

Run from an empty working directory outside the checkout with `PYTHONPATH`
unset and user-site loading disabled (`PYTHONNOUSERSITE=1` in the runner's
allowlist or explicit `python -s` for module children). Check `atlawire.__file__`,
the interpreter prefix, distribution version and embedded `manifest.json`,
`query_params.json`, `admin_operations.json`
and guide availability. Assert that the full path to the generated
`atlawire.exe` and `python -m atlawire` exercise the wheel in two working
directories. Test one deterministic Jira, Confluence and Bitbucket slice
first, then the required installed matrix, compatibility tests and binary
receipt. Prefer a runner that launches the wheel's exact interpreter or
console from an external process so pytest or other dev dependencies cannot
mask undeclared runtime dependencies. If pytest is needed in the target,
use a separate installed-wheel test environment with matching locked dev
dependencies (explicit `uv export --extra dev`, installed only in that test
environment) and `-o pythonpath=`. Repeat runtime-only smoke in the release
environment. The read-operation, login, public-export, raw-file, PR review,
inventory and manifest subprocess tests force child `PYTHONPATH` to `src`;
list selected wheel nodes explicitly and fix their launchers before counting
them as installed evidence.
Verify each child target independently; parent import identity is insufficient.
Run real launcher tests, not just `CliRunner`, and fail on a checkout import.
Execute the advertised argv with only documented substitutions for a
continued page, `jira.search.post` and Jira attachment bytes; verify exact
request and result identity or digest against independent fixtures.

**Exit:** same wheel/hash, two entry points, independent installed import
assertions, offline route/workflow evidence and sanitized receipt. Establish
that the exact installed bytes and entry points were exercised; a same-version
source checkout or a passing source subprocess is insufficient. Rebuilds
invalidate artifact-bound evidence even if the package version is unchanged.

### Phase 4: Accept on real servers and in agent sessions
**Status:** pending

See [Live tester handoff](live-acceptance.md) for the 0.9.12 candidate, locally
bound fixture inputs and pending approval. Legacy batch and parity entry
points do not authorize a candidate run; each admitted case needs its own
reviewed binding.

#### Prepare without real PATs

- [ ] **Live-runner implementation to complete in Phase 2.** Extend the
  existing nine-check runner with an explicit saved-provider mode. Its env-only path requires six
  variables and will refuse a saved-only setup. In the new mode the fixed
  CLI child resolves its own product through the existing provider without
  `--token-from-env`; pass only the allowed OS settings and applicable
  configured file override. Resolve a relative override against the original
  invocation cwd before changing directories; check SETUP-01. Keep env
  mode compatible. Preflight that exact
  saved-only path on Windows using synthetic distinct pairs and no product
  env pairs. For loopback, use an injected offline runner or explicit
  test-only harness; the real runner keeps the HTTPS policy. Assert no
  credential values in child argv or runner stdout/stderr.
- [ ] **Prepare the bounded run.** Record observed version, auth mechanism
  and fixture access by product; unknown Confluence version stays unknown with
  the source of compatibility evidence. Identify narrow known fixtures
  independently: issue/comment and paged JQL, page/revision/attachment and
  paged CQL, repo/PR/changed file with pinned ref and known byte hash, indexed
  marker and applicable admin reads. Use the fixture names in
  [LIVE-READ-ONLY.md](../../docs/LIVE-READ-ONLY.md). Record case-specific request
  and timeout budgets and expected identity/status before running. A missing
  fixture or permission is `inconclusive`; do not widen access or scan a
  live instance to fabricate a positive control.
- [ ] **Freeze the exact cases against the installed wheel.** Extend
  `checks/live_read_only.py` in Phase 2 for the needed fixed CLI cases; reuse only named
  cases from `live_consumer_matrix.py`, `e2e_param_matrix*.py` and
  `e2e_semantic_live.py` as contract or fixture material, not their discovery
  or sweep entry points. For BBK differential runs, use reviewed explicit
  nodes of `test_bbk_live_parity.py`. Replace its assumption of one interpreter
  for both children with the verified wheel launcher and an explicit existing
  BBK interpreter/root; keep the BBK allowlist and test the selection.
  Establish the wire request ceiling independently for each tool and case.
  Repository grep enumerates files before applying the exact glob; prove
  its page bound with a two-page fixture whose match is on the second page.
  A CLI row cap is not a network bound. A BBK case with no supported,
  demonstrable ceiling stays inconclusive until an authorized bounded case exists.
  Use `-o pythonpath=` if using repository pytest configuration.
  On loopback, prove one selected case emits only the
  approved request(s), no discovery or unselected requests; reject unknown
  cases before credential resolution. Inspect both captured child streams
  locally but never forward them. Inject distinct synthetic sentinels into
  child stdout/stderr and verify that the runner's public streams omit them,
  fixture values/IDs and raw errors. Record exact reviewed commands in
  the runbook before using real PATs. Run from external cwd with the verified
  interpreter and no checkout imports in parent or child. Bind the allowed
  pilot branches/commands to reviewed cases using existing permissions or a
  fixed invocation recipe; unlisted actions require separate review. Verify
  offline that an out-of-scope pilot invocation launches no child and sends
  no request. Preserve the
  runner allowlist, audited semantic-read exceptions and scope controls.
  No fault injection, toggles, setup writes or load tests on real servers.

**Gate before any real PAT or pilot:** independently review RO-01/02 and
SEC-01/02 and the exact installed wheel, runner, fixed commands, approved
fixture scope and allowed pilot branches above. Confirm synthetic refusal
tests, effective request ceilings and the credential/fixture boundary.
Record reviewer, source/runner revision, wheel hash and scope. Use existing
authorized evidence for server permissions; never prove permissions by
attempting a write. Renew review of affected paths if anything that can issue
a live request or any approved case changes. Activation does not extend the
approved scope.

#### Execute and record

- [ ] **Set the live pass rule per row.** Exercise the nine-check gate,
  representative materially distinct adapter/response families per product
  (real continuation, binary/content, safe semantic POST, one exact known
  read and a known search), and requisite BBK comparisons. Compare stable
  identities and meaningful fields/bytes, not ranking or nonempty output.
  For the indexed-search differential, replace the historical order check with
  an identity-set comparison on a known fixture that fits within the cap.
  A permutation must pass and a missing expected hit must fail. Keep order
  assertions where the contract promises that order (explicit sort or paging).
  Distinguish `direct pass`, `representative pass of named family; this row
  not executed`, `expected cap/refusal`, `failed` and `inconclusive`. Only
  accept cap/refusal for the specific negative contract it proved. A
  nonzero runner exit or a missing fixture is never a passing result;
  label setup, refusal and genuine product failures separately in the receipt.
  A representative path can cover an unrun ID's live dimension only with
  installed offline evidence, a named same-product family and accepted
  residual risk. A missing representative or incompatible required read
  blocks handoff. In particular, an empty index, an inaccessible fixture or
  a permission refusal does not pass a required positive check. Do not
  infer a product defect from those outcomes alone. For an approved
  alternate, require the same relevant behavior on the real deployment,
  or leave the item inconclusive for the owner. No artificial comparison
  where BBK and AtlaWire deliberately differ; verify the approved contract.
- [ ] **Agent walk-through and pilot.** Before sampling, authorize reversible
  pilot activation of the verified environment in the intended agent hosts.
  Record launcher and module identity in each, demonstrate the switch back
  to the previous installation, then use the verified candidate for the pilot.
  From the guide alone, without reading source or inspecting credential
  files, complete discovery; find a known
  issue, page and repository; reopen the exact issue/revision/PR or pinned
  file; request continuation; explain zero results and a cap; verify a
  binary receipt. Demonstrate controlled failures only offline. Exercise both CLI and Python and the
  usable entry point in each of OpenCode, DSH and Command Code. For Python,
  the supported local credential provider may read the configured file in
  process; the agent does not inspect it or receive raw credentials in its
  prompt, arguments or output. Verify that path with synthetic credentials
  where Python is used before the live pilot. Sample 20–30
  normal tasks per the prior pilot requirement; independently check at least
  90% correct without unplanned workaround or human intervention, with zero
  critical defects and no recurring core blocker. Record task denominator,
  fixture limitations, outcome, request counts and output sizes where
  useful. Keep private task material local and use the existing
  [feedback template](../../docs/FEEDBACK.md). The pilot score never waives
  a mandatory contract check.

**Exit:** installed artifact identity and all three deployments tied to a
sanitized receipt; no failed or missing mandatory live/agent evidence.

### Phase 5: Hand off locally and review
**Status:** pending

- [ ] Publish compatibility observations in the local receipt and verify the
  shipped/provided guide against them. If a correction changes build inputs,
  rebuild and repeat artifact-bound checks. `python-repl-mcp` is an optional
  consumer of the same installed library; no distinct AtlaWire server is
  required for this release.
- [ ] Self-review implementation and test sensitivity, then obtain independent
  fresh-context review of the exact candidate and independent executable
  evidence for material safety changes in an approved isolated snapshot.
  Record and resolve findings; rerun affected gates. No review is a substitute
  for missing execution evidence. See [verification receipt](../../checks/VERIFICATION-RECEIPT.md)
  for format, not candidate results: record commit/hash, tools and environment,
  commands/cwd/exits/counts/skips, fixture and capability status, failed-before
  and passing-after evidence, reviewed assumptions and remaining limitations.
- [ ] Hand over the tested wheel, its hash and runtime lock export, guide and
  receipt. Promote the verified pilot environment for owner-authorized agent
  launchers/imports. Keep the previous tool/environment and the verified
  launcher/interpreter rollback. No server changes, push, tag or publication
  are part of this local delivery. If a mandatory exit remains open, label
  the artifact a review candidate and list the exact missing IDs or evidence.

## Old-plan reconciliation

| Source | Preserved, closed or superseded |
| --- | --- |
| [Architecture and delivery](delivery-plan.md) | R1–R6 are carried through phases 1–5: discovery, declared reads, deterministic safety, separate owner setup, BBK and artifact proof. Grouped CLI, `AtlaWire.call` facade and SDK dependency are superseded by the current documented CLI and Python surfaces and Requests transport. Retain bounded diagnostics and non-interference; if the old rotating-log proposal is still needed, decide the storage contract with the owner before adding local writes, then verify safe fields, bounded concurrent rotation and failure isolation. |
| [Test plan](test-plan.md) | Independent wire data, all three evidence lists, entry-point and failure oracles, setup, coverage, sensitivity and release receipt retained. Historical file names, CPython 3.15 and editable/package-target pinning recipes replaced. |
| [GitHub plan](github-release-plan.md) | S1/S2/S2b safety and static checks, S3 migration/content forms, S4 inventory, S5 doc ownership, S7/S8 version-before-build and independent proof retained. S6 security and quality checks apply locally; protected CI changes require separate approval. Public tag/release, packaging publication and external About/provenance tasks are for an eventual public release only. R2 batches and the pilot are part of local acceptance. `login` exists; verify it. Keep the historical `jira2markdown` study and its qualified negative results; do not replace working conversion unless an in-scope defect and a tested better option justify it. |
| [Decisions](decisions.md) | Preserve D-1–D-6 error-detail/commit/diff contracts, D-7–D-13 WADL provenance, sanitization, manual precedence and existing parser, D-14–D-16 privileged scope and side effects, D-17 local wheel testing and R-1–R-7 evidence/simplicity lessons. Dates/counts are historical. |
| [Audit follow-up](audit-follow-up.md), [plan objections](plan-concerns.md), [November 24 handoff](session-handoff-2026-11-24.md) | Preserve audit A–F's boundary oracles and applicability checks, especially fixture/runner slice E. The 12 plan objections and prior review findings are covered by denominator, metadata authority, compatible errors, retry/media/setup controls, frozen target and approval/sensitivity rules. Adjudicate current evidence; do not restore obsolete tests or supposed product defects that were fixture errors. |
| [Handoff](../HANDOFF.md), [plan changelog](../PLANS-CHANGELOG.md), [TODO](../../TODO.md) | Preserve progress evidence, workload/permission limits, authoritative index and exact-resource practices, BBK dispositions, pilot and migration conditions. Keep old scratch/coverage lessons as provenance. Distinguish delivered features from remaining evidence (diff fallback, author comments, compact/forms, generated surfaces). Review optional historical flags such as file output against real workflows; do not silently drop a used path. Writes, Basic/OAuth, Cloud, older deployments and unrelated BBK integrations are outside the agreed target. Local indexing/caches, keyring/profiles and CA/proxy changes remain documented ideas; bring concrete target blockers or new behavior to the owner before implementation. |
| [Historical reports](../../checks/VERIFICATION-RECEIPT.md), [research limitations](../../docs/RESEARCH-COVERAGE.md) | Reuse known scenarios and observations only at their recorded baseline. Confirm version, search, permission and pagination limits again on the actual release artifact. No fresh deployment claims follow from a current source test or older wheel. |

## Next Step

First executor task: document the current generic and typed dispatch matrix
for RO-01/02, identify the intended approved requests and build the synthetic
no-dispatch oracle before changing behavior. Settle the raw Python migration,
semantic exceptions and search budget scope with the owner as needed. Keep
the required, privileged and additive surfaces visible in the evidence.
Obtain approval for material changes and the exact install/pilot targets.

## Review record

Baseline audit commit `28f825f`: CPython 3.14.10, 1,238 passed and two
Windows-only POSIX-permission skips; Ruff, Pyright, lock and registry checks
passed. Full live and installed-wheel acceptance are still pending. The
independent code review found the index completeness regression, which was
fixed and re-reviewed; Phase 1 carries the remaining boundary gaps.

Revision 2 checked the connected dispatch, transport, output and paging paths
and sampled PR/BBK compatibility against source and existing test evidence.
Separate read-only reviews traced repository search and credentials,
packaging and live runners. A fresh plan review challenged the pre-PAT order,
relative provider paths, effective Windows permissions, BBK request bounds and
positive CQL fixtures; those are now explicit gates in Phases 2–4.
This is source and plan evidence, separate from runtime acceptance.
The deployment versions, index results, permission set, external BBK
installation, host launch policies and local wheel remain unverified on this
candidate. The audit did not exercise every registered route or plugin.
