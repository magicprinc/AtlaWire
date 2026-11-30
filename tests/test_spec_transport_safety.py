"""Regression contracts for the shared transport and file publication.

These cases were lost when the spec suite replaced the legacy suite. They are
deliberately narrow: each one fails on a removed or inverted guard.
"""

import base64
import gzip
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from click.testing import CliRunner

from atlawire import sdk
from atlawire.cli import _write_bytes, cli
from atlawire.http import (
    AtlaWireError,
    bearer_session,
    get_json_object,
    get_text,
    post_json_object,
)

TOKEN = "synthetic-transport-safety-token"
JSON = "application/json"
SAFE_JSON = "application/json; charset=utf-8"
ECHOED_MEDIA = f'application/json; note="{TOKEN}"'
BINARY_ROUTE = "/rest/api/2/attachment/1/content"
BINARY_MEDIA = "application/octet-stream"
CLEAN_BYTES = b"known\x00\xff attachment bytes"
PERCENT_TOKEN = TOKEN.replace("t", "%74", 1)
BASE64_TOKEN = base64.b64encode(TOKEN.encode("utf-8")).decode("ascii")
TRANSPORT_MESSAGE = "Request failed; check connectivity and TLS settings."


class _State:
    def __init__(self) -> None:
        self.status = 200
        self.body = b""
        self.headers: dict[str, str] = {}
        # Overrides the announced length; a larger value serves a short body.
        self.declared_length: int | None = None


@pytest.fixture
def server():
    state = _State()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def _serve(self):
            self.send_response(state.status)
            for name, value in state.headers.items():
                self.send_header(name, value)
            self.send_header(
                "Content-Length",
                str(
                    state.declared_length
                    if state.declared_length is not None
                    else len(state.body)
                ),
            )
            self.end_headers()
            self.wfile.write(state.body)

        def do_GET(self):
            self._serve()

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            self._serve()

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield state, f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()


def _download(base, destination, path="/rest/api/2/attachment/1"):
    return sdk.download_to_file(
        "jira",
        base,
        path,
        token=TOKEN,
        destination=destination,
        allow_http_loopback=True,
    )


def _invoke_binary_read(base, destination):
    return CliRunner().invoke(
        cli,
        [
            "read",
            "jira.attachment.content",
            "--params",
            '{"id": "1"}',
            "--out",
            str(destination),
            "--base-url",
            base,
            "--token-from-env",
            "--allow-http-loopback",
        ],
        env={"ATLAWIRE_JIRA_URL": base, "ATLAWIRE_JIRA_TOKEN": TOKEN},
    )


def _assert_no_staging(directory):
    assert list(directory.glob(".*.part")) == []


def test_new_session_carries_the_product_into_transport_errors():
    """A factory-created session must name its product on a transport failure."""
    session = sdk.new_session(
        "http://127.0.0.1:1",
        TOKEN,
        product="jira",
        allow_http_loopback=True,
    )
    try:
        with pytest.raises(AtlaWireError) as raised:
            get_json_object(session, "http://127.0.0.1:1/rest/api/2/myself", params={})
    finally:
        session.close()

    assert raised.value.product == "jira"


@pytest.mark.parametrize(
    "payload",
    [
        gzip.compress(b"x" * 100_000)[:32],
        gzip.compress(b"x" * 100_000)[:-8],
    ],
    ids=["truncated-member", "missing-trailer"],
)
def test_download_to_file_rejects_incomplete_gzip(server, tmp_path, payload):
    state, base = server
    state.body = payload
    state.headers = {
        "Content-Type": "application/octet-stream",
        "Content-Encoding": "gzip",
    }
    destination = tmp_path / "attachment.bin"

    with pytest.raises((sdk.SdkRequestError, AtlaWireError)):
        _download(base, destination)

    assert not destination.exists()
    _assert_no_staging(tmp_path)


def test_download_to_file_reports_a_short_identity_body_as_a_transport_error(
    server, tmp_path
):
    """A 200 cut before its Content-Length is one generic transport error."""
    state, base = server
    state.body = b"known attachment bytes cut short"
    state.declared_length = len(state.body) + 16
    state.headers = {"Content-Type": BINARY_MEDIA}
    destination = tmp_path / "attachment.bin"

    with pytest.raises(sdk.SdkRequestError) as caught:
        _download(base, destination, path=BINARY_ROUTE)

    error = caught.value
    assert (error.status, error.code, error.classification) == (
        200,
        "transport_error",
        "transport",
    )
    assert (error.category, error.http_status) == ("transport", None)
    assert error.message == TRANSPORT_MESSAGE
    assert error.content_type == BINARY_MEDIA
    assert not destination.exists()
    _assert_no_staging(tmp_path)


def test_download_to_file_refuses_a_sign_in_page(server, tmp_path):
    """A login proxy's HTML form is not the requested attachment."""
    state, base = server
    state.body = (
        b"<!DOCTYPE html><html><head><title>Sign in</title></head><body>"
        b'<form><input name="os_username"><input type="password" '
        b'name="os_password"></form></body></html>'
    )
    state.headers = {"Content-Type": "text/html; charset=utf-8"}
    destination = tmp_path / "attachment.bin"

    with pytest.raises(sdk.SdkRequestError) as caught:
        _download(base, destination, path=BINARY_ROUTE)

    error = caught.value
    assert (error.status, error.code, error.classification) == (
        200,
        "login_page",
        "authentication",
    )
    assert "sign-in page" in error.message
    assert not destination.exists()
    _assert_no_staging(tmp_path)


def test_download_to_file_keeps_a_real_html_attachment(server, tmp_path):
    """Only a recognizable login form is refused; an HTML file is content."""
    state, base = server
    state.body = b"<html><body><h1>Report</h1><p>fixture</p></body></html>"
    state.headers = {"Content-Type": "text/html"}
    destination = tmp_path / "report.html"

    content_type, written, _ = _download(base, destination, path=BINARY_ROUTE)

    assert content_type == "text/html"
    assert written == len(state.body)
    assert destination.read_bytes() == state.body


def test_a_successful_publish_keeps_the_file_when_cleanup_fails(
    server, tmp_path, monkeypatch
):
    """Staging cleanup is best-effort; the published file is the contract."""
    state, base = server
    state.body = b"published bytes"
    state.headers = {"Content-Type": BINARY_MEDIA}
    destination = tmp_path / "attachment.bin"
    original_unlink = Path.unlink

    def refuse_staging_only(path, *args, **kwargs):
        if path.suffix == ".part":
            raise PermissionError("synthetic sharing violation")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", refuse_staging_only)

    content_type, written, _ = _download(base, destination)

    assert (content_type, written) == (BINARY_MEDIA, len(state.body))
    assert destination.read_bytes() == state.body
    assert list(tmp_path.glob(".*.part"))


def test_download_to_file_rejects_unsolicited_206(server, tmp_path):
    state, base = server
    state.status = 206
    state.body = b"partial"
    state.headers = {"Content-Type": "application/octet-stream"}
    destination = tmp_path / "attachment.bin"

    with pytest.raises((sdk.SdkRequestError, AtlaWireError)):
        _download(base, destination)

    assert not destination.exists()
    _assert_no_staging(tmp_path)


def test_download_to_file_does_not_clobber_an_existing_path(server, tmp_path):
    state, base = server
    state.body = b"new bytes"
    state.headers = {"Content-Type": "application/octet-stream"}
    destination = tmp_path / "attachment.bin"
    destination.write_bytes(b"original")

    with pytest.raises((sdk.SdkRequestError, AtlaWireError)):
        _download(base, destination)

    assert destination.read_bytes() == b"original"
    _assert_no_staging(tmp_path)


@pytest.mark.parametrize(
    ("body", "content_type", "refused"),
    [
        (CLEAN_BYTES + b" " + TOKEN.encode(), BINARY_MEDIA, True),
        (CLEAN_BYTES + b" " + PERCENT_TOKEN.encode(), BINARY_MEDIA, True),
        (CLEAN_BYTES + b" " + BASE64_TOKEN.encode(), BINARY_MEDIA, True),
        (CLEAN_BYTES, f'{BINARY_MEDIA}; note="{TOKEN}"', True),
        (CLEAN_BYTES, f'{BINARY_MEDIA}; note="{PERCENT_TOKEN}"', True),
        (CLEAN_BYTES, f'{BINARY_MEDIA}; note="{BASE64_TOKEN}"', True),
        (CLEAN_BYTES, BINARY_MEDIA, False),
    ],
    ids=[
        "body-literal",
        "body-percent",
        "body-base64",
        "media-literal",
        "media-percent",
        "media-base64",
        "clean",
    ],
)
def test_download_to_file_refuses_a_credential_echo_before_publication(
    server, tmp_path, body, content_type, refused
):
    """A successful file read never publishes or receipts an echoed bearer."""
    state, base = server
    state.body = body
    state.headers = {"Content-Type": content_type}
    destination = tmp_path / "attachment.bin"

    if refused:
        with pytest.raises(
            AtlaWireError, match="response contained the session bearer"
        ):
            _download(base, destination, path=BINARY_ROUTE)
        assert not destination.exists()
        _assert_no_staging(tmp_path)
        return

    receipt = _download(base, destination, path=BINARY_ROUTE)

    assert receipt == (
        BINARY_MEDIA,
        len(CLEAN_BYTES),
        hashlib.sha256(CLEAN_BYTES).hexdigest(),
    )
    assert destination.read_bytes() == CLEAN_BYTES
    _assert_no_staging(tmp_path)


def test_binary_read_cli_refuses_an_echo_without_a_receipt(server, tmp_path):
    state, base = server
    state.body = CLEAN_BYTES
    state.headers = {"Content-Type": ECHOED_MEDIA}
    destination = tmp_path / "attachment.bin"

    result = _invoke_binary_read(base, destination)

    assert result.exit_code == 1, result.output
    document = json.loads(result.stdout)
    assert document["ok"] is False
    assert document["error"]["code"] == "read_error"
    assert "response contained the session bearer" in document["error"]["message"]
    assert "data" not in document
    assert TOKEN not in result.output
    assert not destination.exists()
    _assert_no_staging(tmp_path)


def test_binary_read_cli_reports_a_short_identity_body_as_a_transport_error(
    server, tmp_path
):
    """The named command keeps its JSON envelope when the body is cut short."""
    state, base = server
    state.body = b"known attachment bytes cut short"
    state.declared_length = len(state.body) + 16
    state.headers = {"Content-Type": BINARY_MEDIA}
    destination = tmp_path / "attachment.bin"

    result = _invoke_binary_read(base, destination)

    assert result.stdout, "the named command must print its JSON envelope"
    assert result.exit_code == 1, result.output
    document = json.loads(result.stdout)
    error = document["error"]
    assert document["ok"] is False
    assert (error["status"], error["code"], error["classification"]) == (
        200,
        "transport_error",
        "transport",
    )
    assert error["message"] == TRANSPORT_MESSAGE
    assert "data" not in document
    assert TOKEN not in result.output
    assert not destination.exists()
    _assert_no_staging(tmp_path)


def test_request_json_rejects_a_gzip_member_missing_its_trailer(server):
    state, base = server
    state.body = gzip.compress(b'{"key": "DEMO-1"}')[:-8]
    state.headers = {"Content-Type": JSON, "Content-Encoding": "gzip"}

    with pytest.raises((sdk.SdkRequestError, AtlaWireError)):
        sdk.get_json(
            "jira", base, "/rest/api/2/myself", token=TOKEN, allow_http_loopback=True
        )


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("complete", [True, False], ids=["complete", "truncated"])
def test_typed_json_requires_a_complete_gzip_member(server, method, complete):
    """INTEGRITY-01: both typed verbs verify the gzip trailer before decoding."""
    state, base = server
    member = gzip.compress(b'{"key": "DEMO-1"}')
    state.body = member if complete else member[:-8]
    state.headers = {"Content-Type": JSON, "Content-Encoding": "gzip"}

    def read():
        with bearer_session(TOKEN) as session:
            if method == "GET":
                return get_json_object(
                    session, base + "/rest/api/2/issue/DEMO-1", params={}
                )
            return post_json_object(
                session, base + "/rest/api/2/issue/DEMO-1", body={"synthetic": True}
            )

    if complete:
        assert read() == {"key": "DEMO-1"}
    else:
        with pytest.raises(AtlaWireError) as caught:
            read()
        assert caught.value.category == "transport"


@pytest.mark.parametrize("literal", [b"1e999", b"-1e999", b"NaN", b"Infinity"])
def test_sdk_json_rejects_non_finite_numbers(server, literal):
    state, base = server
    state.body = b'{"value": ' + literal + b"}"
    state.headers = {"Content-Type": JSON}

    with pytest.raises((sdk.SdkRequestError, AtlaWireError)):
        sdk.get_json(
            "jira", base, "/rest/api/2/myself", token=TOKEN, allow_http_loopback=True
        )


def test_get_text_decodes_a_complete_gzip_member(server):
    state, base = server
    state.body = gzip.compress(b"hello\n")
    state.headers = {"Content-Type": "text/plain", "Content-Encoding": "gzip"}

    with bearer_session(TOKEN) as session:
        assert get_text(session, base + "/raw/a.txt", params={}) == "hello\n"


def test_get_text_rejects_a_truncated_gzip_member(server):
    state, base = server
    state.body = gzip.compress(b"hello\n")[:-8]
    state.headers = {"Content-Type": "text/plain", "Content-Encoding": "gzip"}

    with bearer_session(TOKEN) as session, pytest.raises(AtlaWireError):
        get_text(session, base + "/raw/a.txt", params={})


@pytest.mark.parametrize("literal", [b"1e999", b"-1e999", b"NaN", b"Infinity"])
def test_http_json_rejects_non_finite_numbers(server, literal):
    state, base = server
    state.body = b'{"value": ' + literal + b"}"
    state.headers = {"Content-Type": JSON}

    with bearer_session(TOKEN) as session, pytest.raises(AtlaWireError):
        get_json_object(session, base + "/rest/api/2/myself", params={})


def test_write_bytes_does_not_clobber_an_existing_path(tmp_path):
    destination = tmp_path / "attachment.bin"
    destination.write_bytes(b"original")

    with pytest.raises(AtlaWireError, match="already exists"):
        _write_bytes(str(destination), b"new bytes")

    assert destination.read_bytes() == b"original"
    assert list(tmp_path.glob(".*.part")) == []


def test_write_bytes_publishes_a_new_file(tmp_path):
    destination = tmp_path / "attachment.bin"

    receipt = _write_bytes(str(destination), b"new bytes")

    assert destination.read_bytes() == b"new bytes"
    assert receipt["bytes"] == len(b"new bytes")
    assert list(tmp_path.glob(".*.part")) == []


def test_write_bytes_reports_a_missing_parent_directory(tmp_path):
    destination = tmp_path / "missing" / "attachment.bin"

    with pytest.raises(AtlaWireError, match="Could not write the destination file"):
        _write_bytes(str(destination), b"new bytes")

    assert not (tmp_path / "missing").exists()
    assert list(tmp_path.rglob("*.part")) == []


def test_attachment_get_out_reports_a_local_staging_failure(server, tmp_path):
    state, base = server
    state.body = b"attachment-bytes"
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")

    result = CliRunner().invoke(
        cli,
        [
            "attachment-get",
            "AB/repo",
            "a1",
            "--out",
            str(blocker / "out.bin"),
            "--base-url",
            base,
            "--token-from-env",
            "--allow-http-loopback",
        ],
        env={"ATLAWIRE_BITBUCKET_URL": base, "ATLAWIRE_BITBUCKET_TOKEN": TOKEN},
    )

    assert result.exit_code == 1
    assert "Could not write the destination file." in result.stderr
    assert "Traceback" not in result.stderr


def test_sdk_error_body_drops_an_encoded_token():
    token = "synthetic-body-redaction-token"
    encoded = base64.b64encode(token.encode("utf-8")).decode("ascii")
    error = sdk.SdkRequestError(
        status=400,
        code="http_400",
        classification="client_error",
        message="HTTP 400: request failed.",
        body=f"rejected credential {encoded}",
        content_type="application/json",
        path="/rest/api/2/role",
        product="jira",
    )

    document = error.to_dict(product="jira", token=token)

    assert document["error"]["body"] == "[REDACTED]"
    assert encoded not in str(document)


def test_sdk_error_body_drops_a_json_escaped_token():
    token = "synthetic-body-redaction-token"
    escaped = token.replace("t", chr(92) + "u0074", 1)
    body = '{"errorMessages":["' + escaped + '"]}'
    error = sdk.SdkRequestError(
        status=400,
        code="http_400",
        classification="client_error",
        message="HTTP 400: request failed.",
        body=body,
        content_type="application/json",
        path="/rest/api/2/role",
        product="jira",
    )

    document = error.to_dict(product="jira", token=token)

    assert document["error"]["body"] == "[REDACTED]"
    assert document["error"]["body_json"] is None
    assert token not in str(document)


def test_sdk_error_body_keeps_an_unrelated_excerpt():
    token = "synthetic-body-redaction-token"
    body = '{"errorMessages": ["Field is invalid."]}'
    error = sdk.SdkRequestError(
        status=400,
        code="http_400",
        classification="client_error",
        message="HTTP 400: request failed.",
        body=body,
        content_type="application/json",
        path="/rest/api/2/role",
        product="jira",
    )

    document = error.to_dict(product="jira", token=token)

    assert document["error"]["body"] == body


def _sdk_error(base):
    with pytest.raises(sdk.SdkRequestError) as caught:
        sdk.get_json(
            "jira",
            base,
            "/rest/api/2/myself",
            token=TOKEN,
            allow_http_loopback=True,
        )
    return caught.value


def test_sdk_http_error_refuses_an_escaped_body_and_media_echo(server):
    """SEC-01: no response-derived echo reaches either public field."""
    state, base = server
    escaped = TOKEN.replace("t", chr(92) + "u0074", 1)
    state.status = 400
    state.body = ('{"errorMessages":["' + escaped + '"]}').encode()
    state.headers = {"Content-Type": ECHOED_MEDIA}

    error = _sdk_error(base)

    assert (error.status, error.code, error.classification) == (
        400,
        "http_400",
        "client_error",
    )
    assert escaped not in (error.body or "")
    assert TOKEN not in (error.content_type or "")


def test_sdk_http_error_keeps_a_clean_body_and_media(server):
    """Negative control: a safe diagnostic keeps its excerpt and media type."""
    state, base = server
    body = '{"errorMessages": ["Field is invalid."]}'
    state.status = 400
    state.body = body.encode()
    state.headers = {"Content-Type": SAFE_JSON}

    error = _sdk_error(base)

    assert (error.status, error.code, error.classification) == (
        400,
        "http_400",
        "client_error",
    )
    assert error.body == body
    assert error.content_type == SAFE_JSON


def test_sdk_invalid_json_refuses_a_body_echo(server):
    """The decoding failure is a second response-backed exception branch."""
    state, base = server
    state.status = 200
    state.body = b"<html>rejected " + TOKEN.encode() + b"</html>"
    state.headers = {"Content-Type": SAFE_JSON}

    error = _sdk_error(base)

    assert (error.status, error.code, error.classification) == (
        200,
        "invalid_response",
        "invalid_response",
    )
    assert (error.category, error.http_status) == ("upstream", 200)
    assert TOKEN not in (error.body or "")


def test_sdk_truncated_escaped_body_is_hidden(server):
    """A truncated excerpt cannot be parsed, so an escaped echo must not survive."""
    state, base = server
    escaped = TOKEN.replace("t", chr(92) + "u0074", 1)
    state.status = 400
    state.body = (
        '{"errorMessages":["' + escaped + '"],"padding":"' + "x" * 9000 + '"}'
    ).encode()
    state.headers = {"Content-Type": SAFE_JSON}

    error = _sdk_error(base)

    assert (error.status, error.code, error.classification) == (
        400,
        "http_400",
        "client_error",
    )
    assert error.body_truncated is True
    assert escaped not in (error.body or "")
    assert TOKEN not in (error.body or "")
    assert TOKEN not in str(error)
    assert error.content_type == SAFE_JSON


def test_api_get_error_json_refuses_a_media_echo(server):
    """The CLI contract owns the shape; this case owns the leaked header."""
    state, base = server
    body = '{"errorMessages": ["Field is invalid."]}'
    state.status = 400
    state.body = body.encode()
    state.headers = {"Content-Type": ECHOED_MEDIA}

    result = CliRunner().invoke(
        cli,
        [
            "api-get",
            "jira",
            "/rest/api/2/myself",
            "--base-url",
            base,
            "--token-from-env",
            "--allow-http-loopback",
        ],
        env={"ATLAWIRE_JIRA_URL": base, "ATLAWIRE_JIRA_TOKEN": TOKEN},
    )

    assert result.exit_code == 1, result.output
    error = json.loads(result.stdout)["error"]
    assert (error["status"], error["code"], error["classification"]) == (
        400,
        "http_400",
        "client_error",
    )
    assert error["body"] == body
    assert TOKEN not in (error["content_type"] or "")
    assert TOKEN not in result.stdout
    assert TOKEN not in result.stderr
