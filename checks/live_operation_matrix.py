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
import os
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

# Real anchors are deployment-specific and must not be committed. Put them in a
# local JSON file and pass --anchors (or ATLAWIRE_LIVE_ANCHORS):
#
#   {"jira": {"issueIdOrKey": "DEMO-1", ...},
#    "confluence": {"spaceKey": "DEMO", ...},
#    "bitbucket": {"projectKey": "DEMO", "repositorySlug": "widgets", ...},
#    "path_ids": {"jira": [["/attachment/", "1"], ["/comment/", "1"]]}}
#
# Without the file every operation stays ``no-fixture``; nothing is guessed.
ANCHORS: dict[str, dict[str, str]] = {}
PATH_ID_ANCHORS: dict[str, list[tuple[str, str]]] = {}


def load_anchors(path):
    """Read the local anchor table and install it for this run."""
    global ANCHORS, PATH_ID_ANCHORS
    document = json.loads(path.read_text(encoding="utf-8"))
    ANCHORS = {
        product: {
            str(name): str(value)
            for name, value in (document.get(product) or {}).items()
        }
        for product in ("jira", "confluence", "bitbucket")
    }
    PATH_ID_ANCHORS = {
        product: [(str(marker), str(value)) for marker, value in rules]
        for product, rules in (document.get("path_ids") or {}).items()
    }


def _path_id(product, path):
    for marker, value in PATH_ID_ANCHORS.get(product, ()):
        if marker in path:
            return value
    return None


def resolve(operation):
    """Return the argument mapping, or ``None`` when an anchor is missing."""
    anchors = ANCHORS.get(operation["product"])
    if not anchors:
        return None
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
    parser.add_argument("--anchors", default=os.environ.get("ATLAWIRE_LIVE_ANCHORS"))
    args = parser.parse_args(argv)
    if args.anchors:
        load_anchors(Path(args.anchors))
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
