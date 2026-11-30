"""Offline contract matrix for every registered read in the installed wheel.

Run with the pinned interpreter and no credentials::

    python -I -B checks/operation_matrix.py [--json PATH]

For each registered operation the matrix checks the descriptor invariants, that
the declared path arguments are exactly the placeholders in the route, that the
route renders to one origin-relative path without an embedded query, and that the
CLI refuses malformed and incomplete ``--params`` with one bounded JSON envelope
and exit 2 before any request. It sends no HTTP request and reads no credential
file; the CLI checks run in-process through ``CliRunner``.
"""

import argparse
import json
import re
import sys
from pathlib import Path

from click.testing import CliRunner

from atlawire import describe_operation, list_operations
from atlawire.cli import cli

_PLACEHOLDER = re.compile(r"\{(?P<name>[A-Za-z0-9_]+)(?::(?P<pattern>[^}]*))?\}")
_ID = re.compile(r"^[a-z0-9]+(\.[a-z0-9-]+)+$")
_KINDS = {"json", "object", "array", "binary"}
_POST_ALLOWED = {"confluence.content.convert", "jira.search.post", "jira.worklog.list"}


def _render(path, arguments):
    rendered = path
    for argument in arguments:
        name = argument["name"]
        value = "grp/leaf" if argument["allow_slash"] else "synthetic1"
        for placeholder in _PLACEHOLDER.finditer(path):
            if placeholder.group("name") == name:
                rendered = rendered.replace(placeholder.group(0), value)
    return rendered


def check_operation(operation):
    """Return the list of violated invariants for one operation."""
    problems = []
    if not _ID.match(operation["id"]):
        problems.append("id is not a dotted lowercase identifier")
    if operation["product"] not in {"jira", "confluence", "bitbucket"}:
        problems.append("unknown product")
    if operation["scope"] not in {"read", "admin"}:
        problems.append("unknown scope")
    if operation["method"] not in {"GET", "POST"}:
        problems.append("unknown method")
    if operation["scope"] == "admin" and operation["method"] != "GET":
        problems.append("admin operation is not a GET")
    if operation["method"] == "POST" and operation["id"] not in _POST_ALLOWED:
        problems.append("unexpected semantic POST")
    if operation["response"]["kind"] not in _KINDS:
        problems.append("unknown response kind")
    if operation["response"]["kind"] == "binary" and operation["method"] != "GET":
        problems.append("binary response is not a GET")
    path = operation["path"]
    if not path.startswith("/rest/"):
        problems.append("path is not an origin-relative /rest/ route")
    if any(token in path for token in ("://", "\\", " ", "?", "#")):
        problems.append("path carries a scheme, separator or query")
    placeholders = [match.group("name") for match in _PLACEHOLDER.finditer(path)]
    names = [argument["name"] for argument in operation["arguments"]]
    if sorted(placeholders) != sorted(names):
        problems.append("placeholders and declared arguments differ")
    if len(set(placeholders)) != len(placeholders):
        problems.append("duplicate placeholder")
    described = describe_operation(operation["id"])
    if set(operation) - set(described):
        problems.append("describe payload omits a listed field")
    if any(described[key] != value for key, value in operation.items()):
        problems.append("list and describe payloads differ")
    if not described.get("command") or not isinstance(described.get("example"), dict):
        problems.append("describe payload lacks the command or example")
    rendered = _render(path, operation["arguments"])
    if "{" in rendered or "}" in rendered:
        problems.append("route still holds an unrendered placeholder")
    if "//" in rendered or rendered.startswith("/ ") or not rendered.startswith("/"):
        problems.append("rendered route is malformed")
    return problems


def check_cli(operation):
    """Assert bounded refusals for malformed and incomplete arguments."""
    problems = []
    runner = CliRunner()
    malformed = runner.invoke(cli, ["read", operation["id"], "--params", "{"])
    envelope = _envelope(malformed.output)
    if malformed.exit_code != 2 or envelope is None or envelope.get("ok") is not False:
        problems.append(
            f"malformed --params was not refused with exit 2 ({malformed.exit_code})"
        )
    if "Traceback" in malformed.output:
        problems.append("malformed --params printed a traceback")
    if operation["arguments"]:
        missing = runner.invoke(cli, ["read", operation["id"], "--params", "{}"])
        envelope = _envelope(missing.output)
        if (
            missing.exit_code != 2
            or envelope is None
            or envelope.get("ok") is not False
        ):
            problems.append(
                f"missing arguments were not refused with exit 2 ({missing.exit_code})"
            )
        elif envelope["error"].get("code") != "validation_error":
            problems.append("missing arguments did not report validation_error")
        else:
            for argument in operation["arguments"]:
                if argument["name"] not in envelope["error"].get("message", ""):
                    problems.append(f"refusal does not name {argument['name']}")
                    break
    return problems


def _envelope(output):
    for line in reversed(output.strip().splitlines()):
        try:
            document = json.loads(line)
        except ValueError:
            continue
        if isinstance(document, dict):
            return document
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    operations = list_operations()
    failures = {}
    for operation in operations:
        problems = check_operation(operation) + check_cli(operation)
        if problems:
            failures[operation["id"]] = problems
    summary = {
        "operations": len(operations),
        "checked": len(operations),
        "failed": len(failures),
        "products": {
            product: sum(1 for item in operations if item["product"] == product)
            for product in ("jira", "confluence", "bitbucket")
        },
        "failures": failures,
    }
    if args.json:
        args.json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(
        f"matrix: {summary['operations']} operations, "
        f"{summary['failed']} failed, "
        f"jira {summary['products']['jira']}, "
        f"confluence {summary['products']['confluence']}, "
        f"bitbucket {summary['products']['bitbucket']}"
    )
    for operation_id, problems in failures.items():
        print(f"FAIL {operation_id}: {'; '.join(problems)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
