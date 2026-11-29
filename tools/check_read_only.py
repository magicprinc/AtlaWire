"""Statically audit the declared registry for operations that could change state.

The registry is the promise that an agent can explore without harming anything.
This audit reads declarations only: it is not proof of what a server does, which
can include plugin or macro code the client cannot observe. A GET is not proof of
a read - Jira documents `GET /issue/{key}/subtask/move`, which changes state - so
every declared operation is checked twice:

1. **Method.** Only GET, plus three audited semantic POSTs whose body carries a
   query document rather than a change. Each POST is pinned to the operation's
   product, method and declared route: the same ID on another route, under
   another product or with another method is an unaudited operation.
2. **Documented purpose.** The first word of the documentation states what the
   call does. `Returns`, `Get`, `Retrieves`, `Searches` are reads; `Delete`,
   `Move`, `Create`, `Update` are not. Reading only the opener avoids flagging
   nouns later in a sentence ("links", "grants", "transitions").

Anything that fails must be removed from the registry or added to one of the two
tables below with a reason and, for a POST, its exact identity, so the exception
is auditable rather than remembered.

    python -B tools/check_read_only.py
"""

import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import wadl_surface as wadl

from atlawire import operations


@dataclass(frozen=True, slots=True)
class _AuditedPost:
    """One approved POST and the exact declared identity it is approved for."""

    product: str
    method: str
    path: str
    reason: str


# The only non-GET methods allowed, each with the reason it cannot change state.
# An ID alone is not an approval: the product, method and route are part of it.
AUDITED_POSTS = {
    "confluence.content.convert": _AuditedPost(
        product="confluence",
        method="POST",
        path="/rest/api/contentbody/convert/{to}",
        reason=(
            "content-body conversion; rendered macros may execute plugin code "
            "whose effects are outside this audit"
        ),
    ),
    "jira.search.post": _AuditedPost(
        product="jira",
        method="POST",
        path="/rest/api/2/search",
        reason="JQL search carried in a body; writes nothing",
    ),
    "jira.worklog.list": _AuditedPost(
        product="jira",
        method="POST",
        path="/rest/api/2/worklog/list",
        reason="worklogs for a set of issues; writes nothing",
    ),
}

# Imperative openers that state a change as the purpose of the call.
MUTATING_OPENER = re.compile(
    r"^(delete|deletes|remove|removes|create|creates|add|adds|update|updates|"
    r"set|sets|change|changes|move|moves|edit|edits|grant|grants|revoke|revokes|"
    r"assign|assigns|unassign|transition|transitions|attach|attaches|detach|"
    r"link|links|unlink|unlinks|merge|merges|decline|declines|approve|approves|"
    r"reopen|reopens|archive|archives|restore|restores|purge|purges|upload|"
    r"uploads|replace|replaces|rename|renames|copy|copies|enable|enables|"
    r"disable|disables|activate|activates|deactivate|reindex|reindexes|"
    r"reset|resets|invalidate|regenerate|trigger|triggers|publish|publishes|"
    r"migrate|migrates|execute|executes|run|runs)\b",
    re.IGNORECASE,
)

# A route whose own documentation is absent cannot be judged by its prose, so
# the path segments carry the signal: the shapes that change state almost always
# name the change (`.../subtask/move`, `.../transition`). Only this fallback uses
# them, because many documented reads legitimately contain such a word.
MUTATING_SEGMENTS = frozenset(
    {
        "move",
        "transition",
        "delete",
        "create",
        "update",
        "assign",
        "grant",
        "revoke",
        "attach",
        "upload",
        "merge",
        "decline",
        "approve",
        "reopen",
        "reindex",
        "restore",
        "purge",
        "rename",
        "enable",
        "disable",
        "deactivate",
        "activate",
        "reset",
    }
)

# Query parameters whose documented effect is a change, never a read.
SIDE_EFFECT_PARAMS = frozenset({"updatehistory"})

# Routes whose documented opener reads as a change but which only return data.
DOCUMENTED_EXCEPTIONS = {
    "bitbucket.projects.projectkey.repos.repositoryslug.pull-requests.pullrequestid.merge": (
        "GET /merge answers whether the pull request can be merged; it does not merge"
    ),
    "jira.reindex": "GET /reindex returns the reindex status; it starts nothing",
    "jira.reindex.progress": "returns reindex progress",
    "jira.reindex.request.bulk": "returns the progress of bulk reindex requests",
    "jira.reindex.request.requestid": "returns the progress of one reindex request",
    "jira.user.anonymization": "GET validates the anonymization; the POST performs it",
    "jira.user.anonymization.rerun": (
        "GET validates the anonymization re-run; the POST performs it"
    ),
    "jira.worklog.deleted": "returns ids of worklogs deleted since a time",
    "jira.worklog.updated": "returns ids of worklogs updated since a time",
    "confluence.user.watch.content.contentid": (
        "GET /watch/... reports whether the user watches the content"
    ),
    "confluence.user.watch.space.spacekey": (
        "reports whether the user watches the space"
    ),
    "bitbucket.repository.archive": "streams a repository archive; writes nothing",
    "bitbucket.projects.projectkey.repos.repositoryslug.pull-requests.pullrequestid": (
        "the prose mentions a possible state of the pull request being read"
    ),
}


def _first_word(doc: str) -> str:
    cleaned = doc.strip().lstrip("_*`# ")
    match = re.match(r"^[A-Za-z]+", cleaned)
    return match.group(0) if match else ""


def _documented_methods() -> dict[tuple[str, str, str], str]:
    docs: dict[tuple[str, str, str], str] = {}
    for product in wadl.PRODUCTS:
        _, methods = wadl.load(product)
        for method in methods:
            if method.verb == "GET":
                docs[(product, method.verb, wadl.normalize(method.route))] = method.doc
    return docs


def audit(described: list[dict[str, object]] | None = None) -> list[str]:
    """Return one line per declared operation that statically is not a read.

    ``described`` defaults to the live registry and exists so a test can feed a
    single synthetic operation without touching the registry.
    """
    problems: list[str] = []
    docs = _documented_methods()
    for entry in operations.list_operations() if described is None else described:
        operation_id = str(entry["id"])
        method = str(entry["method"])
        approved = AUDITED_POSTS.get(operation_id)
        if approved is not None:
            declared = (
                str(entry.get("product", "")),
                method,
                str(entry.get("path", "")),
            )
            if declared != (approved.product, approved.method, approved.path):
                problems.append(
                    f"{operation_id}: approved only as "
                    f"{approved.product} {approved.method} {approved.path}, "
                    f"declared as {' '.join(declared)}"
                )
            continue
        if method == "POST":
            problems.append(f"{operation_id}: POST without an audited reason")
            continue
        if method != "GET":
            problems.append(f"{operation_id}: method {method} is not a read")
            continue
        for field in cast_list(entry.get("query")):
            name = str(field.get("name", ""))
            if name.lower() in SIDE_EFFECT_PARAMS:
                problems.append(
                    f"{operation_id}: offers the side-effect parameter {name}"
                )
        if operation_id in DOCUMENTED_EXCEPTIONS:
            continue
        product = str(entry["product"])
        relative = str(entry["path"]).removeprefix(wadl.REST_PREFIX[product])
        doc = ""
        for variant in wadl.route_variants(relative):
            doc = docs.get((product, "GET", variant), "")
            if doc:
                break
        word = _first_word(doc)
        if word:
            if MUTATING_OPENER.match(word):
                problems.append(f"{operation_id}: documentation opens with '{word}'")
            continue
        named = {
            segment.lower()
            for segment in relative.split("/")
            if segment and not segment.startswith("{")
        }
        hits = sorted(named & MUTATING_SEGMENTS)
        if hits:
            problems.append(
                f"{operation_id}: no documentation, and the path names a change: {hits}"
            )
    return problems


def cast_list(value: object) -> list[dict[str, object]]:
    """Return the query rows of one description, tolerating a foreign shape."""
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def main() -> int:
    described = operations.list_operations()
    methods = Counter(str(item["method"]) for item in described)
    admin = sum(1 for item in described if item["scope"] == "admin")
    problems = audit()

    print(
        f"declared operations: {len(described)} ({admin} admin, {len(described) - admin} read)"
    )
    print(f"methods: {dict(sorted(methods.items()))}")
    print(
        f"non-GET operations: {len(AUDITED_POSTS)} configured POST exceptions, {len(methods) - 1} method kind(s)"
    )
    for operation_id, approved in sorted(AUDITED_POSTS.items()):
        print(f"   POST {operation_id}: {approved.reason}")
    if problems:
        print(f"\nstatic read-only registry audit findings: {len(problems)}")
        for line in problems:
            print(f"   {line}")
        return 1
    print("\nRESULT: static read-only registry audit passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
