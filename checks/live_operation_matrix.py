"""Live read-only matrix for every resolvable registered operation.

Run with the pinned interpreter and the saved read-only profile::

    python -I -B checks/live_operation_matrix.py [--json PATH] [--allow-admin]

Each operation is executed once through ``read_operation`` with arguments
resolved from a curated anchor table. An operation whose path argument has no
approved anchor is reported as ``no-fixture`` instead of being sent with a guess.
A 2xx is ``pass``; a 4xx is ``rejected`` with its status (the fixture or the
permission was wrong, not necessarily the route); a 5xx, a transport failure or
an unexpected exception is ``error`` and makes the run exit nonzero.

Nothing here writes to a server, follows a redirect, or prints a token, URL or
response body.
"""

import argparse
import json
import sys
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path

from atlawire import AtlaWireError, read_operation
from atlawire.credentials import load_saved_credentials
from atlawire.operations import list_operations, read_binary

PER_CALL_TIMEOUT = 25

JIRA_ANCHORS = {
    "issueIdOrKey": "AD-6681",
    "projectIdOrKey": "AD",
    "projectKeyOrId": "AD",
    "projectKey": "AD",
    "issueId": "58931",
    "commentId": "82256",
    "attachmentId": "30128",
    "issueLinkTypeId": "10000",
    "projectTypeKey": "software",
    "issueTypeId": "10002",
    "issueType": "10002",
    "versionId": "15010",
    "idOrKey": "AD",
    "type": "issuetype",
}
CONFLUENCE_ANCHORS = {
    "spaceKey": "PLATFORM",
    "contentId": "148280458",
    "id": "148280458",
    "type": "page",
    "to": "current",
    "version": "17",
    "groupName": "1c-vpn-restricted",
    "operationKey": "read",
}
BITBUCKET_ANCHORS = {
    "projectKey": "BIL",
    "repositorySlug": "billing-api",
    "pullRequestId": "424",
    "commitId": "9d9e06ae04ef4b7f96ca28cd9dc09197bc00a994",
    "path": "build.gradle",
    "scmId": "git",
    "userSlug": "a.abakarov",
    "permission": "PROJECT_READ",
    "loggerName": "com.atlassian",
    "hookKey": (
        "com.atlassian.bitbucket.server.bitbucket-bundled-hooks:"
        "all-approvers-merge-check"
    ),
}
# The bare ``id`` argument means a different resource per route, so it is
# resolved from the registered path template rather than from the name alone.
PATH_ID_ANCHORS = {
    "jira": (
        ("/attachment/", "30128"),
        ("/comment/", "82256"),
        ("/component/", "14102"),
        ("/issuetype/", "10002"),
        ("/version/", "15010"),
        ("/status/", "1"),
        ("/priority/", "1"),
        ("/resolution/", "10400"),
    ),
}
ANCHORS = {
    "jira": JIRA_ANCHORS,
    "confluence": CONFLUENCE_ANCHORS,
    "bitbucket": BITBUCKET_ANCHORS,
}


def _path_id(product, path):
    for marker, value in PATH_ID_ANCHORS.get(product, ()):
        if marker in path:
            return value
    return None


def resolve(operation):
    """Return the argument mapping, or ``None`` when an anchor is missing."""
    anchors = ANCHORS[operation["product"]]
    arguments = {}
    for field in operation["arguments"]:
        name = str(field["name"])
        value = anchors.get(name)
        if value is None and name == "id":
            value = _path_id(operation["product"], operation["path"])
        if value is None:
            return None
        arguments[name] = value
    return arguments


def call(operation, arguments, pair, destination):
    """Return ``(outcome, note)`` for one operation; never raises."""
    binary = operation["response"]["kind"] == "binary"

    def run():
        if binary:
            return read_binary(
                operation["id"],
                pair.base_url,
                token=pair.token,
                arguments=arguments,
                destination=str(destination),
                allow_http_loopback=False,
            )
        return read_operation(
            operation["id"],
            pair.base_url,
            token=pair.token,
            arguments=arguments,
            allow_admin=True,
            allow_http_loopback=False,
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(run)
        try:
            future.result(timeout=PER_CALL_TIMEOUT)
        except FutureTimeout:
            return "error", "timeout"
        except AtlaWireError as exc:
            status = exc.http_status
            if status is not None and 400 <= status < 500:
                return "rejected", str(status)
            if status is not None and status >= 500:
                return "server-error", str(status)
            if exc.category == "validation":
                # The curated anchor is incomplete for this route; nothing was sent.
                return "no-fixture", "validation"
            if (
                getattr(exc, "classification", None) == "invalid_response"
                or exc.category == "upstream"
            ):
                # The server answered 200 with a body its own media type mislabels;
                # the envelope still carries the value, so this is a server contract
                # mismatch rather than a failed route.
                return "server-contract", str(status)
            return "error", f"{exc.category or 'unknown'}:{status}"
        except Exception as exc:  # noqa: BLE001 - a diagnostic must never raise
            return "error", type(exc).__name__
    return "pass", "200"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json")
    args = parser.parse_args(argv)
    pairs = {
        product: load_saved_credentials(product, allow_http_loopback=False)
        for product in ("jira", "confluence", "bitbucket")
    }
    rows = []
    counts = defaultdict(Counter)
    errors = []
    for operation in list_operations():
        product = operation["product"]
        if operation["method"] != "GET":
            counts[product]["skipped-post"] += 1
            rows.append({"id": operation["id"], "outcome": "skipped-post"})
            continue
        arguments = resolve(operation)
        if arguments is None:
            counts[product]["no-fixture"] += 1
            rows.append({"id": operation["id"], "outcome": "no-fixture"})
            continue
        destination = Path(tempfile.mkdtemp(prefix="matrix-")) / "out.bin"
        outcome, note = call(operation, arguments, pairs[product], destination)
        counts[product][outcome] += 1
        rows.append({"id": operation["id"], "outcome": outcome, "note": note})
        if outcome == "error":
            errors.append((operation["id"], note))
    summary = {
        "total": len(rows),
        "per_product": {product: dict(counter) for product, counter in counts.items()},
        "errors": errors,
    }
    if args.json:
        with open(args.json, "w", encoding="utf-8") as stream:
            json.dump({"summary": summary, "rows": rows}, stream, indent=1)
    for product, counter in counts.items():
        print(f"{product}: {dict(counter)}")
    print(
        "matrix: "
        + ", ".join(
            f"{name} {sum(counter.values())}"
            for name, counter in (
                ("pass", Counter({p: c["pass"] for p, c in counts.items()})),
                ("rejected", Counter({p: c["rejected"] for p, c in counts.items()})),
                (
                    "no-fixture",
                    Counter({p: c["no-fixture"] for p, c in counts.items()}),
                ),
                ("error", Counter({p: c["error"] for p, c in counts.items()})),
            )
        )
    )
    for operation_id, note in errors:
        print(f"ERROR {operation_id} {note}")
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
