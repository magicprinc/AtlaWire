"""A rejected server read publishes the documented reason, not just a status.

Jira answers a bad query with ``400`` and ``errorMessages``; an agent-facing
envelope that only says "HTTP 400: request failed." cannot tell a typo from a
permission problem. The reason is bounded and redacted by the shared parser, so
it is safe to publish in the envelope and in the legacy two-line error.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from click.testing import CliRunner

from atlawire.cli import cli

TOKEN = "synthetic-detail-token"
REASON = "Field 'nope' does not exist or you do not have permission to view it."


@pytest.fixture
def rejected_server():
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def do_GET(self):
            body = json.dumps(
                {"errorMessages": [REASON], "errors": {"jql": "bad query"}}
            ).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()


def _envelope(result):
    return json.loads(result.output)


def test_read_envelope_carries_the_documented_reason(rejected_server):
    result = CliRunner().invoke(
        cli,
        [
            "read",
            "jira.search",
            "--params",
            "{}",
            "--query",
            '{"jql":"nope"}',
            "--base-url",
            rejected_server,
            "--token-from-env",
            "--allow-http-loopback",
        ],
        env={"ATLAWIRE_JIRA_TOKEN": TOKEN, "ATLAWIRE_JIRA_URL": rejected_server},
    )

    envelope = _envelope(result)
    assert result.exit_code == 1
    assert envelope["error"]["status"] == 400
    assert envelope["error"]["message"] == "HTTP 400: request failed."
    assert envelope["error"]["detail"] == f"{REASON} jql: bad query"


def test_read_operation_envelope_carries_the_documented_reason(rejected_server):
    result = CliRunner().invoke(
        cli,
        [
            "read-operation",
            "jira.search",
            "--params",
            "{}",
            "--query",
            '{"jql":"nope"}',
            "--base-url",
            rejected_server,
            "--token-from-env",
            "--allow-http-loopback",
        ],
        env={"ATLAWIRE_JIRA_TOKEN": TOKEN, "ATLAWIRE_JIRA_URL": rejected_server},
    )

    envelope = _envelope(result)
    assert result.exit_code == 1
    assert envelope["error"]["detail"] == f"{REASON} jql: bad query"


def test_a_legacy_command_prints_the_reason_on_its_second_line(rejected_server):
    result = CliRunner().invoke(
        cli,
        [
            "jql",
            "nope",
            "--base-url",
            rejected_server,
            "--token-from-env",
            "--allow-http-loopback",
        ],
        env={"ATLAWIRE_JIRA_TOKEN": TOKEN, "ATLAWIRE_JIRA_URL": rejected_server},
    )

    assert result.exit_code == 1
    assert "HTTP 400: request failed." in result.output
    assert REASON in result.output


def test_a_reason_that_echoes_the_token_is_dropped():
    class EchoHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def do_GET(self):
            body = json.dumps({"errorMessages": [f"bad token {TOKEN}"]}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), EchoHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}"
        result = CliRunner().invoke(
            cli,
            [
                "read",
                "jira.search",
                "--params",
                "{}",
                "--query",
                '{"jql":"nope"}',
                "--base-url",
                base,
                "--token-from-env",
                "--allow-http-loopback",
            ],
            env={"ATLAWIRE_JIRA_TOKEN": TOKEN, "ATLAWIRE_JIRA_URL": base},
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()

    envelope = _envelope(result)
    assert envelope["error"]["status"] == 400
    assert envelope["error"]["detail"] is None
    assert TOKEN not in result.output
