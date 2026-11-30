"""api_scope_20 — the generic REST entry points cannot leave the audited registry.

The audit's finding: `api-get` and `api-request GET` accepted any non-admin
`/rest/` path, guarded only by a segment denylist. A denylist cannot show that an
unregistered route only reads. The adopted rule is the narrower of the two
options: the generic commands may call a route the read-only registry already
declares, and nothing else.

These tests pin that rule from both sides: a declared route still works, an
undeclared one is refused before any request, and the refusals callers already
rely on are unchanged. The public Python JSON and download entry points apply
the same registry gate.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
from click.testing import CliRunner

from atlawire import operations, sdk
from atlawire.cli import cli
from atlawire.http import AtlaWireError
from atlawire.operations import (
    describe_operation,
    list_operations,
    require_declared_route,
    select_declared_operation,
)

TOKEN = "synthetic-scope-token"


@pytest.fixture
def server():
    """A loopback product that records every request and answers 200 JSON."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def _reply(self):
            # Read the POST body before answering: a response on a connection
            # with an unread body is reset on some platforms, which looked like
            # an intermittent transport failure in the product under test.
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.server.bodies.append(self.rfile.read(length))
            self.server.calls.append(self.path)
            body = self.server.response_body
            self.send_response(200)
            self.send_header("Content-Type", self.server.media_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = _reply
        do_POST = _reply

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    httpd.calls = []
    httpd.bodies = []
    httpd.response_body = b'{"ok": true}'
    httpd.media_type = "application/json"
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd, f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()


def _invoke(product, argv, base):
    return CliRunner().invoke(
        cli,
        [
            *argv,
            "--base-url",
            base,
            "--token-from-env",
            "--allow-http-loopback",
        ],
        env={
            f"ATLAWIRE_{product.upper()}_URL": base,
            f"ATLAWIRE_{product.upper()}_TOKEN": TOKEN,
        },
    )


@pytest.mark.parametrize(
    ("operation_id", "product", "path", "query", "body"),
    [
        (
            "jira.issue.issueidorkey",
            "jira",
            "/rest/api/2/issue/DEMO-42",
            {},
            None,
        ),
        (
            "jira.search.post",
            "jira",
            "/rest/api/2/search",
            {},
            {"jql": "key = DEMO-42", "maxResults": 1, "fields": ["summary"]},
        ),
        (
            "confluence.content.id",
            "confluence",
            "/rest/api/content/12345",
            {},
            None,
        ),
        (
            "confluence.search",
            "confluence",
            "/rest/api/search",
            {"cql": ["id = 12345"], "limit": ["1"]},
            None,
        ),
        (
            "bitbucket.projects.projectkey.repos.repositoryslug.pull-requests.pullrequestid",
            "bitbucket",
            "/rest/api/1.0/projects/DEMO/repos/example-repository/pull-requests/7",
            {},
            None,
        ),
        (
            "bitbucket.repository.raw",
            "bitbucket",
            "/rest/api/1.0/projects/DEMO/repos/example-repository/raw/docs/README.md",
            {"at": ["refs/heads/main"]},
            None,
        ),
    ],
)
def test_advertised_read_example_dispatches_the_documented_request(
    operation_id, product, path, query, body, monkeypatch, server, tmp_path
):
    httpd, base = server
    monkeypatch.chdir(tmp_path)
    binary = operation_id == "bitbucket.repository.raw"
    if binary:
        httpd.response_body = b"fixture bytes\n"
        httpd.media_type = "application/octet-stream"
    described = CliRunner().invoke(cli, ["--describe", operation_id])
    assert described.exit_code == 0, described.output
    executable, *args = json.loads(described.output)["example"]["argv"]
    assert executable == "atlawire"

    result = _invoke(product, args, base)

    assert result.exit_code == 0, result.output
    (requested,) = httpd.calls
    target = urlsplit(requested)
    assert target.path == path
    assert parse_qs(target.query) == query
    assert [json.loads(payload) for payload in httpd.bodies] == ([body] if body else [])
    if binary:
        assert (tmp_path / "demo-readme.md").read_bytes() == b"fixture bytes\n"


def test_a_declared_route_is_still_reachable(server):
    """The narrowed rule must not break a route the registry already covers."""
    httpd, base = server
    declared = next(
        entry
        for entry in list_operations()
        if entry["product"] == "jira"
        and entry["method"] == "GET"
        and entry["path"] == "/rest/api/2/myself"
    )

    result = _invoke("jira", ["api-get", "jira", declared["path"]], base)

    assert result.exit_code == 0, result.output
    assert len(httpd.calls) == 1


def test_a_declared_route_matches_by_shape_not_by_placeholder(server):
    """A real key must satisfy the registry's `{projectIdOrKey}` spelling."""
    httpd, base = server

    result = _invoke("jira", ["api-get", "jira", "/rest/api/2/project/AB"], base)

    assert result.exit_code == 0, result.output
    assert httpd.calls == ["/rest/api/2/project/AB"]


def test_an_undeclared_route_is_refused_before_any_request(server):
    """The audit's case: a path no registry entry declares is a bypass."""
    httpd, base = server

    result = _invoke(
        "jira", ["api-get", "jira", "/rest/api/2/plugin/com.example/x"], base
    )

    assert result.exit_code == 1
    document = result.stdout
    assert "not declared in the read-only registry" in document
    assert httpd.calls == [], "an undeclared route must never reach the server"


def test_an_undeclared_post_is_refused_before_any_request(server):
    httpd, base = server

    result = _invoke(
        "jira",
        [
            "api-request",
            "jira",
            "POST",
            "/rest/api/2/plugin/com.example/hook",
            "--body",
            "{}",
        ],
        base,
    )

    assert result.exit_code == 1
    assert "not declared in the read-only registry" in result.stdout
    assert httpd.calls == []


def test_a_declared_semantic_post_is_still_reachable(server):
    """The four audited read-only POSTs keep working through api-request."""
    httpd, base = server

    result = _invoke(
        "jira",
        [
            "api-request",
            "jira",
            "POST",
            "/rest/api/2/search",
            "--body",
            '{"jql":"project = AB"}',
        ],
        base,
    )

    assert result.exit_code == 0, result.output
    assert len(httpd.calls) == 1


@pytest.mark.parametrize(
    "path",
    [
        "/rest/api/2/admin/probe",
        "/rest/api/2/auditing/probe",
        "/rest/api/2/screens/probe",
    ],
)
def test_the_admin_refusal_is_unchanged(server, path):
    """`api-get` has no --allow-admin, so an admin path keeps its own message."""
    httpd, base = server

    result = _invoke("jira", ["api-get", "jira", path], base)

    assert result.exit_code == 1
    assert "Administrative REST paths are not supported." in result.stdout
    assert httpd.calls == []


def test_public_python_entry_points_refuse_an_unregistered_route(server, tmp_path):
    """The generic Python readers use the same registry gate as the CLI."""
    httpd, base = server
    path = "/rest/api/2/synthetic/probe"

    with pytest.raises(AtlaWireError) as json_refusal:
        sdk.request_json_with_status(
            "jira",
            base,
            path,
            method="GET",
            token=TOKEN,
            allow_http_loopback=True,
        )
    with pytest.raises(AtlaWireError) as file_refusal:
        sdk.download_to_file(
            "jira",
            base,
            path,
            token=TOKEN,
            destination=tmp_path / "probe.bin",
            allow_http_loopback=True,
        )

    assert json_refusal.value.category == "validation"
    assert file_refusal.value.category == "validation"
    assert httpd.calls == []
    assert not (tmp_path / "probe.bin").exists()


def test_public_python_status_refuses_a_registered_admin_read(server):
    """The registry scope closes the gate even without a denylisted segment."""
    httpd, base = server
    path = "/rest/api/2/customFields"

    with pytest.raises(AtlaWireError) as refused:
        sdk.request_json_with_status(
            "jira",
            base,
            path,
            method="GET",
            token=TOKEN,
            allow_http_loopback=True,
        )
    assert refused.value.category == "validation"
    assert httpd.calls == []

    status, payload = sdk.request_json_with_status(
        "jira",
        base,
        path,
        method="GET",
        token=TOKEN,
        allow_http_loopback=True,
        allow_admin=True,
    )
    assert (status, payload) == (200, {"ok": True})
    assert httpd.calls == [path]


def test_public_python_entry_points_dispatch_declared_get_and_binary_paths(
    server, tmp_path
):
    """An exact identifier and an approved multi-segment file path still work."""
    httpd, base = server
    destination = tmp_path / "file.txt"

    status, payload = sdk.request_json_with_status(
        "jira",
        base,
        "/rest/api/2/project/AB",
        method="GET",
        token=TOKEN,
        allow_http_loopback=True,
    )
    receipt = sdk.download_to_file(
        "bitbucket",
        base,
        "/rest/api/1.0/projects/AB/repos/repo/raw/dir/file.txt",
        token=TOKEN,
        destination=destination,
        allow_http_loopback=True,
        allow_admin=True,
    )

    assert (status, payload) == (200, {"ok": True})
    assert receipt[1] == len(b'{"ok": true}')
    assert destination.read_bytes() == b'{"ok": true}'
    assert httpd.calls == [
        "/rest/api/2/project/AB",
        "/rest/api/1.0/projects/AB/repos/repo/raw/dir/file.txt",
    ]


def test_the_unregistered_preview_post_no_longer_dispatches(server):
    """A POST outside the registry cannot reach the server through Python."""
    httpd, base = server

    with pytest.raises(AtlaWireError) as refused:
        sdk.request_json_with_status(
            "bitbucket",
            base,
            "/rest/api/1.0/markup/preview",
            method="POST",
            token=TOKEN,
            body={"raw": "synthetic"},
            allow_http_loopback=True,
        )

    assert refused.value.category == "validation"
    assert httpd.calls == []


def test_a_generic_post_body_must_match_the_selected_operation(server):
    """The generic facade forwards only the body the named reader accepts."""
    httpd, base = server

    with pytest.raises(AtlaWireError) as refused:
        sdk.request_json(
            "jira",
            base,
            "/rest/api/2/search",
            method="POST",
            token=TOKEN,
            body={"example_only": True},
            allow_http_loopback=True,
        )
    assert refused.value.category == "validation"
    assert httpd.calls == []
    assert httpd.bodies == []

    payload = sdk.request_json(
        "jira",
        base,
        "/rest/api/2/search",
        method="POST",
        token=TOKEN,
        body={"jql": "key = DEMO-1"},
        allow_http_loopback=True,
    )

    assert payload == {"ok": True}
    assert httpd.calls == ["/rest/api/2/search"]
    assert json.loads(httpd.bodies[0]) == {"jql": "key = DEMO-1"}


def test_the_documented_jira_search_post_fields_reach_the_wire(server):
    """WADL documents `fields` and `validateQuery`; every entry point sends them."""
    httpd, base = server
    body = {
        "jql": "key = DEMO-1",
        "fields": ["summary", "customfield_10001"],
        "validateQuery": True,
    }

    assert sdk.request_json(
        "jira",
        base,
        "/rest/api/2/search",
        method="POST",
        token=TOKEN,
        body=body,
        allow_http_loopback=True,
    ) == {"ok": True}
    operations.read_operation(
        "jira.search.post",
        base,
        token=TOKEN,
        arguments={},
        body=body,
        allow_http_loopback=True,
    )
    result = _invoke(
        "jira",
        [
            "api-request",
            "jira",
            "POST",
            "/rest/api/2/search",
            "--body",
            json.dumps(body),
        ],
        base,
    )
    assert result.exit_code == 0, result.output
    named = _invoke(
        "jira",
        ["read", "jira.search.post", "--params", "{}", "--body", json.dumps(body)],
        base,
    )
    assert named.exit_code == 0, named.output

    assert [json.loads(payload) for payload in httpd.bodies] == [body] * 4


@pytest.mark.parametrize(
    "body",
    [
        {"jql": "key = DEMO-1", "fields": "summary"},
        {"jql": "key = DEMO-1", "fields": []},
        {"jql": "key = DEMO-1", "fields": ["sum mary"]},
        {"jql": "key = DEMO-1", "validateQuery": "true"},
        {"jql": "key = DEMO-1", "unknownField": 1},
    ],
)
def test_a_malformed_search_field_is_refused_locally(server, body):
    """A documented name does not relax its type, and unknown names stay refused."""
    httpd, base = server

    with pytest.raises(AtlaWireError) as refused:
        sdk.request_json(
            "jira",
            base,
            "/rest/api/2/search",
            method="POST",
            token=TOKEN,
            body=body,
            allow_http_loopback=True,
        )
    assert refused.value.category == "validation"
    assert httpd.bodies == []


def test_api_request_refuses_an_undeclared_body_before_the_request(server):
    """The CLI keeps its envelope but never sends a rejected body."""
    httpd, base = server

    refused = _invoke(
        "jira",
        [
            "api-request",
            "jira",
            "POST",
            "/rest/api/2/search",
            "--body",
            '{"example_only": true}',
        ],
        base,
    )

    assert refused.exit_code == 1
    assert json.loads(refused.stdout)["error"]["code"] == "validation_error"
    assert httpd.calls == []
    assert httpd.bodies == []


def test_a_registered_file_named_like_an_admin_route_still_reads(server, tmp_path):
    """The wildcard tail is caller data; only the registry scope decides."""
    httpd, base = server
    destination = tmp_path / "default.ini"

    receipt = sdk.download_to_file(
        "bitbucket",
        base,
        "/rest/api/1.0/projects/AB/repos/repo/raw/config/settings/default.ini",
        token=TOKEN,
        destination=destination,
        allow_http_loopback=True,
    )

    assert receipt[1] == len(b'{"ok": true}')
    assert httpd.calls == [
        "/rest/api/1.0/projects/AB/repos/repo/raw/config/settings/default.ini"
    ]

    with pytest.raises(AtlaWireError) as refused:
        require_declared_route("jira", "GET", "/rest/api/2/role", allow_admin=False)
    assert refused.value.category == "validation"
    assert "Administrative" in str(refused.value)


@pytest.mark.parametrize("path", [None, 42, b"/rest/api/2/issue/DEMO-1", ""])
def test_a_non_string_path_keeps_the_validation_error(path):
    """Matching must not replace the existing validation error with AttributeError."""
    with pytest.raises(AtlaWireError) as refused:
        require_declared_route("jira", "GET", path, allow_admin=False)
    assert refused.value.category == "validation"
    assert "safe standard REST path" in str(refused.value)


def test_an_encoded_dot_segment_is_refused_even_with_a_declared_route():
    """The registry match must not skip the mechanical path checks."""
    with pytest.raises(AtlaWireError) as refused:
        require_declared_route(
            "jira", "GET", "/rest/api/2/issue/%2e%2e", allow_admin=False
        )
    assert "safe standard REST path" in str(refused.value)


def test_a_literal_route_wins_over_a_parameterised_one():
    """`createmeta` is its own read, not an issue key that happens to match."""
    operation = select_declared_operation(
        "jira", "GET", "/rest/api/2/issue/createmeta", allow_admin=False
    )

    assert operation.id == "jira.issue.createmeta"


def test_every_declared_path_selects_one_operation_with_its_own_contract():
    """The registry is self-consistent: a seeded workspace must still run."""
    for entry in list_operations():
        operation = select_declared_operation(
            entry["product"],
            entry["method"],
            entry["path"],
            allow_admin=True,
        )
        declared = describe_operation(entry["id"])
        assert [
            (field["name"], field.get("type"))
            for field in describe_operation(operation.id)["body"]
        ] == [(field["name"], field.get("type")) for field in declared["body"]]


def test_the_gate_is_one_function_for_callers_to_read():
    """One gate, not a check each command re-implements."""
    with pytest.raises(AtlaWireError) as raised:
        require_declared_route("jira", "GET", "/rest/api/2/plugin/x", allow_admin=False)
    assert raised.value.category == "validation"
    assert "registry" in str(raised.value)

    # A declared route returns instead of raising.
    require_declared_route("jira", "GET", "/rest/api/2/project/AB", allow_admin=False)


def test_the_registry_census_is_reachable_through_the_same_rule():
    """Every declared route must satisfy the gate the generic commands use."""
    unreachable = []
    for entry in list_operations():
        try:
            require_declared_route(
                entry["product"],
                entry["method"],
                entry["path"],
                allow_admin=True,
            )
        except AtlaWireError:
            unreachable.append(entry["id"])
    assert unreachable == []


def test_every_admin_operation_is_refused_without_allow_admin():
    """A registered admin read is a deliberate opt-in, not a free generic GET.

    The segment denylist does not cover every administrative route (for example
    ``/rest/api/2/role``), so the registry scope itself must close the gate.
    """
    operations = [entry for entry in list_operations() if entry["scope"] == "admin"]
    assert operations
    for entry in operations:
        with pytest.raises(AtlaWireError) as raised:
            require_declared_route(
                entry["product"],
                entry["method"],
                entry["path"],
                allow_admin=False,
            )
        assert raised.value.category == "validation"


def test_every_read_operation_stays_reachable_without_allow_admin():
    """Tightening the gate must not hide the ordinary read surface."""
    for entry in list_operations():
        if entry["scope"] == "read":
            require_declared_route(
                entry["product"],
                entry["method"],
                entry["path"],
                allow_admin=False,
            )


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(["api-get", "jira", "/rest/api/2/role"], id="api-get"),
        pytest.param(
            ["api-request", "jira", "GET", "/rest/api/2/role"], id="api-request"
        ),
    ],
)
def test_generic_commands_refuse_a_registered_admin_operation(server, argv):
    """The documented non-admin rule holds even without a denylisted segment."""
    httpd, base = server

    result = _invoke("jira", argv, base)

    assert result.exit_code == 1, result.output
    assert "Administrative REST paths are not supported." in result.stdout
    assert httpd.calls == [], "an admin read must not reach the server"
