"""jira.attachment.content: direct download and the Server 8.22 404 fallback."""

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from click.testing import CliRunner

from atlawire import sdk
from atlawire.cli import cli
from atlawire.http import AtlaWireError
from atlawire.operations import read_binary

TOKEN = "synthetic-attachment-fallback-token"
CONTENT = b"attachment\x00bytes"
CONTENT_PATH = "/rest/api/2/attachment/1/content"
METADATA_PATH = "/rest/api/2/attachment/1"
SECURE_PATH = "/secure/attachment/1/1_report.txt"
CONTENT_TYPE = "application/octet-stream"
JSON = "application/json"


class _State:
    def __init__(self) -> None:
        self.routes: dict[str, tuple[int, str, bytes, int | None]] = {}
        self.paths: list[str] = []


def _reply(
    status: int = 200,
    body: bytes = b"",
    media: str = JSON,
    declared_length: int | None = None,
) -> tuple[int, str, bytes, int | None]:
    return status, media, body, declared_length


def _metadata(base: str, *, identifier: str = "1", **overrides) -> bytes:
    document = {
        "id": identifier,
        "size": len(CONTENT),
        "content": f"{base}{SECURE_PATH}",
    }
    document.update(overrides)
    return json.dumps(document).encode()


@pytest.fixture
def server():
    state = _State()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def do_GET(self):
            state.paths.append(self.path)
            reply = state.routes.get(self.path)
            if reply is None:
                self.send_error(404)
                return
            status, media, body, declared = reply
            self.send_response(status)
            self.send_header("Content-Type", media)
            self.send_header(
                "Content-Length", str(declared if declared is not None else len(body))
            )
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.state = state
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield state, f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()


def _download(base, destination, *, attachment_id="1"):
    return sdk.download_jira_attachment_content(
        base,
        attachment_id,
        token=TOKEN,
        destination=destination,
        allow_http_loopback=True,
    )


def _cli(base, destination):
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


def _no_staging(directory: Path) -> None:
    assert list(directory.glob(".*.part")) == []


def test_a_direct_success_makes_one_request(server, tmp_path):
    state, base = server
    state.routes[CONTENT_PATH] = _reply(body=CONTENT, media=CONTENT_TYPE)
    destination = tmp_path / "attachment.bin"

    media, written, digest = _download(base, destination)

    assert state.paths == [CONTENT_PATH]
    assert media == CONTENT_TYPE
    assert destination.read_bytes() == CONTENT
    assert written == len(CONTENT)
    assert digest == hashlib.sha256(CONTENT).hexdigest()


def test_a_404_uses_metadata_then_the_advertised_same_origin_file(server, tmp_path):
    state, base = server
    state.routes[CONTENT_PATH] = _reply(404, b'{"error":"not found"}')
    state.routes[METADATA_PATH] = _reply(body=_metadata(base))
    state.routes[SECURE_PATH] = _reply(body=CONTENT, media=CONTENT_TYPE)
    destination = tmp_path / "attachment.bin"

    media, written, digest = _download(base, destination)

    assert state.paths == [CONTENT_PATH, METADATA_PATH, SECURE_PATH]
    assert media == CONTENT_TYPE
    assert destination.read_bytes() == CONTENT
    assert (written, digest) == (len(CONTENT), hashlib.sha256(CONTENT).hexdigest())


def test_a_403_is_not_retried_through_the_fallback(server, tmp_path):
    state, base = server
    state.routes[CONTENT_PATH] = _reply(403, b'{"error":"forbidden"}')

    with pytest.raises(sdk.SdkRequestError) as raised:
        _download(base, tmp_path / "attachment.bin")

    assert raised.value.status == 403
    assert state.paths == [CONTENT_PATH]


@pytest.mark.parametrize(
    ("name", "metadata"),
    [
        ("metadata-404", None),
        ("id-mismatch", {"identifier": "2"}),
        ("id-null", {"identifier": None}),
        ("size-missing", {"size": None}),
        ("content-missing", {"content": None}),
        (
            "foreign-origin",
            {"content": "https://elsewhere.example/secure/attachment/1/a.txt"},
        ),
        (
            "foreign-loopback-host",
            {"content": "http://localhost:1/secure/attachment/1/a.txt"},
        ),
    ],
)
def test_unusable_metadata_stops_before_the_file_request(
    server, tmp_path, name, metadata
):
    state, base = server
    state.routes[CONTENT_PATH] = _reply(404, b"{}")
    if metadata is None:
        state.routes[METADATA_PATH] = _reply(404, b"{}")
    elif "content" in metadata and metadata["content"] is None:
        state.routes[METADATA_PATH] = _reply(
            body=json.dumps({"id": "1", "size": len(CONTENT)}).encode()
        )
    else:
        values = dict(metadata)
        identifier = values.pop("identifier", "1")
        state.routes[METADATA_PATH] = _reply(
            body=_metadata(base, identifier=identifier, **values)
        )
    destination = tmp_path / "attachment.bin"

    with pytest.raises(AtlaWireError):
        _download(base, destination)

    assert state.paths == [CONTENT_PATH, METADATA_PATH]
    assert not destination.exists()
    _no_staging(tmp_path)


@pytest.mark.parametrize(
    "suffix",
    [
        "..",
        ".",
        "",
        "a/b",
        "%2e%2e",
        "%2E%2E%2Fsecret",
        "a%5Cb",
        "a%3Fb",
        "a%23b",
        "%252e%252e",
        "a%00b",
    ],
    ids=[
        "dot-dot",
        "dot",
        "empty",
        "slash",
        "encoded-dot-dot",
        "encoded-traversal",
        "encoded-backslash",
        "encoded-question",
        "encoded-fragment",
        "double-encoded-traversal",
        "encoded-nul",
    ],
)
def test_an_unsafe_advertised_name_stops_before_the_file_request(
    server, tmp_path, suffix
):
    state, base = server
    state.routes[CONTENT_PATH] = _reply(404, b"{}")
    state.routes[METADATA_PATH] = _reply(
        body=_metadata(base, content=f"{base}/secure/attachment/1/{suffix}")
    )
    destination = tmp_path / "attachment.bin"

    with pytest.raises(AtlaWireError):
        _download(base, destination)

    assert state.paths == [CONTENT_PATH, METADATA_PATH]
    assert not destination.exists()


def test_metadata_without_id_uses_the_same_origin_self_link(server, tmp_path):
    """Jira 8.22 omits ``id``; its own ``self`` link still names the attachment."""
    state, base = server
    state.routes[CONTENT_PATH] = _reply(404, b"{}")
    state.routes[METADATA_PATH] = _reply(
        body=json.dumps(
            {
                "self": f"{base}{METADATA_PATH}",
                "size": len(CONTENT),
                "content": f"{base}{SECURE_PATH}",
            }
        ).encode()
    )
    state.routes[SECURE_PATH] = _reply(body=CONTENT, media=CONTENT_TYPE)
    destination = tmp_path / "attachment.bin"

    _media, written, digest = _download(base, destination)

    assert destination.read_bytes() == CONTENT
    assert (written, digest) == (len(CONTENT), hashlib.sha256(CONTENT).hexdigest())
    assert state.paths == [CONTENT_PATH, METADATA_PATH, SECURE_PATH]


@pytest.mark.parametrize(
    "case",
    ["absent", "foreign", "other-port", "wrong-id", "wrong-context", "query"],
)
def test_metadata_without_a_usable_identity_is_refused(server, tmp_path, case):
    state, base = server
    state.routes[CONTENT_PATH] = _reply(404, b"{}")
    self_link = {
        "absent": None,
        "foreign": "https://elsewhere.example/rest/api/2/attachment/1",
        "other-port": "http://127.0.0.1:1/rest/api/2/attachment/1",
        "wrong-id": f"{base}/rest/api/2/attachment/2",
        "wrong-context": f"{base}/other/rest/api/2/attachment/1",
        "query": f"{base}{METADATA_PATH}?x=1",
    }[case]
    document = {
        "self": self_link,
        "size": len(CONTENT),
        "content": f"{base}{SECURE_PATH}",
    }
    state.routes[METADATA_PATH] = _reply(body=json.dumps(document).encode())
    state.routes[SECURE_PATH] = _reply(body=CONTENT, media=CONTENT_TYPE)

    with pytest.raises(AtlaWireError):
        _download(base, tmp_path / "attachment.bin")

    assert state.paths == [CONTENT_PATH, METADATA_PATH]


def test_a_404_with_a_truncated_error_body_still_falls_back(server, tmp_path):
    """The 404 status is authoritative once headers arrive.

    A diagnostic body cut by the connection does not turn a readable attachment
    into a failure; the fallback metadata and file checks still decide.
    """
    state, base = server
    state.routes[CONTENT_PATH] = _reply(404, b'{"error":', declared_length=100)
    state.routes[METADATA_PATH] = _reply(body=_metadata(base))
    state.routes[SECURE_PATH] = _reply(body=CONTENT, media=CONTENT_TYPE)
    destination = tmp_path / "attachment.bin"

    _media, written, digest = _download(base, destination)

    assert destination.read_bytes() == CONTENT
    assert (written, digest) == (len(CONTENT), hashlib.sha256(CONTENT).hexdigest())
    assert state.paths == [CONTENT_PATH, METADATA_PATH, SECURE_PATH]


def test_a_zero_byte_attachment_is_published(server, tmp_path):
    """Empty attachments are valid; the receipt carries the empty digest."""
    state, base = server
    state.routes[CONTENT_PATH] = _reply(404, b"{}")
    state.routes[METADATA_PATH] = _reply(
        body=_metadata(
            base,
            size=0,
            content=f"{base}/secure/attachment/1/empty.bin",
        )
    )
    state.routes["/secure/attachment/1/empty.bin"] = _reply(
        body=b"", media=CONTENT_TYPE
    )
    destination = tmp_path / "attachment.bin"

    _media, written, digest = _download(base, destination)

    assert destination.read_bytes() == b""
    assert written == 0
    assert digest == hashlib.sha256(b"").hexdigest()


def test_a_raw_control_in_the_advertised_url_is_refused(server, tmp_path):
    """A literal tab would be stripped by urlsplit and request another name."""
    state, base = server
    state.routes[CONTENT_PATH] = _reply(404, b"{}")
    state.routes[METADATA_PATH] = _reply(
        body=_metadata(base, content=f"{base}/secure/attachment/1/a\tb.txt")
    )
    state.routes[SECURE_PATH] = _reply(body=CONTENT, media=CONTENT_TYPE)
    destination = tmp_path / "attachment.bin"

    with pytest.raises(AtlaWireError):
        _download(base, destination)

    assert state.paths == [CONTENT_PATH, METADATA_PATH]
    assert not destination.exists()


def test_a_self_link_must_match_the_deployment_context():
    """Same origin is not enough: the link must use the saved context path."""
    base = "https://jira.example.com/jira"

    assert sdk._metadata_identity_matches(
        base,
        "7",
        {"self": "https://jira.example.com/jira/rest/api/2/attachment/7"},
    )
    assert not sdk._metadata_identity_matches(
        base,
        "7",
        {"self": "https://jira.example.com/other/rest/api/2/attachment/7"},
    )
    assert not sdk._metadata_identity_matches(
        base,
        "7",
        {"self": "https://jira.example.com/rest/api/2/attachment/7"},
    )


def test_a_wrong_id_is_not_rescued_by_a_correct_self_link(server, tmp_path):
    state, base = server
    state.routes[CONTENT_PATH] = _reply(404, b"{}")
    state.routes[METADATA_PATH] = _reply(
        body=json.dumps(
            {
                "id": "2",
                "self": f"{base}{METADATA_PATH}",
                "size": len(CONTENT),
                "content": f"{base}{SECURE_PATH}",
            }
        ).encode()
    )
    state.routes[SECURE_PATH] = _reply(body=CONTENT, media=CONTENT_TYPE)

    with pytest.raises(AtlaWireError):
        _download(base, tmp_path / "attachment.bin")

    assert state.paths == [CONTENT_PATH, METADATA_PATH]


def test_metadata_is_read_without_retry_after_a_transient_status(server, tmp_path):
    """The approved fallback ceiling stays at three requests, so no retry loop."""
    state, base = server
    state.routes[CONTENT_PATH] = _reply(404, b"{}")
    state.routes[METADATA_PATH] = _reply(503, b"{}")

    with pytest.raises(AtlaWireError):
        _download(base, tmp_path / "attachment.bin")

    assert state.paths == [CONTENT_PATH, METADATA_PATH]


def test_a_token_echo_in_metadata_stops_before_the_file_request(server, tmp_path):
    state, base = server
    state.routes[CONTENT_PATH] = _reply(404, b"{}")
    state.routes[METADATA_PATH] = _reply(body=_metadata(base, note=TOKEN))

    with pytest.raises(AtlaWireError):
        _download(base, tmp_path / "attachment.bin")

    assert state.paths == [CONTENT_PATH, METADATA_PATH]


def test_an_interrupted_fallback_body_publishes_nothing(server, tmp_path):
    state, base = server
    state.routes[CONTENT_PATH] = _reply(404, b"{}")
    state.routes[METADATA_PATH] = _reply(body=_metadata(base))
    state.routes[SECURE_PATH] = _reply(
        body=CONTENT[:4], media=CONTENT_TYPE, declared_length=len(CONTENT)
    )
    destination = tmp_path / "attachment.bin"

    with pytest.raises((sdk.SdkRequestError, AtlaWireError)):
        _download(base, destination)

    assert not destination.exists()
    _no_staging(tmp_path)


def test_a_missing_fallback_file_keeps_the_http_status(server, tmp_path):
    state, base = server
    state.routes[CONTENT_PATH] = _reply(404, b"{}")
    state.routes[METADATA_PATH] = _reply(body=_metadata(base))
    destination = tmp_path / "attachment.bin"

    with pytest.raises(sdk.SdkRequestError) as raised:
        _download(base, destination)

    assert raised.value.status == 404
    assert state.paths == [CONTENT_PATH, METADATA_PATH, SECURE_PATH]


def test_an_existing_destination_makes_no_request(server, tmp_path):
    state, _base = server
    destination = tmp_path / "attachment.bin"
    destination.write_bytes(b"keep")

    with pytest.raises(AtlaWireError):
        _download(_base, destination)

    assert state.paths == []
    assert destination.read_bytes() == b"keep"


def test_cli_and_python_share_the_fallback_contract(server, tmp_path):
    state, base = server
    state.routes[CONTENT_PATH] = _reply(404, b"{}")
    state.routes[METADATA_PATH] = _reply(body=_metadata(base))
    state.routes[SECURE_PATH] = _reply(body=CONTENT, media=CONTENT_TYPE)
    cli_target = tmp_path / "cli.bin"
    python_target = tmp_path / "python.bin"

    result = _cli(base, cli_target)
    python_receipt = read_binary(
        "jira.attachment.content",
        base,
        token=TOKEN,
        arguments={"id": "1"},
        destination=str(python_target),
        allow_http_loopback=True,
    )

    assert result.exit_code == 0, result.output
    document = json.loads(result.output)
    assert document["ok"] is True
    assert document["data"]["sha256"] == hashlib.sha256(CONTENT).hexdigest()
    assert document["data"]["bytes"] == len(CONTENT)
    assert python_receipt["sha256"] == document["data"]["sha256"]
    assert cli_target.read_bytes() == python_target.read_bytes() == CONTENT
    assert state.paths == [
        CONTENT_PATH,
        METADATA_PATH,
        SECURE_PATH,
        CONTENT_PATH,
        METADATA_PATH,
        SECURE_PATH,
    ]


def test_the_fallback_requires_the_requested_attachment_id(server, tmp_path):
    state, base = server

    with pytest.raises(AtlaWireError):
        _download(base, tmp_path / "attachment.bin", attachment_id="../2")

    assert state.paths == []


def test_a_context_path_is_preserved_and_its_absence_is_refused():
    base = "https://jira.example.com/jira"

    assert (
        sdk._same_origin_attachment_path(
            base, "7", "https://jira.example.com:443/jira/secure/attachment/7/a.txt"
        )
        == "/secure/attachment/7/a.txt"
    )
    for advertised in (
        "https://jira.example.com/secure/attachment/7/a.txt",
        "https://jira.example.com/other/secure/attachment/7/a.txt",
        "https://jira.example.com/jira/secure/attachment/8/a.txt",
        "https://jira.example.com/jira/secure/attachment/7/a.txt?download=1",
        "https://jira.example.com/jira/secure/attachment/7/a.txt#frag",
        "https://user@jira.example.com/jira/secure/attachment/7/a.txt",
    ):
        with pytest.raises(AtlaWireError):
            sdk._same_origin_attachment_path(base, "7", advertised)


def test_a_unicode_advertised_name_is_accepted():
    """A name is checked after decoding; percent-encoded UTF-8 stays usable."""
    base = "https://jira.example.com"

    assert (
        sdk._same_origin_attachment_path(
            base,
            "3",
            "https://jira.example.com/secure/attachment/3/%D0%BE%D1%82%D1%87%D1%91%D1%82.pdf",
        )
        == "/secure/attachment/3/%D0%BE%D1%82%D1%87%D1%91%D1%82.pdf"
    )
