"""Run one independently reviewed registered-read case from a local bundle."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit
from zipfile import ZipFile

_OS_ENV = {
    "appdata",
    "home",
    "homedrive",
    "homepath",
    "localappdata",
    "path",
    "systemdrive",
    "systemroot",
    "temp",
    "tmp",
    "userprofile",
    "windir",
}
_READ_FLAGS = {"--params", "--query", "--body", "--out", "--max-bytes"}


class PreflightError(ValueError):
    """The frozen approval or its inputs did not match this run."""


def _require(condition):
    if not condition:
        raise PreflightError


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _verified_bytes(path, expected):
    data = path.read_bytes()
    _require(_sha(data) == expected)
    return data


def _load_approval(bundle, case_id, approval_path, approval_sha256):
    approval = json.loads(_verified_bytes(approval_path, approval_sha256))
    _require(
        approval["verdict"] == "approved"
        and bool(approval["reviewer"])
        and isinstance(approval["approved_cases"], list)
        and case_id in approval["approved_cases"]
    )
    _verified_bytes(Path(__file__), approval["runner_sha256"])
    receipt = json.loads(
        _verified_bytes(bundle / "preflight-pending.json", approval["receipt_sha256"])
    )
    sheet = _verified_bytes(bundle / "live-cases-pending.jsonl", receipt["case_sheet"])
    matches = [
        row for row in map(json.loads, sheet.splitlines()) if row["id"] == case_id
    ]
    _require(len(matches) == 1)
    (case,) = matches
    _require(
        case["state"] == "awaiting_review"
        and case["interface"] in {"cli", "python"}
        and Path(case["cwd"]).resolve() == bundle
        and Path.cwd().resolve() == bundle
    )
    return receipt, case


def installed_fingerprint(site_packages):
    """Bind every installed file, including bytecode a ``-B`` child can load.

    ``-B`` stops Python from writing caches but not from loading an existing
    one, and a matching timestamp header is enough for it to win. Caches are
    therefore part of the manifest; create them before the preflight is bound
    and keep ``PYTHONDONTWRITEBYTECODE=1`` for every child.
    """
    _require(site_packages.is_dir())
    digest = hashlib.sha256()
    for path in sorted(site_packages.rglob("*")):
        _require(not path.is_symlink() and not path.is_junction())
        if path.is_file():
            digest.update(path.relative_to(site_packages).as_posix().encode("utf-8"))
            digest.update(b"\0")
            with path.open("rb") as stream:
                digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def _verify_installation(bundle, receipt):
    cli = bundle / "installed/Scripts/atlawire.exe"
    python = cli.with_name("python.exe")
    _require(
        Path(sys.executable).resolve() == python.resolve()
        and sys.flags.isolated
        and sys.flags.no_site
        and sys.flags.dont_write_bytecode
    )
    _verified_bytes(cli, receipt["cli_sha256"])
    _verified_bytes(python, receipt["python_sha256"])
    _verified_bytes(bundle / "runtime.txt", receipt["runtime_lock"])
    (wheel,) = (bundle / "dist").glob("atlawire-*.whl")
    _verified_bytes(wheel, receipt["wheel"])
    installed = bundle / "installed"
    cfg = installed / "pyvenv.cfg"
    _verified_bytes(cfg, receipt["venv_configuration"])
    site_packages = installed / "Lib/site-packages"
    _require(site_packages.resolve() == site_packages)
    _require(installed_fingerprint(site_packages) == receipt["installed_fingerprint"])
    with ZipFile(wheel) as archive:
        files = [entry for entry in archive.namelist() if entry.startswith("atlawire/")]
        _require(bool(files))
        for entry in files:
            _require((site_packages / entry).read_bytes() == archive.read(entry))
    sys.path.insert(0, str(site_packages))
    return cli, python


def _command(case, cli, python, bundle, product_base):
    from atlawire import describe_operation

    described = describe_operation(case["operation"])
    method = described["method"]
    _require(
        described["product"] == case["product"]
        and described["scope"] == "read"
        and (method == "GET" or case["operation"] == "jira.search.post")
        and case["expected"]["status"] == 200
        and case["expected"]["kind"] == described["response"]["kind"]
    )
    call = case["call"]
    binary = described["response"]["kind"] == "binary"
    compatibility = case["operation"] == "jira.attachment.content"
    cap = (
        3
        if compatibility
        or (case["interface"] == "cli" and method == "GET" and not binary)
        else 1
    )
    _require(case["request_cap"] == cap and 1 <= case["timeout_s"] <= 120)
    if case["interface"] == "python":
        # The in-process reader cannot interrupt a blocking 30 s transport read;
        # the documented outer supervisor enforces the row's wall time.
        _require(case["timeout_s"] >= 30)
    if case["interface"] == "cli":
        flags = call[3::2]
        _require(
            Path(case["launcher"]) == cli
            and call[:3] == [str(cli), "read", case["operation"]]
            and len(call[3:]) % 2 == 0
            and len(flags) == len(set(flags))
            and set(flags) <= _READ_FLAGS
        )
        options = dict(zip(flags, call[4::2], strict=True))
        arguments = json.loads(options["--params"])
        query = json.loads(options.get("--query", "null"))
        body = json.loads(options.get("--body", "null"))
        destination = options.get("--out")
    else:
        options = call["kwargs"]
        _require(
            Path(case["launcher"]) == python
            and options["operation_id"] == case["operation"]
            and set(options)
            <= {
                "operation_id",
                "arguments",
                "query",
                "body",
                "destination",
                "max_bytes",
            }
        )
        arguments = options["arguments"]
        query, body = options.get("query"), options.get("body")
        destination = options.get("destination")
    _require(_same_value(case["wire"], _wire(described, arguments, query, body)))
    primary_status = 404 if compatibility else 200
    steps = [
        {**_context_relative(case["wire"], product_base), "status": primary_status}
    ]
    if compatibility:
        # The fallback is a second approved HTTP request; a case that omits its
        # expected path cannot prove which file the server advertised.
        _require("fallback_wire" in case)
        fallback = case["fallback_wire"]
        attachment_id = arguments.get("id")
        _require(
            isinstance(attachment_id, str)
            and isinstance(fallback, dict)
            and set(fallback) == {"method", "path", "query", "body"}
            and fallback["method"] == "GET"
            and fallback["query"] == {}
            and fallback["body"] is None
            and isinstance(fallback["path"], str)
            and fallback["path"].startswith(f"/secure/attachment/{attachment_id}/")
            and "/"
            not in fallback["path"][len(f"/secure/attachment/{attachment_id}/") :]
        )
        steps.append(
            {
                **_context_relative(
                    {
                        "method": "GET",
                        "path": f"/rest/api/2/attachment/{attachment_id}",
                        "query": None,
                        "body": None,
                    },
                    product_base,
                ),
                "status": 200,
            }
        )
        steps.append({**_context_relative(fallback, product_base), "status": 200})
    else:
        _require("fallback_wire" not in case)
    if binary:
        _require(isinstance(destination, str))
        _require(Path(destination).resolve().parent == bundle / "outputs")
    else:
        _require(destination is None)
    return call, destination, steps, _origin(urlsplit(product_base))


def _context_relative(step, product_base):
    """Prefix one product-relative step with the saved deployment context.

    ``requests`` receives absolute URLs in the runner's recording hook, while
    the frozen sheet stores product-relative routes. A saved context such as
    ``/jira`` must therefore be added before comparison; the empty context
    leaves the step unchanged.
    """
    context = urlsplit(product_base).path.rstrip("/")
    path = step["path"]
    _require(path.startswith(("/rest/", "/secure/attachment/")))
    return {**step, "path": f"{context}{path}" if context else path}


def _wire(described, arguments, query, body):
    _require(isinstance(arguments, dict))
    fields = described["arguments"]
    _require(set(arguments) == {field["name"] for field in fields})
    path = described["path"]
    for field in fields:
        name = field["name"]
        if field["allow_slash"]:
            path = path.replace("{" + name + ":.*}", quote(arguments[name], safe="/"))
        else:
            path = path.replace("{" + name + "}", quote(arguments[name], safe=""))
    return {"path": path, "method": described["method"], "query": query, "body": body}


def _run(case, call, destination, pair, env):
    if case["interface"] == "cli":
        result = subprocess.run(
            call,
            cwd=case["cwd"],
            env=env,
            check=False,
            capture_output=True,
            timeout=case["timeout_s"],
            stdin=subprocess.DEVNULL,
        )
        if result.returncode != 0:
            return result.returncode, None, None
        document = json.loads(result.stdout)
        if document.get("ok") is not True:
            return result.returncode, None, None
        return result.returncode, document["data"], None
    import requests

    from atlawire import read_operation
    from atlawire.operations import read_binary

    kwargs = dict(call["kwargs"])
    operation_id = kwargs.pop("operation_id")
    reader = read_binary if destination is not None else read_operation
    recorded = []
    original = requests.Session.send

    def recording_send(session, request, **options):
        response = original(session, request, **options)
        recorded.append((*_request_fingerprint(request), response.status_code))
        return response

    requests.Session.send = recording_send
    try:
        payload = reader(operation_id, pair.base_url, token=pair.token, **kwargs)
    finally:
        requests.Session.send = original
    return 0, payload, recorded


def _request_fingerprint(request):
    """Fingerprint a prepared request: effective URL, query and body.

    Recording ``Session.request`` arguments can miss a query embedded in the
    URL or a body passed as ``json=``; the prepared request is the wire target.
    """
    from urllib.parse import parse_qs, urlsplit

    parts = urlsplit(request.url)
    values = parse_qs(parts.query, keep_blank_values=True)
    query = {key: item[0] if len(item) == 1 else item for key, item in values.items()}
    body = request.body
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8", "replace")
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except ValueError:
            body = "<unparsed>"
    return (
        request.method.upper(),
        _origin(parts),
        parts.path,
        query,
        body,
    )


def _origin(parts):
    default = 443 if parts.scheme == "https" else 80
    return (parts.scheme, (parts.hostname or "").lower(), parts.port or default)


def _wire_matches(expected, recorded, origin):
    """True only for the exact approved origin/method/path/query/body sequence."""
    if len(expected) != len(recorded):
        return False
    for step, (method, actual_origin, path, query, body, status) in zip(
        expected, recorded, strict=True
    ):
        step_query = {
            str(key): str(value) for key, value in (step["query"] or {}).items()
        }
        if (
            actual_origin != origin
            or method != step["method"]
            or path != step["path"]
            or query != step_query
            or status != step.get("status", 200)
        ):
            return False
        if not _same_value(body, step["body"]):
            return False
    return True


def _observed(case, payload, destination):
    if not isinstance(payload, dict):
        return {}
    expected = case["expected"]
    observed = {}
    for key in ("key", "id", "state", "total", "start", "startAt", "sha256"):
        if key in expected:
            observed[key] = payload.get(key)
    if "size" in expected:
        observed["size"] = payload.get("bytes")
        if payload.get("path") == destination:
            file = Path(destination)
            observed["output_sha256"] = _sha(file.read_bytes())
    if "keys" in expected:
        observed["keys"] = [row.get("key") for row in payload.get("issues", [])]
    if "status_ids" in expected:
        observed["status_ids"] = [
            row.get("fields", {}).get("status", {}).get("id")
            for row in payload.get("issues", [])
        ]
    if "ids" in expected:
        rows = payload.get("results", payload.get("comments", []))
        observed["ids"] = [row.get("id") for row in rows]
    if "next_present" in expected:
        observed["next_present"] = bool(payload.get("_links", {}).get("next"))
    if "version" in expected:
        observed["version"] = payload.get("version", {}).get("number")
        observed["space"] = payload.get("space", {}).get("key")
    if "status_id" in expected:
        observed["status_id"] = payload.get("fields", {}).get("status", {}).get("id")
    if "identities" in expected:
        values = payload.get("values")
        if isinstance(values, list):
            observed["identities"] = [
                row.get("id")
                if case["operation"].endswith("commits")
                else row.get("path", {}).get("toString")
                for row in values
            ]
        if "isLastPage" in payload:
            observed["last"] = payload["isLastPage"]
        if "nextPageStart" in payload:
            observed["next"] = payload["nextPageStart"]
    if "output_sha256" in observed:
        expected = {**expected, "output_sha256": expected["sha256"]}
    projected = {
        key: expected[key] if _same_value(value, expected[key]) else "<mismatch>"
        for key, value in observed.items()
        if key in expected
    }
    return projected, _projection_complete(expected, projected)


def _projection_complete(expected, projected):
    """True only when every frozen field was observed and matched.

    A binary row needs both the receipt digest and the digest of the published
    file; correct bytes cannot mask a receipt that omits or misreports SHA-256.
    """
    for key, wanted in expected.items():
        if key in {"status", "kind"}:
            continue
        if key == "sha256" and "size" in expected:
            if (
                "sha256" not in projected
                or "output_sha256" not in projected
                or projected["sha256"] != wanted
                or projected["output_sha256"] != wanted
            ):
                return False
            continue
        if key not in projected or projected[key] != wanted:
            return False
    return True


def _same_value(value, expected):
    if type(value) is not type(expected):
        return False
    if isinstance(expected, list):
        return len(value) == len(expected) and all(
            _same_value(actual, wanted)
            for actual, wanted in zip(value, expected, strict=True)
        )
    if isinstance(expected, dict):
        return set(value) == set(expected) and all(
            _same_value(value[key], expected[key]) for key in expected
        )
    return value == expected


def _saved_target(case, receipt):
    from atlawire.credentials import credentials_path, load_saved_credentials

    profile = credentials_path().resolve()
    _require(_sha(str(profile).encode()) == receipt["saved_profile_path_fingerprint"])
    pair = load_saved_credentials(case["product"], allow_http_loopback=False)
    _require(
        _sha(pair.base_url.encode()) == receipt["target_fingerprints"][case["product"]]
    )
    return pair, profile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument("--approval", type=Path, required=True)
    parser.add_argument("--approval-sha256", required=True)
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    try:
        receipt, case = _load_approval(
            bundle, args.case, args.approval, args.approval_sha256
        )
        cli, python = _verify_installation(bundle, receipt)
        pair, profile = _saved_target(case, receipt)
        call, destination, expected_wire, origin = _command(
            case, cli, python, bundle, pair.base_url
        )
    except Exception:  # noqa: BLE001 -- no unverified input enters diagnostics
        print("live-case: blocked (preflight mismatch)", file=sys.stderr)
        return 2
    env = {name: value for name, value in os.environ.items() if name.lower() in _OS_ENV}
    env.update(
        BBK_CREDENTIALS=str(profile), PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1"
    )
    start = datetime.now(UTC).isoformat()
    execution = "error"
    exit_code = None
    observed = {}
    recorded = None
    try:
        exit_code, payload, recorded = _run(case, call, destination, pair, env)
        if payload is not None:
            observed, complete = _observed(case, payload, destination)
            execution = "completed" if complete else "mismatch"
    except subprocess.TimeoutExpired:
        execution = "timeout"
    except Exception:  # noqa: BLE001 -- upstream exception text stays out of the receipt
        execution = "error"
    wire_match = None
    if recorded is not None:
        wire_match = _wire_matches(expected_wire, recorded, origin)
        if not wire_match and execution == "completed":
            execution = "wire_mismatch"
    print(
        json.dumps(
            {
                "case": case["id"],
                "start": start,
                "end": datetime.now(UTC).isoformat(),
                "wheel": receipt["wheel"],
                "sheet": receipt["case_sheet"],
                "launcher": case["launcher"],
                "cwd": case["cwd"],
                "interface": case["interface"],
                "request_cap": case["request_cap"],
                "wire_observed": recorded is not None,
                "wire_match": wire_match,
                "wire_requests": None if recorded is None else len(recorded),
                "observed": observed,
                "exit": exit_code,
                "execution": execution,
            }
        )
    )
    return 0 if execution == "completed" else 1


if __name__ == "__main__":
    sys.exit(main())
