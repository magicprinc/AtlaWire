"""Offline contracts for the JSON shapes consumed by the opt-in live checks.

``jql --json`` always prints ``{"rows", "truncated", "total"}``; ``cql --json``
prints a bare row array when complete and adds ``next`` to the envelope when
capped; ``issue-comments`` prints a bare array unless a limit cuts the thread.
BBK's one-shot commands still print bare arrays. These cases pin those shapes
and include one real CliRunner/loopback run, so a parser change is checked
against the CLI and not only against a hand-built approximation.
"""

import importlib.util
import io
import json
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest
import requests
from click.testing import CliRunner
from test_spec_transport_safety import server as transport_server

from atlawire.cli import cli

server = transport_server
_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # A dataclass resolves its own module while the class body executes, so the
    # module must already be registered before exec_module runs.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_LIVE = _load("live_read_only_checks", _ROOT / "checks" / "live_read_only.py")
_PARITY = _load("bbk_live_parity_checks", _ROOT / "checks" / "test_bbk_live_parity.py")
_SEMANTIC = _load("semantic_live_checks", _ROOT / "checks" / "e2e_semantic_live.py")
_FROZEN = _load("frozen_live_case", _ROOT / "checks" / "run_frozen_live_case.py")
_SUPERVISOR = _load("python_case_supervisor", _ROOT / "checks" / "run_python_case.py")
_ACCEPT = _load("acceptance_batch", _ROOT / "checks" / "run_acceptance.py")

JQL_ARRAY = [{"key": "DEMO-1"}, {"key": "DEMO-2"}]
JQL_ENVELOPE = {"rows": JQL_ARRAY, "truncated": False, "total": 2}
CQL_ROWS = [
    {"id": "123", "space": "DEMO", "type": "page", "title": "One", "url": "u/123"},
    {"id": "456", "space": "DEMO", "type": "page", "title": "Two", "url": "u/456"},
]
CQL_ENVELOPE = {
    "rows": CQL_ROWS[:1],
    "truncated": True,
    "total": 5,
    "next": "/rest/api/search?start=1",
}
COMMENTS = [
    {"id": "9001", "author": "ada", "created": None, "updated": None, "body": "hi"}
]
COMMENTS_ENVELOPE = {"rows": COMMENTS, "truncated": True, "total": 60}


def _raw(value: object) -> bytes:
    return json.dumps(value).encode("utf-8")


def test_case_sheet_and_runner_are_bound_to_the_review(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    case = {
        "id": "case-one",
        "state": "awaiting_review",
        "interface": "cli",
        "cwd": str(tmp_path),
    }
    sheet = tmp_path / "live-cases-pending.jsonl"
    sheet.write_bytes(_raw(case))
    receipt = {"case_sheet": sha256(sheet.read_bytes()).hexdigest()}
    (tmp_path / "preflight-pending.json").write_bytes(_raw(receipt))
    approval = tmp_path / "review.json"
    runner_sha = sha256(Path(_FROZEN.__file__).read_bytes()).hexdigest()
    approval.write_bytes(
        _raw(
            {
                "verdict": "approved",
                "reviewer": "synthetic-reviewer",
                "approved_cases": ["case-one"],
                "runner_sha256": runner_sha,
                "receipt_sha256": sha256(_raw(receipt)).hexdigest(),
            }
        )
    )
    approved_sha = sha256(approval.read_bytes()).hexdigest()
    assert _FROZEN._load_approval(tmp_path, "case-one", approval, approved_sha) == (
        receipt,
        case,
    )
    sheet.write_bytes(_raw({**case, "query": {"start": 2}}))

    with pytest.raises(_FROZEN.PreflightError):
        _FROZEN._load_approval(tmp_path, "case-one", approval, approved_sha)


def test_missing_approval_blocks_before_credentials_or_child(
    monkeypatch, tmp_path, capsys
):
    def forbidden(*args, **kwargs):
        pytest.fail("The unapproved runner reached credentials or a child")

    monkeypatch.setattr(_FROZEN, "_saved_target", forbidden)
    monkeypatch.setattr(_FROZEN.subprocess, "run", forbidden)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_frozen_live_case.py",
            "--bundle",
            str(tmp_path),
            "--case",
            "case-one",
            "--approval",
            str(tmp_path / "missing.json"),
            "--approval-sha256",
            "0" * 64,
        ],
    )

    assert _FROZEN.main() == 2
    assert capsys.readouterr().err == "live-case: blocked (preflight mismatch)\n"


def test_a_failing_registered_cli_does_not_publish_the_upstream_excerpt(monkeypatch):
    def runner(argv, **settings):
        assert settings["capture_output"] is True
        return subprocess.CompletedProcess(
            argv, 1, _raw({"body": "private-upstream-sentinel"}), b"private-stderr"
        )

    monkeypatch.setattr(_FROZEN.subprocess, "run", runner)

    assert _FROZEN._run(
        {"interface": "cli", "cwd": ".", "timeout_s": 10},
        ["atlawire.exe"],
        None,
        None,
        {},
    ) == (1, None, None)


def test_reviewed_wire_must_match_the_literal_registered_cli(tmp_path):
    launcher = tmp_path / "atlawire.exe"
    case = {
        "operation": "jira.search.post",
        "product": "jira",
        "interface": "cli",
        "launcher": str(launcher),
        "request_cap": 1,
        "timeout_s": 60,
        "expected": {"status": 200, "kind": "object"},
        "call": [
            str(launcher),
            "read",
            "jira.search.post",
            "--params",
            "{}",
            "--body",
            '{"jql":"key = DEMO-1"}',
        ],
        "wire": {
            "path": "/rest/api/2/search",
            "method": "POST",
            "query": None,
            "body": {"jql": "key = DEMO-1"},
        },
    }
    python = launcher.with_name("python.exe")
    base = "https://jira.example.com"
    assert _FROZEN._command(case, launcher, python, tmp_path, base) == (
        case["call"],
        None,
        [{**case["wire"], "status": 200}],
        ("https", "jira.example.com", 443),
    )
    case["wire"]["body"]["jql"] = "key = DEMO-2"

    with pytest.raises(_FROZEN.PreflightError):
        _FROZEN._command(case, launcher, python, tmp_path, base)
    case["wire"] = {**case["wire"], "body": {"jql": "key = DEMO-1", "startAt": False}}
    case["call"] = [*case["call"][:-1], '{"jql":"key = DEMO-1","startAt":0}']
    with pytest.raises(_FROZEN.PreflightError):
        _FROZEN._command(case, launcher, python, tmp_path, base)


def test_installed_fingerprint_changes_with_a_dependency(tmp_path):
    dependency = tmp_path / "dependency.py"
    dependency.write_bytes(b"version = 1")
    fingerprint = _FROZEN.installed_fingerprint(tmp_path)

    dependency.write_bytes(b"version = 2")

    assert _FROZEN.installed_fingerprint(tmp_path) != fingerprint


def test_installed_fingerprint_includes_bytecode_a_child_can_load(tmp_path):
    """``-B`` blocks writing, not loading; an unapproved cache is drift."""
    dependency = tmp_path / "dependency.py"
    dependency.write_bytes(b"version = 1")
    fingerprint = _FROZEN.installed_fingerprint(tmp_path)
    cache = tmp_path / "__pycache__"
    cache.mkdir()
    (cache / "dependency.cpython-314.pyc").write_bytes(b"compiled")

    assert _FROZEN.installed_fingerprint(tmp_path) != fingerprint


def test_a_jira_fallback_case_needs_its_approved_wire(tmp_path):
    launcher = tmp_path / "python.exe"
    case = {
        "operation": "jira.attachment.content",
        "product": "jira",
        "interface": "python",
        "launcher": str(launcher),
        "request_cap": 3,
        "timeout_s": 60,
        "expected": {"status": 200, "kind": "binary"},
        "call": {
            "kwargs": {
                "operation_id": "jira.attachment.content",
                "arguments": {"id": "7"},
                "destination": str(tmp_path / "outputs" / "a.bin"),
                "max_bytes": 1024,
            }
        },
        "wire": {
            "method": "GET",
            "path": "/rest/api/2/attachment/7/content",
            "query": None,
            "body": None,
        },
    }
    base = "https://jira.example.com"
    with pytest.raises(_FROZEN.PreflightError):
        _FROZEN._command(case, launcher, launcher, tmp_path, base)
    case["fallback_wire"] = {
        "method": "GET",
        "path": "/secure/attachment/7/a.txt",
        "query": {},
        "body": None,
    }

    _call, _destination, steps, origin = _FROZEN._command(
        case, launcher, launcher, tmp_path, base
    )

    assert origin == ("https", "jira.example.com", 443)
    assert [step["path"] for step in steps] == [
        "/rest/api/2/attachment/7/content",
        "/rest/api/2/attachment/7",
        "/secure/attachment/7/a.txt",
    ]
    assert [step["status"] for step in steps] == [404, 200, 200]


def test_a_saved_context_is_added_to_the_approved_wire(tmp_path):
    """The saved deployment context prefixes both product-relative routes."""
    launcher = tmp_path / "python.exe"
    case = {
        "operation": "jira.attachment.content",
        "product": "jira",
        "interface": "python",
        "launcher": str(launcher),
        "request_cap": 3,
        "timeout_s": 60,
        "expected": {"status": 200, "kind": "binary"},
        "call": {
            "kwargs": {
                "operation_id": "jira.attachment.content",
                "arguments": {"id": "7"},
                "destination": str(tmp_path / "outputs" / "a.bin"),
                "max_bytes": 1024,
            }
        },
        "wire": {
            "method": "GET",
            "path": "/rest/api/2/attachment/7/content",
            "query": None,
            "body": None,
        },
        "fallback_wire": {
            "method": "GET",
            "path": "/secure/attachment/7/a.txt",
            "query": {},
            "body": None,
        },
    }
    base = "https://jira.example.com/jira"

    _call, _destination, steps, origin = _FROZEN._command(
        case, launcher, launcher, tmp_path, base
    )

    assert [step["path"] for step in steps] == [
        "/jira/rest/api/2/attachment/7/content",
        "/jira/rest/api/2/attachment/7",
        "/jira/secure/attachment/7/a.txt",
    ]
    recorded = [
        ("GET", origin, "/jira/rest/api/2/attachment/7/content", {}, None, 404),
        ("GET", origin, "/jira/rest/api/2/attachment/7", {}, None, 200),
        ("GET", origin, "/jira/secure/attachment/7/a.txt", {}, None, 200),
    ]
    assert _FROZEN._wire_matches(steps, recorded, origin)
    assert not _FROZEN._wire_matches(steps, recorded[:1], origin)
    assert not _FROZEN._wire_matches(
        steps,
        [("GET", ("https", "other.example", 443), *item[2:]) for item in recorded],
        origin,
    )


def test_actual_python_wire_must_match_the_approved_sequence():
    expected = [
        {"method": "GET", "path": "/a", "query": {"start": "1"}, "body": None},
        {"method": "POST", "path": "/b", "query": None, "body": {"jql": "x"}},
    ]
    origin = ("https", "jira.example.com", 443)

    assert _FROZEN._wire_matches(
        expected,
        [
            ("GET", origin, "/a", {"start": "1"}, None, 200),
            ("POST", origin, "/b", {}, {"jql": "x"}, 200),
        ],
        origin,
    )
    assert not _FROZEN._wire_matches(
        expected,
        [
            ("GET", origin, "/a", {"start": "2"}, None, 200),
            ("POST", origin, "/b", {}, {"jql": "x"}, 200),
        ],
        origin,
    )
    assert not _FROZEN._wire_matches(
        expected,
        [
            ("GET", origin, "/a", {"start": "1"}, None, 201),
            ("POST", origin, "/b", {}, {"jql": "x"}, 200),
        ],
        origin,
    )
    assert not _FROZEN._wire_matches(
        expected, [("GET", origin, "/a", {"start": "1"}, None, 200)], origin
    )
    # JSON false and 0 are different wire values even though Python compares
    # them equal; the prepared body must match by type.
    body_case = [
        {"method": "POST", "path": "/b", "query": None, "body": {"startAt": 0}}
    ]
    assert not _FROZEN._wire_matches(
        body_case,
        [("POST", origin, "/b", {}, {"startAt": False}, 200)],
        origin,
    )


def test_unexpected_nested_values_in_successful_payload_are_not_reported():
    case = {"expected": {"keys": ["DEMO-1"], "startAt": 0}}
    malformed = {"issues": [{"key": {"unexpected": "private-sentinel"}}], "startAt": 0}

    projected, complete = _FROZEN._observed(case, malformed, None)

    assert projected == {"keys": "<mismatch>", "startAt": 0}
    assert complete is False


def test_binary_receipt_digest_must_match_even_when_the_file_does(tmp_path):
    """Correct bytes cannot hide a receipt that omits or misreports SHA-256."""
    destination = tmp_path / "attachment.bin"
    destination.write_bytes(b"x")
    expected_digest = sha256(b"x").hexdigest()
    case = {"expected": {"size": 1, "sha256": expected_digest}}
    payload = {"bytes": 1, "sha256": "0" * 64, "path": str(destination)}

    projected, complete = _FROZEN._observed(case, payload, str(destination))

    assert projected["sha256"] == "<mismatch>"
    assert projected["output_sha256"] == expected_digest
    assert complete is False


def test_the_prepared_request_shows_url_query_and_json_body():
    """The recorder sees what requests sends, not what the caller passed."""
    prepared = requests.Request("GET", "https://jira.example.com/a?extra=1").prepare()
    method, origin, path, query, body = _FROZEN._request_fingerprint(prepared)

    assert (method, origin, path, query, body) == (
        "GET",
        ("https", "jira.example.com", 443),
        "/a",
        {"extra": "1"},
        None,
    )
    assert not _FROZEN._wire_matches(
        [{"method": "GET", "path": "/a", "query": None, "body": None}],
        [(method, origin, path, query, body, 200)],
        origin,
    )

    posted = requests.Request(
        "POST", "https://jira.example.com/b", json={"jql": "x"}
    ).prepare()
    assert _FROZEN._request_fingerprint(posted)[4] == {"jql": "x"}


def test_compare_identities_require_the_values_array():
    case = {
        "operation": "bitbucket.repository.compare-changes",
        "expected": {"identities": [], "last": True, "next": None},
    }

    projected, complete = _FROZEN._observed(
        case, {"isLastPage": True, "nextPageStart": None}, None
    )
    assert "identities" not in projected and complete is False

    projected, complete = _FROZEN._observed(
        case, {"values": [], "isLastPage": True, "nextPageStart": None}, None
    )
    assert projected["identities"] == [] and complete is True

    for wrong in ({}, ""):
        projected, complete = _FROZEN._observed(
            case, {"values": wrong, "isLastPage": True, "nextPageStart": None}, None
        )
        assert "identities" not in projected and complete is False


def test_a_python_row_rejects_a_wall_time_the_transport_cannot_honor(tmp_path):
    launcher = tmp_path / "python.exe"
    case = {
        "operation": "jira.issue.issueidorkey",
        "product": "jira",
        "interface": "python",
        "launcher": str(launcher),
        "request_cap": 1,
        "timeout_s": 1,
        "expected": {"status": 200, "kind": "json"},
        "call": {
            "kwargs": {
                "operation_id": "jira.issue.issueidorkey",
                "arguments": {"issueIdOrKey": "DEMO-1"},
            }
        },
        "wire": {
            "method": "GET",
            "path": "/rest/api/2/issue/DEMO-1",
            "query": None,
            "body": None,
        },
    }

    with pytest.raises(_FROZEN.PreflightError):
        _FROZEN._command(case, launcher, launcher, tmp_path, "https://jira.example.com")


def test_the_last_compare_page_requires_an_explicit_next_value():
    case = {
        "operation": "bitbucket.repository.compare-changes",
        "expected": {"identities": ["src/a.py"], "last": True, "next": None},
    }
    without_next = {"values": [{"path": {"toString": "src/a.py"}}], "isLastPage": True}
    explicit_null = {**without_next, "nextPageStart": None}

    projected, complete = _FROZEN._observed(case, without_next, None)
    assert "next" not in projected and complete is False
    projected, complete = _FROZEN._observed(case, explicit_null, None)
    assert projected["next"] is None and complete is True


def test_absent_and_explicit_null_are_distinct():
    case = {"expected": {"next": None}}

    assert _FROZEN._projection_complete(case["expected"], {"next": None}) is True
    assert _FROZEN._projection_complete(case["expected"], {}) is False


def test_a_missing_frozen_field_is_not_a_completed_case():
    case = {"expected": {"keys": ["DEMO-1"], "next": 4}}
    complete_payload = {"issues": [{"key": "DEMO-1"}], "nextPageStart": 4}

    projected, complete = _FROZEN._observed(case, complete_payload, None)

    assert projected["keys"] == ["DEMO-1"]
    assert complete is False  # ``next`` was not projected, so it cannot match


def test_supervisor_discards_a_flushed_success_line_on_timeout():
    """A receipt already on the pipe must not survive alongside the timeout row."""
    command = [
        sys.executable,
        "-c",
        (
            "import time;"
            'print(\'{"case":"x","execution":"completed"}\', flush=True);'
            "time.sleep(5)"
        ),
    ]

    line, code = _SUPERVISOR.supervise(command, "x", 1)

    assert code == 1
    assert line.splitlines() == [
        '{"case": "x", "execution": "timeout", "wire_observed": false}'
    ]


def test_supervisor_publishes_a_blocked_row_for_a_preflight_exit():
    command = [sys.executable, "-c", "raise SystemExit(2)"]

    line, code = _SUPERVISOR.supervise(command, "x", 10)

    assert code == 2
    assert json.loads(line)["execution"] == "blocked"


def test_supervisor_publishes_a_blocked_row_when_the_child_cannot_start(tmp_path):
    """A missing bundle, interpreter or cwd is one row, not a bare traceback."""
    line, code = _SUPERVISOR.supervise(
        [sys.executable, "-c", "pass"], "x", 10, cwd=tmp_path / "missing"
    )

    assert code == 2
    assert json.loads(line) == {
        "case": "x",
        "execution": "blocked",
        "wire_observed": False,
    }


@pytest.mark.parametrize(
    "script, expected",
    [("pass", "error"), ("print('not a receipt')", "error")],
)
def test_a_zero_exit_without_a_receipt_is_not_a_pass(script, expected):
    line, code = _SUPERVISOR.supervise([sys.executable, "-c", script], "x", 10)

    assert code == 1
    assert json.loads(line)["execution"] == expected


def test_batch_python_rows_use_the_supervised_command_and_row_timeout(tmp_path):
    """The batch must run the documented supervisor path, not a bare child."""
    bundle, runner = tmp_path / "bundle", tmp_path / "checks/run_frozen_live_case.py"
    python = bundle / "installed/Scripts/python.exe"
    supervisor = runner.with_name("run_python_case.py")
    approval = bundle / "approval.json"
    case = {
        "id": "row-python",
        "interface": "python",
        "timeout_s": 60,
    }

    assert _ACCEPT.command_for(
        case,
        bundle=bundle,
        python=python,
        runner=runner,
        supervisor=supervisor,
        approval=approval,
        digest="0" * 64,
    ) == [
        str(python),
        "-I",
        "-S",
        "-B",
        str(supervisor),
        str(runner),
        str(bundle),
        "row-python",
        str(approval),
        "0" * 64,
        "60",
    ]
    assert _ACCEPT.outer_timeout(case) == 60 + _ACCEPT._WEDGE_MARGIN_SECONDS
    assert _ACCEPT.outer_timeout(case) > case["timeout_s"] + 120

    cli_case = {**case, "interface": "cli"}
    argv = _ACCEPT.command_for(
        cli_case,
        bundle=bundle,
        python=python,
        runner=runner,
        supervisor=supervisor,
        approval=approval,
        digest="0" * 64,
    )
    assert argv[4:6] == [str(runner), "--bundle"]
    assert str(supervisor) not in argv


def test_supervisor_discards_a_captured_success_line_deterministically(monkeypatch):
    """The discard path must hold even when the pipe already carried a receipt."""

    def timed_out(*args, **kwargs):
        raise subprocess.TimeoutExpired(
            args[0], 30, output=b'{"case": "x", "execution": "completed"}'
        )

    monkeypatch.setattr(_SUPERVISOR.subprocess, "run", timed_out)

    line, code = _SUPERVISOR.supervise(["child"], "x", 30)

    assert code == 1
    assert json.loads(line) == {
        "case": "x",
        "execution": "timeout",
        "wire_observed": False,
    }


def _fake_launch(monkeypatch, *, error=None, stdout=b"", returncode=0):
    def run(*args, **kwargs):
        if error is not None:
            raise error
        return subprocess.CompletedProcess(args[0], returncode, stdout, b"")

    monkeypatch.setattr(_ACCEPT.subprocess, "run", run)


def test_batch_records_one_row_for_each_launch_outcome(monkeypatch):
    case = {"id": "row", "interface": "cli", "timeout_s": 60}
    launch = _ACCEPT._launch

    _fake_launch(monkeypatch, error=subprocess.TimeoutExpired(["child"], 60))
    assert launch(["child"], case, 60, cwd=Path(), env={}) == (
        1,
        {"case": "row", "execution": "timeout"},
    )

    _fake_launch(monkeypatch, error=OSError("missing interpreter"))
    assert launch(["child"], case, 60, cwd=Path(), env={}) == (
        2,
        {"case": "row", "execution": "blocked"},
    )

    _fake_launch(monkeypatch, stdout=b"", returncode=2)
    assert launch(["child"], case, 60, cwd=Path(), env={})[1]["execution"] == "blocked"

    _fake_launch(monkeypatch, stdout=b"", returncode=1)
    assert launch(["child"], case, 60, cwd=Path(), env={})[1]["execution"] == (
        "runner_error"
    )

    _fake_launch(monkeypatch, stdout=b'{"case": "row", "execution": "completed"}')
    assert launch(["child"], case, 60, cwd=Path(), env={}) == (
        0,
        {"case": "row", "execution": "completed"},
    )


def _batch_bundle(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "live-cases-pending.jsonl").write_bytes(
        _raw(
            {
                "id": "row",
                "operation": "jira.issue.issueidorkey",
                "state": "awaiting_review",
                "interface": "cli",
                "timeout_s": 60,
            }
        )
    )
    preflight = _raw({"case_sheet": "None"})
    (bundle / "preflight-pending.json").write_bytes(preflight)
    approval = _raw(
        {
            "verdict": "approved",
            "reviewer": "maintainer",
            "approved_cases": ["row"],
            "runner_sha256": "0" * 64,
            "receipt_sha256": sha256(preflight).hexdigest(),
        }
    )
    (bundle / "approval.json").write_bytes(approval)
    return bundle, approval


def test_batch_refuses_an_approval_that_does_not_match_the_supplied_digest(
    tmp_path, monkeypatch
):
    """The maintainer's digest must be checked, or any stale approval passes."""
    bundle, approval = _batch_bundle(tmp_path)
    started = []
    monkeypatch.setattr(_ACCEPT.subprocess, "run", lambda *a, **k: started.append(a))

    with pytest.raises(SystemExit, match="supplied digest"):
        _ACCEPT.main(
            [
                "--bundle",
                str(bundle),
                "--approval-sha256",
                "f" * 64,
                "--pace",
                "0",
            ]
        )
    assert started == []
    assert (bundle / "approval.json").read_bytes() == approval
    assert _ACCEPT._resolve_approval(bundle, None, sha256(approval).hexdigest()) == (
        bundle / "approval.json"
    )

    with pytest.raises(SystemExit, match="approval-sha256 is required"):
        _ACCEPT.main(["--bundle", str(bundle), "--pace", "0"])
    assert started == []


def test_batch_refuses_existing_binary_evidence_instead_of_deleting_it(
    tmp_path, monkeypatch
):
    bundle, _ = _batch_bundle(tmp_path)
    outputs = bundle / "outputs"
    outputs.mkdir()
    sentinel = outputs / "standalone.bin"
    sentinel.write_bytes(b"earlier-evidence")
    started = []
    monkeypatch.setattr(_ACCEPT.subprocess, "run", lambda *a, **k: started.append(a))

    with pytest.raises(SystemExit, match="fresh destination"):
        _ACCEPT.main(["--bundle", str(bundle), "--pace", "0"])

    assert started == []
    assert sentinel.read_bytes() == b"earlier-evidence"


def test_batch_keeps_the_selected_saved_profile_variable():
    env = _ACCEPT._env(
        {"bbk_credentials": "C:/profiles/reviewed.json", "ATLAWIRE_TOKEN": "t"}
    )

    assert env.get("bbk_credentials") == "C:/profiles/reviewed.json"
    assert "ATLAWIRE_TOKEN" not in env
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"


def test_legacy_smoke_refuses_an_unbound_direct_launch():
    err = io.StringIO()
    assert _LIVE.main(["--live", "--saved"], environ={}, err=err) == 2
    assert "artifact-bound approval required" in err.getvalue()


def test_live_checks_accept_the_cli_list_shapes() -> None:
    """The three command families' real shapes reach their row validators."""
    _LIVE._validate("keys", _raw(JQL_ENVELOPE), ("DEMO-2",))
    _LIVE._validate("cql", _raw(CQL_ROWS), ("456",))
    _LIVE._validate("cql", _raw(CQL_ENVELOPE), ("123",))
    _LIVE._validate("comments", _raw(COMMENTS), ("9001",))


def test_live_comments_require_a_complete_thread() -> None:
    """A cut thread may contain the anchor; the smoke still must not pass it."""
    with pytest.raises(_LIVE.LiveCheckError) as raised:
        _LIVE._validate("comments", _raw(COMMENTS_ENVELOPE), ("9001",))
    assert raised.value.category == "invalid_output"


def test_live_cql_envelope_must_carry_the_continuation() -> None:
    """A capped CQL result without ``next`` cannot be resumed, so it is invalid."""
    without_next = {key: value for key, value in CQL_ENVELOPE.items() if key != "next"}
    with pytest.raises(_LIVE.LiveCheckError) as raised:
        _LIVE._validate("cql", _raw(without_next), ("123",))
    assert raised.value.category == "invalid_output"


def test_live_cql_envelope_is_only_for_a_capped_search() -> None:
    """A complete CQL search is an array, so a false envelope is invalid."""
    complete = {**CQL_ENVELOPE, "truncated": False}
    with pytest.raises(_LIVE.LiveCheckError) as raised:
        _LIVE._validate("cql", _raw(complete), ("123",))
    assert raised.value.category == "invalid_output"


def test_live_jql_array_without_metadata_is_invalid() -> None:
    """``jql --json`` always carries the envelope, even when complete."""
    with pytest.raises(_LIVE.LiveCheckError):
        _LIVE._validate("keys", _raw(JQL_ARRAY), ("DEMO-1",))


def test_parity_reads_bbk_arrays_and_the_atlawire_jql_envelope() -> None:
    """BBK stays on a bare array while AtlaWire's jql envelope is accepted."""
    _PARITY.check_jql_parity(_raw(JQL_ARRAY), _raw(JQL_ENVELOPE), "DEMO-2")


def test_parity_accepts_complete_and_capped_atlawire_cql() -> None:
    """CQL is an array when complete and an envelope when capped."""
    _PARITY.check_cql_parity(_raw(CQL_ROWS), _raw(CQL_ROWS), "456")
    _PARITY.check_cql_parity(_raw(CQL_ROWS[:1]), _raw(CQL_ENVELOPE), "123")


def test_parity_does_not_accept_an_envelope_from_bbk() -> None:
    """Both sides agree on IDs, but only AtlaWire emits the envelope."""
    with pytest.raises(_PARITY.ParityError) as raised:
        _PARITY.check_jql_parity(_raw(JQL_ENVELOPE), _raw(JQL_ENVELOPE), "DEMO-2")
    assert raised.value.category == "invalid_output"


def test_parity_rejects_a_complete_cql_object() -> None:
    """A CQL object says capped; a complete object is a shape violation."""
    complete = {**CQL_ENVELOPE, "truncated": False}
    with pytest.raises(_PARITY.ParityError):
        _PARITY.check_cql_parity(_raw(CQL_ROWS[:1]), _raw(complete), "123")


def test_parity_rejects_a_capped_cql_object_without_next() -> None:
    """The continuation is part of the capped envelope both checks promise."""
    without_next = {key: value for key, value in CQL_ENVELOPE.items() if key != "next"}
    with pytest.raises(_PARITY.ParityError) as raised:
        _PARITY.check_cql_parity(_raw(CQL_ROWS[:1]), _raw(without_next), "123")
    assert raised.value.category == "invalid_output"


def test_semantic_runner_reads_the_jql_envelope() -> None:
    """The semantic runner's jql checks used an array-only parser."""
    assert [row["key"] for row in _SEMANTIC._jql_rows(JQL_ENVELOPE)] == [
        "DEMO-1",
        "DEMO-2",
    ]
    with pytest.raises(_SEMANTIC.CheckError):
        _SEMANTIC._jql_rows(JQL_ARRAY)
    with pytest.raises(_SEMANTIC.CheckError):
        _SEMANTIC._jql_rows({"rows": [], "truncated": False})


def test_semantic_runner_reads_both_cql_shapes() -> None:
    """A complete CQL search is an array; a capped one is the envelope."""
    assert _SEMANTIC._cql_rows(CQL_ROWS) == CQL_ROWS
    assert _SEMANTIC._cql_rows(CQL_ENVELOPE) == CQL_ROWS[:1]


SEARCH_ROWS = [
    {"project": "DEMO", "repository": "widgets", "file": "src/A.java"},
    {"project": "DEMO", "repository": "widgets", "file": "src/B.java"},
]


def test_parity_accepts_the_same_search_set_in_another_order() -> None:
    """Relevance order is not part of the indexed-search contract."""
    _PARITY.check_search_parity(
        _raw(SEARCH_ROWS),
        _raw(list(reversed(SEARCH_ROWS))),
        "DEMO/widgets",
        "src/A.java",
    )


def test_parity_rejects_a_missing_search_hit() -> None:
    """A permutation passes, but the expected file must reach both tools."""
    with pytest.raises(_PARITY.ParityError) as raised:
        _PARITY.check_search_parity(
            _raw(SEARCH_ROWS[:1]),
            _raw(SEARCH_ROWS),
            "DEMO/widgets",
            "src/A.java",
        )
    assert raised.value.category == "parity_mismatch"


def test_parity_launchers_can_name_the_verified_interpreters(monkeypatch) -> None:
    """A live receipt must be able to pin the wheel environment explicitly."""
    monkeypatch.setenv("ATLAWIRE_LIVE_PYTHON", "C:/wheels/python.exe")
    monkeypatch.setenv("ATLAWIRE_PARITY_BBK_PYTHON", "C:/bbk/python.exe")

    assert _PARITY.launcher("atlawire") == (
        "C:/wheels/python.exe",
        "-P",
        "-B",
        "-m",
        "atlawire",
    )
    assert _PARITY.launcher("bbk")[0] == "C:/bbk/python.exe"


def test_parity_dispatch_uses_each_pinned_launcher_without_forwarding_it(tmp_path):
    bbk_package = tmp_path / "bbk"
    bbk_package.mkdir()
    (bbk_package / "__main__.py").touch()
    environ = {
        "ATLAWIRE_LIVE_PYTHON": "C:/wheels/python.exe",
        "ATLAWIRE_PARITY_BBK_PYTHON": "C:/legacy/python.exe",
        "ATLAWIRE_PARITY_BBK_ROOT": str(tmp_path),
    }
    launched = []

    def runner(argv, *, env, **kwargs):
        launched.append((argv[0], argv[4]))
        assert not set(environ).intersection(env)
        return subprocess.CompletedProcess(argv, 0, b"[]", b"")

    args = ("jql", "key = DEMO-42", "--json", "--limit", "10")
    _PARITY.run_both(args, runner=runner, environ=environ)

    assert launched == [
        ("C:/legacy/python.exe", "bbk"),
        ("C:/wheels/python.exe", "atlawire"),
    ]


def test_parity_children_cannot_load_a_user_site_package(monkeypatch) -> None:
    """-P covers the script path; the user site must also be disabled."""
    monkeypatch.delenv("ATLAWIRE_LIVE_PYTHON", raising=False)
    monkeypatch.delenv("ATLAWIRE_PARITY_BBK_PYTHON", raising=False)

    assert _PARITY.launcher("atlawire")[0] == sys.executable
    assert (
        _PARITY.child_environment({"SystemRoot": "C:/Windows"}, tool="atlawire")[
            "PYTHONNOUSERSITE"
        ]
        == "1"
    )


GREP_HEADER = b"# 1 hit(s), engine=archive, scanned=1, partial=False"
GREP_ATLAWIRE = {
    "hits": [{"file": "src/Main.java", "line": 7}],
    "complete": True,
    "truncated": False,
}


def _grep_page(line: bytes) -> bytes:
    return GREP_HEADER + b"\n" + line + b"\n"


def test_parity_reads_the_first_line_number_after_the_path() -> None:
    """Ordinary source text may contain ``:42: ``; the wire line is 7."""
    bbk = _grep_page(b'src/Main.java:7: String s = "report:42: ready";')
    _PARITY.check_repo_grep_parity(bbk, _raw(GREP_ATLAWIRE), "src/Main.java")


def test_parity_refuses_a_same_named_file_outside_the_fixture() -> None:
    """A root-level Main.java is not the approved nested fixture path."""
    bbk = (
        b"# 2 hit(s), engine=archive, scanned=2, partial=False\n"
        b"Main.java:7: class Main {}\n"
        b"src/Main.java:7: class Main {}\n"
    )
    with pytest.raises(_PARITY.InconclusiveError) as raised:
        _PARITY.check_repo_grep_parity(bbk, _raw(GREP_ATLAWIRE), "src/Main.java")
    assert raised.value.reason == "grep_fixture_ambiguous"


TOKEN = "synthetic-live-parser-token"
_ENVIRONMENT = {
    "jira": ("ATLAWIRE_JIRA_URL", "ATLAWIRE_JIRA_TOKEN"),
    "confluence": ("ATLAWIRE_CONFLUENCE_URL", "ATLAWIRE_CONFLUENCE_TOKEN"),
}


def _invoke(server, argv: tuple[str, ...], product: str, document: object):
    state, base = server
    state.body = _raw(document)
    state.headers = {"Content-Type": "application/json"}
    url_name, token_name = _ENVIRONMENT[product]
    return CliRunner().invoke(
        cli,
        [*argv, "--base-url", base, "--token-from-env", "--allow-http-loopback"],
        env={url_name: base, token_name: TOKEN},
    )


def test_cli_loopback_output_is_accepted_by_the_live_parsers(server) -> None:
    """Real CLI stdout, not a copied document, satisfies both parsers."""
    jql = _invoke(
        server,
        ("jql", "project = DEMO", "--json", "--limit", "10"),
        "jira",
        {
            "startAt": 0,
            "maxResults": 10,
            "total": 2,
            "issues": [
                {"key": key, "fields": {"summary": key}} for key in ("DEMO-1", "DEMO-2")
            ],
        },
    )
    assert jql.exit_code == 0, jql.stderr
    _LIVE._validate("keys", jql.stdout.encode(), ("DEMO-2",))
    _PARITY.check_jql_parity(_raw(JQL_ARRAY), jql.stdout.encode(), "DEMO-2")

    cql = _invoke(
        server,
        ("cql", "space = DEMO", "--json", "--limit", "2"),
        "confluence",
        {
            "start": 0,
            "limit": 2,
            "size": 2,
            "totalSize": 25,
            "results": [
                {"id": "123", "type": "page", "title": "One"},
                {"id": "456", "type": "page", "title": "Two"},
            ],
        },
    )
    assert cql.exit_code == 0, cql.stderr
    assert json.loads(cql.stdout)["truncated"] is True
    _LIVE._validate("cql", cql.stdout.encode(), ("123",))
    _PARITY.check_cql_parity(_raw(CQL_ROWS), cql.stdout.encode(), "123")

    comments = _invoke(
        server,
        ("issue-comments", "DEMO-42", "--limit", "1"),
        "jira",
        {
            "startAt": 0,
            "maxResults": 1,
            "total": 1,
            "comments": [{"id": "9001", "body": "hi"}],
        },
    )
    assert comments.exit_code == 0, comments.stderr
    assert isinstance(json.loads(comments.stdout), list)
    _LIVE._validate("comments", comments.stdout.encode(), ("9001",))

    cut = _invoke(
        server,
        ("issue-comments", "DEMO-42", "--limit", "1"),
        "jira",
        {
            "startAt": 0,
            "maxResults": 1,
            "total": 60,
            "comments": [{"id": "9001", "body": "hi"}],
        },
    )
    assert cut.exit_code == 0, cut.stderr
    with pytest.raises(_LIVE.LiveCheckError):
        _LIVE._validate("comments", cut.stdout.encode(), ("9001",))


_SAVED_SECRET = "synthetic-saved-profile-value"
_SAVED_URL = "https://jira.invalid"
_SAVED_FIXTURES = {
    "ATLAWIRE_LIVE_JIRA_JQL": "project = DEMO",
    "ATLAWIRE_LIVE_JIRA_ISSUE": "DEMO-2",
    "ATLAWIRE_LIVE_JIRA_COMMENT_ID": "9001",
    "ATLAWIRE_LIVE_CONFLUENCE_PAGE_ID": "123",
    "ATLAWIRE_LIVE_CONFLUENCE_CQL": "space = DEMO",
    "ATLAWIRE_LIVE_BITBUCKET_REPO": "DEMO/repo",
    "ATLAWIRE_LIVE_BITBUCKET_SEARCH_QUERY": "needle",
    "ATLAWIRE_LIVE_BITBUCKET_SEARCH_PATH": "src/Main.java",
    "ATLAWIRE_LIVE_BITBUCKET_PR_ID": "7",
    "ATLAWIRE_LIVE_BITBUCKET_PR_PATH": "src/Main.java",
    "ATLAWIRE_LIVE_BITBUCKET_FILE_PATH": "src/Main.java",
    "ATLAWIRE_LIVE_BITBUCKET_FILE_REF": "a" * 40,
    "ATLAWIRE_LIVE_BITBUCKET_FILE_SHA256": "b" * 64,
}
_ENV_PAIRS = {
    "ATLAWIRE_JIRA_URL": "https://jira.example.test",
    "ATLAWIRE_JIRA_TOKEN": TOKEN,
    "ATLAWIRE_CONFLUENCE_URL": "https://confluence.example.test",
    "ATLAWIRE_CONFLUENCE_TOKEN": TOKEN,
    "ATLAWIRE_BITBUCKET_URL": "https://bitbucket.example.test",
    "ATLAWIRE_BITBUCKET_TOKEN": TOKEN,
}


def test_saved_mode_plans_the_nine_reads_without_forwarding_credentials() -> None:
    out, err = io.StringIO(), io.StringIO()
    override = os.path.join("relative", "credentials.json")
    environment = {
        **_SAVED_FIXTURES,
        "SystemRoot": r"C:\Windows",
        "BBK_CREDENTIALS": override,
        "ATLAWIRE_JIRA_URL": _SAVED_URL,
        "ATLAWIRE_JIRA_TOKEN": _SAVED_SECRET,
    }

    def fail_first(argv, **options):
        assert argv[:5] == [sys.executable, "-P", "-B", "-m", "atlawire"]
        assert argv[5:] == ["jql", "project = DEMO", "--json", "--limit", "10"]
        assert options["env"] == {
            "SystemRoot": r"C:\Windows",
            "BBK_CREDENTIALS": os.path.abspath(override),
        }
        return subprocess.CompletedProcess(argv, 1, b"", _SAVED_SECRET.encode())

    code = _LIVE.main(
        ["--live", "--saved"],
        environ=environment,
        runner=fail_first,
        out=out,
        err=err,
    )
    assert code == _LIVE.EXIT_FAIL
    assert out.getvalue() == "jira.discovery: FAIL cli_failed\nlive-read-only: FAIL\n"
    assert err.getvalue() == ""

    config, problems = _LIVE._load_config(environment, saved=True)
    assert config is not None and not problems
    plan = _LIVE.build_plan(config, environment)
    assert [args[0] for _, args, _, _, _ in plan] == [
        "jql",
        "issue",
        "issue-comments",
        "cql",
        "page",
        "search",
        "pr",
        "pr",
        "file",
    ]
    for _, args, child, _, _ in plan:
        assert "--token-from-env" not in args
        assert child == {
            "SystemRoot": r"C:\Windows",
            "BBK_CREDENTIALS": os.path.abspath(override),
        }


def test_environment_mode_still_uses_the_pairs_and_the_token_flag() -> None:
    environment = {**_SAVED_FIXTURES, **_ENV_PAIRS}
    config, problems = _LIVE._load_config(environment)
    assert config is not None and not problems
    plan = _LIVE.build_plan(config, environment)
    for _, args, child, _, _ in plan:
        assert "--token-from-env" in args
        assert "BBK_CREDENTIALS" not in child
    assert plan[0][2]["ATLAWIRE_JIRA_URL"] == _ENV_PAIRS["ATLAWIRE_JIRA_URL"]
    assert plan[0][2]["ATLAWIRE_JIRA_TOKEN"] == TOKEN


@pytest.mark.parametrize(
    ("argv", "drop"),
    [
        (["--saved"], None),
        (["--live", "--saved", "--unknown"], None),
        (["--live", "--saved"], "ATLAWIRE_LIVE_JIRA_JQL"),
    ],
)
def test_saved_mode_refuses_before_any_launch(argv, drop) -> None:
    environment = dict(_SAVED_FIXTURES)
    if drop is not None:
        del environment[drop]

    def unexpected_launch(*args, **kwargs):
        pytest.fail("Invalid live-check invocation launched a subprocess")

    code = _LIVE.main(
        argv,
        environ=environment,
        runner=unexpected_launch,
        out=io.StringIO(),
        err=io.StringIO(),
    )
    assert code == _LIVE.EXIT_USAGE
