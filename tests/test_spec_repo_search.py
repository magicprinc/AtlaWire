"""Cross-repository search against a loopback Bitbucket with two repositories."""

import io
import json
import struct
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest
from click.testing import CliRunner

from atlawire import repo_scan, repo_search
from atlawire.cli import cli
from atlawire.http import AtlaWireError
from atlawire.repo_search import search_repositories

TOKEN = "synthetic-repo-search-token"
SHA = "a" * 40
PREFIX = "/rest/api/1.0/projects/PRJ/repos"

FILES = {
    "alpha": {"src/A.java": "class Alpha {\n  int needle;\n}\n"},
    "beta": {"src/B.java": "// nothing\n", "src/C.java": "int needle = 1;\n"},
}


def _zip(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in entries.items():
            archive.writestr(name, text)
    return buffer.getvalue()


class _State:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.fail_raw: str | None = None
        self.archive_override: bytes | None = None
        self.archive_bytes: bytes | None = None
        self.index_hit_lines = [2]


@pytest.fixture
def server():
    state = _State()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def do_POST(self):
            state.calls.append(f"POST {urlsplit(self.path).path}")
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            body = json.dumps(
                {
                    "code": {
                        "isLastPage": True,
                        "values": [
                            {
                                "file": "src/A.java",
                                "repository": {
                                    "project": {"key": "PRJ"},
                                    "slug": "alpha",
                                },
                                "hitCount": len(state.index_hit_lines),
                                "hitContexts": [
                                    [
                                        {"line": line, "text": "int <em>needle</em>;"}
                                        for line in state.index_hit_lines
                                    ]
                                ],
                            }
                        ],
                    }
                }
            ).encode()
            self._send("application/json", body)

        def do_GET(self):
            parsed = urlsplit(self.path)
            path = parsed.path
            state.calls.append(path)
            slug = self._slug(path)
            if path == PREFIX:
                self._json(
                    {
                        "values": [{"slug": name, "name": name} for name in FILES],
                        "isLastPage": True,
                        "start": 0,
                        "size": len(FILES),
                        "limit": 100,
                    }
                )
            elif path == f"{PREFIX}/{slug}/branches/default":
                self._json({"latestCommit": SHA, "id": "main"})
            elif path == f"{PREFIX}/{slug}/files":
                self._json(
                    {
                        "values": list(FILES[slug]),
                        "isLastPage": True,
                        "start": 0,
                        "size": len(FILES[slug]),
                        "limit": 100,
                    }
                )
            elif path == f"{PREFIX}/{slug}/archive":
                payload = state.archive_bytes
                if payload is None:
                    payload = _zip(state.archive_override or dict(FILES[slug]))
                self._send("application/zip", payload)
            elif path.startswith(f"{PREFIX}/{slug}/raw/"):
                name = path.split("/raw/", 1)[1]
                if state.fail_raw == slug:
                    self.send_error(500)
                    return
                self._send("text/plain", FILES[slug][name].encode())
            else:
                self.send_error(404)

        def _slug(self, path):
            tail = path[len(PREFIX) + 1 :]
            return tail.split("/", 1)[0]

        def _json(self, value):
            self._send("application/json", json.dumps(value).encode())

        def _send(self, content_type, body):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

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


def _search(base, **kwargs):
    return search_repositories(
        base,
        "needle",
        token=TOKEN,
        project="PRJ",
        engine="bytes",
        allow_http_loopback=True,
        **kwargs,
    )


def test_bytes_engine_finds_matches_across_repositories(server):
    _state, base = server

    result = _search(base)

    assert result["status"] == "complete"
    assert result["complete"] is True
    assert sorted(
        (row["repo"], row["path"], row["line"]) for row in result["rows"]
    ) == [
        ("PRJ/alpha", "src/A.java", 2),
        ("PRJ/beta", "src/C.java", 1),
    ]
    assert result["repositories_scanned"] == 2
    assert result["files_eligible"] == 3


def test_archive_fetch_uses_one_request_per_repository(server):
    state, base = server
    files_calls = len(_search(base)["rows"])

    state.calls.clear()
    archived = _search(base, fetch="archive")

    assert files_calls == 2
    assert [call for call in state.calls if call.endswith("/archive")] == [
        f"{PREFIX}/alpha/archive",
        f"{PREFIX}/beta/archive",
    ]
    assert [row["path"] for row in archived["rows"]] == ["src/A.java", "src/C.java"]


def _corrupt_entry(data, name):
    """Flip one byte of a stored entry so its CRC no longer matches."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo(name)
    name_length = struct.unpack_from("<H", data, info.header_offset + 26)[0]
    extra_length = struct.unpack_from("<H", data, info.header_offset + 28)[0]
    start = info.header_offset + 30 + name_length + extra_length
    corrupted = bytearray(data)
    corrupted[start] ^= 0xFF
    return bytes(corrupted)


def _deflated_zip(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in entries.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def _reserved_deflate(data, name):
    """Mark the first DEFLATE block of an entry with the reserved type."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo(name)
    name_length = struct.unpack_from("<H", data, info.header_offset + 26)[0]
    extra_length = struct.unpack_from("<H", data, info.header_offset + 28)[0]
    start = info.header_offset + 30 + name_length + extra_length
    corrupted = bytearray(data)
    corrupted[start] = (corrupted[start] & 0xF8) | 0x07
    return bytes(corrupted)


def _corrupt_local_name(data, name):
    """Keep the central name valid but make the local UTF-8 name undecodable."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo(name)
    corrupted = bytearray(data)
    corrupted[info.header_offset + 30] = 0xFF
    return bytes(corrupted)


def _corrupt_central_name(data, name):
    """Make the central-directory UTF-8 name undecodable at construction."""
    encoded = name.encode("utf-8")
    offset = data.find(b"PK\x01\x02")
    while offset != -1:
        length = struct.unpack_from("<H", data, offset + 28)[0]
        if data[offset + 46 : offset + 46 + length] == encoded:
            corrupted = bytearray(data)
            corrupted[offset + 46] = 0xFF
            return bytes(corrupted)
        offset = data.find(b"PK\x01\x02", offset + 4)
    raise AssertionError("central directory entry not found")


def test_an_undecodable_central_zip_name_is_a_bounded_error(server):
    state, base = server
    data = _zip({"src/A.java": "needle\n", "Caf\u00e9.java": "needle\n"})
    state.archive_bytes = _corrupt_central_name(data, "Caf\u00e9.java")

    with pytest.raises(AtlaWireError, match="zip repository archive"):
        _search(base, fetch="archive")


def test_an_undecodable_local_zip_name_is_a_bounded_error(server):
    state, base = server
    data = _zip({"src/A.java": "needle\n", "Caf\u00e9.java": "needle\n"})
    state.archive_bytes = _corrupt_local_name(data, "Caf\u00e9.java")

    with pytest.raises(AtlaWireError, match="unreadable entry"):
        _search(base, fetch="archive")


def test_a_deflate_error_in_an_archive_entry_is_bounded(server):
    """A reserved DEFLATE block raises zlib.error before the CRC check."""
    state, base = server
    data = _deflated_zip({"src/A.java": "needle\n", "src/B.java": "needle\n"})
    state.archive_bytes = _reserved_deflate(data, "src/B.java")

    with pytest.raises(AtlaWireError, match="unreadable entry"):
        _search(base, fetch="archive")


def test_repo_search_cli_reports_a_deflate_error_without_a_traceback(server):
    state, base = server
    data = _deflated_zip({"src/A.java": "needle\n", "src/B.java": "needle\n"})
    state.archive_bytes = _reserved_deflate(data, "src/B.java")

    result = CliRunner().invoke(
        cli,
        [
            "repo-search",
            "needle",
            "--project",
            "PRJ",
            "--engine",
            "bytes",
            "--fetch",
            "archive",
            "--base-url",
            base,
            "--token-from-env",
            "--allow-http-loopback",
        ],
        env={"ATLAWIRE_BITBUCKET_URL": base, "ATLAWIRE_BITBUCKET_TOKEN": TOKEN},
    )

    assert result.exit_code == 1
    assert "unreadable entry" in result.output
    assert "Traceback" not in result.output


def test_repo_search_cli_reports_a_central_name_error_without_a_traceback(server):
    state, base = server
    data = _zip({"src/A.java": "needle\n", "Caf\u00e9.java": "needle\n"})
    state.archive_bytes = _corrupt_central_name(data, "Caf\u00e9.java")

    result = CliRunner().invoke(
        cli,
        [
            "repo-search",
            "needle",
            "--project",
            "PRJ",
            "--engine",
            "bytes",
            "--fetch",
            "archive",
            "--base-url",
            base,
            "--token-from-env",
            "--allow-http-loopback",
        ],
        env={"ATLAWIRE_BITBUCKET_URL": base, "ATLAWIRE_BITBUCKET_TOKEN": TOKEN},
    )

    assert result.exit_code == 1
    assert "zip repository archive" in result.output
    assert "Traceback" not in result.output


def test_a_corrupt_archive_entry_is_a_bounded_error(server):
    """A CRC failure on a later entry must not escape as a traceback."""
    state, base = server
    data = _zip({"src/A.java": "needle\n", "src/B.java": "needle\n"})
    state.archive_bytes = _corrupt_entry(data, "src/B.java")

    with pytest.raises(AtlaWireError, match="unreadable entry"):
        _search(base, fetch="archive")


def test_archive_rejects_an_unsafe_entry_name(server):
    state, base = server
    state.archive_override = {"../escape.txt": "needle"}

    with pytest.raises(AtlaWireError, match="unsafe entry"):
        _search(base, fetch="archive")


def test_repository_budget_caps_the_walk_and_reports_it(server):
    _state, base = server

    result = _search(base, max_repos=1)

    assert result["repositories_scanned"] == 1
    assert result["repositories_total"] == 2
    assert result["truncated"] is True
    assert result["complete"] is False


def test_workers_merge_in_repository_order(server):
    _state, base = server

    sequential = _search(base, workers=1)
    parallel = _search(base, workers=2)

    assert [row["repo"] for row in parallel["rows"]] == [
        row["repo"] for row in sequential["rows"]
    ]


def test_a_later_read_failure_returns_no_partial_rows(server):
    state, base = server
    state.fail_raw = "beta"

    with pytest.raises(AtlaWireError):
        _search(base)


def test_index_engine_makes_one_search_request(server):
    state, base = server

    result = search_repositories(
        base,
        "needle",
        token=TOKEN,
        project="PRJ",
        engine="index",
        allow_http_loopback=True,
    )

    assert [call for call in state.calls if call.startswith("POST ")] == [
        "POST /rest/search/latest/search"
    ]
    assert result["engine"] == "index"
    assert result["rows"][0]["path"] == "src/A.java"
    assert result["rows"][0]["line"] == 2


@pytest.mark.parametrize(("limit", "truncated"), [(2, True), (3, False)])
def test_index_engine_distinguishes_clipped_lines_from_an_exact_fit(
    server, limit, truncated
):
    state, base = server
    state.index_hit_lines = [2, 4, 6]

    result = search_repositories(
        base,
        "needle",
        token=TOKEN,
        project="PRJ",
        engine="index",
        limit=limit,
        allow_http_loopback=True,
    )

    assert [row["line"] for row in result["rows"]] == [2, 4, 6][:limit]
    assert result["truncated"] is truncated
    assert result["complete"] is not truncated
    assert result["status"] == ("truncated" if truncated else "complete")


def test_auto_uses_index_for_a_literal_and_bytes_for_a_regex(server):
    _state, base = server

    literal = search_repositories(
        base, "needle", token=TOKEN, project="PRJ", allow_http_loopback=True
    )
    regex = search_repositories(
        base, "needle.*", token=TOKEN, project="PRJ", allow_http_loopback=True
    )

    assert literal["engine"] == "index"
    assert regex["engine"] == "bytes"


def test_index_engine_rejects_archive_fetch(server):
    _state, base = server

    with pytest.raises(AtlaWireError, match="archive fetch"):
        search_repositories(
            base,
            "needle",
            token=TOKEN,
            project="PRJ",
            engine="index",
            fetch="archive",
            allow_http_loopback=True,
        )


def test_the_hard_row_cap_reports_the_scan_as_incomplete(server, monkeypatch):
    """A cap that stops before later files must not claim a complete result."""
    _state, base = server
    monkeypatch.setitem(
        FILES,
        "alpha",
        {
            "src/Big.java": "needle\n" * 1000,
            "src/After.java": "needle\n",
        },
    )

    result = _search(base, limit=1000, repo_glob="PRJ/alpha")

    assert result["status"] == "truncated"
    assert result["truncated"] is True
    assert result["complete"] is False
    assert result["files_scanned"] == 1
    assert result["files_eligible"] == 2


def test_the_byte_budget_is_shared_across_repositories(server):
    """A call-wide cap never exceeds the limit and says so when it cuts."""
    _state, base = server

    result = _search(base, max_bytes=40)

    assert result["budget"]["bytes"] <= 40
    assert result["truncated"] is True
    assert result["budget"]["exhausted"] is True
    assert result["complete"] is False
    assert [row["repo"] for row in result["rows"]] == ["PRJ/alpha"]


def test_the_byte_budget_keeps_rows_found_before_the_cut(server, monkeypatch):
    """The byte budget is a cap: keep earlier rows and report the cut."""
    _state, base = server
    monkeypatch.setitem(
        FILES,
        "alpha",
        {"src/Small.java": "needle\n", "src/Large.java": "x" * 100},
    )

    result = _search(base, max_bytes=50, repo_glob="PRJ/alpha")

    assert [row["path"] for row in result["rows"]] == ["src/Small.java"]
    assert result["files_scanned"] == 1
    assert result["files_eligible"] == 2
    assert result["truncated"] is True
    assert result["complete"] is False
    assert result["budget"]["exhausted"] is True


@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("fetch", ["files", "archive"])
@pytest.mark.parametrize("cap", [850, 1200])
def test_file_and_archive_accounting_is_shared_after_reading(
    server, monkeypatch, fetch, workers, cap
):
    state, base = server
    text = "needle\n" + "x" * 593
    for name in ("alpha", "beta"):
        monkeypatch.setitem(FILES, name, {"src/Probe.java": text})

    result = _search(base, fetch=fetch, workers=workers, max_bytes=cap)

    accepted = cap // 600
    assert result["budget"]["bytes"] == 600 * accepted
    assert result["budget"]["exhausted"] is (accepted == 1)
    assert result["complete"] is (accepted == 2)
    assert result["files_scanned"] == len(result["rows"]) == accepted
    route = "/archive" if fetch == "archive" else "/raw/src/Probe.java"
    assert sorted(call for call in state.calls if call.endswith(route)) == [
        f"{PREFIX}/alpha{route}",
        f"{PREFIX}/beta{route}",
    ]


def test_the_hard_row_cap_detects_more_matches_in_one_file(server, monkeypatch):
    """An exact 1000-row page must not hide a 1001st match in the same file."""
    _state, base = server
    monkeypatch.setitem(FILES, "alpha", {"src/Big.java": "needle\n" * 1001})

    result = _search(base, limit=1000, repo_glob="PRJ/alpha")

    assert result["status"] == "truncated"
    assert result["truncated"] is True
    assert result["complete"] is False
    assert len(result["rows"]) == 1000


def test_a_deadline_expiring_during_the_last_read_is_a_timeout(monkeypatch):
    """A read that consumes the remaining budget must not count as scanned."""
    now = [0.0]
    monkeypatch.setattr(repo_search, "_monotonic", lambda: now[0])
    monkeypatch.setattr(
        repo_search, "list_repository_files", lambda *a, **k: ["a.java"]
    )

    def read(*args, **kwargs):
        now[0] = 10.0
        return "needle\n"

    monkeypatch.setattr(repo_search, "read_repository_file_in_session", read)

    outcome = repo_search._scan_files(
        "https://example.invalid",
        "AB/repo",
        "0" * 40,
        "needle",
        token=TOKEN,
        path_glob=None,
        ignore_case=True,
        regex_timeout_s=1.0,
        max_files=10,
        byte_budget=repo_search._ByteBudget(1000),
        deadline=5.0,
        allow_http_loopback=True,
    )

    assert outcome.timed_out is True
    assert outcome.files_scanned == 0


def test_the_index_page_cap_is_reported_as_incomplete(monkeypatch):
    """The index accepts at most 999 rows, so limit 1000 can still be capped."""
    rows = [
        {
            "project": "PRJ",
            "repository": "alpha",
            "file": f"src/F{i}.java",
            "hitCount": 1,
            "matchEvidence": "highlight",
            "hits": [{"line": 1, "text": "needle"}],
            "context": [],
        }
        for i in range(999)
    ]
    monkeypatch.setattr(repo_search, "search_code", lambda *a, **k: rows)

    result = search_repositories(
        "https://example.invalid",
        "needle",
        token=TOKEN,
        engine="index",
        limit=1000,
    )

    assert result["truncated"] is True
    assert result["complete"] is False


def test_an_enumeration_page_cap_is_reported_as_truncated(monkeypatch):
    """A repository listing cut by max_pages must not look complete."""
    monkeypatch.setattr(
        repo_search,
        "_repository_targets",
        lambda *a, **k: ([], "Bitbucket page limit reached"),
    )

    result = search_repositories(
        "https://example.invalid",
        "needle",
        token=TOKEN,
        engine="bytes",
        fetch="files",
    )

    assert result["status"] == "truncated"
    assert result["truncated"] is True
    assert result["complete"] is False
    assert result["budget"]["exhausted"] is True


def test_index_context_lines_are_leads_not_matches(monkeypatch):
    """A row the plugin did not highlight is a file lead, not a match."""
    monkeypatch.setattr(
        repo_search,
        "search_code",
        lambda *a, **k: [
            {
                "project": "PRJ",
                "repository": "alpha",
                "file": "src/A.java",
                "hitCount": 0,
                "matchEvidence": "context-only",
                "hits": [],
                "context": [[{"line": 1, "text": "class Alpha {"}]],
            }
        ],
    )

    result = search_repositories(
        "https://example.invalid",
        "needle",
        token=TOKEN,
        engine="index",
    )

    assert result["rows"] == [
        {
            "repo": "PRJ/alpha",
            "path": "src/A.java",
            "line": None,
            "text": "",
            "text_truncated": False,
        }
    ]
    assert result["complete"] is True


def test_index_rows_do_not_promote_context_to_a_match(monkeypatch):
    """Highlighted hits stay matches even when the plugin also sends context."""
    monkeypatch.setattr(
        repo_search,
        "search_code",
        lambda *a, **k: [
            {
                "project": "PRJ",
                "repository": "alpha",
                "file": "src/A.java",
                "hitCount": 1,
                "matchEvidence": "highlight",
                "hits": [{"line": 2, "text": "int needle;"}],
                "context": [[{"line": 1, "text": "class Alpha {"}]],
            }
        ],
    )

    result = search_repositories(
        "https://example.invalid",
        "needle",
        token=TOKEN,
        engine="index",
    )

    assert [(row["line"], row["text"]) for row in result["rows"]] == [
        (2, "int needle;")
    ]


@pytest.mark.parametrize("option", ["path_glob", "ignore_case"])
def test_the_index_engine_refuses_a_filter_it_cannot_apply(server, option):
    """An explicit engine must not accept an option the plugin ignores."""
    _state, base = server
    arguments = {option: "*.java" if option == "path_glob" else False}

    with pytest.raises(AtlaWireError, match="index engine"):
        search_repositories(
            base,
            "needle",
            token=TOKEN,
            project="PRJ",
            engine="index",
            allow_http_loopback=True,
            **arguments,
        )


@pytest.mark.parametrize("option", ["path_glob", "ignore_case"])
def test_auto_routes_an_index_incompatible_option_to_bytes(server, option):
    """`auto` keeps the requested semantics instead of dropping the option."""
    state, base = server
    arguments = {option: "*.java" if option == "path_glob" else False}

    result = search_repositories(
        base,
        "needle",
        token=TOKEN,
        project="PRJ",
        allow_http_loopback=True,
        **arguments,
    )

    assert result["engine"] == "bytes"
    assert [call for call in state.calls if call.startswith("POST ")] == []


def test_index_limit_exactly_filled_is_complete(server):
    """One hit with limit 1 is the whole answer, not a truncated page."""
    _state, base = server

    result = search_repositories(
        base,
        "needle",
        token=TOKEN,
        project="PRJ",
        engine="index",
        limit=1,
        allow_http_loopback=True,
    )

    assert [row["line"] for row in result["rows"]] == [2]
    assert result["status"] == "complete"
    assert result["truncated"] is False


def test_an_expired_budget_sends_no_further_repository_request(server, monkeypatch):
    """Repositories past the deadline are not enumerated or opened."""
    state, base = server
    now = [0.0]
    real_match = repo_search._match_rows

    def match_then_expire(*args, **kwargs):
        rows = real_match(*args, **kwargs)
        now[0] = 2.0
        return rows

    monkeypatch.setattr(repo_search, "_monotonic", lambda: now[0])
    monkeypatch.setattr(repo_search, "_match_rows", match_then_expire)

    result = search_repositories(
        base,
        "needle",
        token=TOKEN,
        project="PRJ",
        engine="bytes",
        timeout_s=1.0,
        allow_http_loopback=True,
    )

    assert [row["path"] for row in result["rows"]] == ["src/A.java"]
    assert result["status"] == "timeout"
    assert result["truncated"] is True
    assert result["complete"] is False
    assert result["repositories_scanned"] == 1
    assert result["budget"]["repositories"] == 1
    assert [call for call in state.calls if "/beta/" in call] == []


def test_a_regex_cut_by_the_call_budget_keeps_earlier_hits(server, monkeypatch):
    """The shared budget is a timeout, not a regex failure that discards rows."""
    _state, base = server
    calls = []

    def helper(text, pattern, **kwargs):
        calls.append(kwargs["timeout_s"])
        if len(calls) > 1:
            raise repo_search._HelperTimeout
        return [2]

    monkeypatch.setattr(repo_search, "_match_line_numbers", helper)

    result = search_repositories(
        base,
        "needle",
        token=TOKEN,
        project="PRJ",
        engine="bytes",
        timeout_s=2.0,
        regex_timeout_s=5.0,
        allow_http_loopback=True,
    )

    assert [row["repo"] for row in result["rows"]] == ["PRJ/alpha"]
    assert result["status"] == "timeout"
    assert result["truncated"] is True


def test_match_rows_reports_an_expired_budget_instead_of_no_matches():
    """An expired budget is not the same answer as "this file has no match"."""
    with pytest.raises(repo_search._SearchBudgetExceeded):
        repo_search._match_rows(
            "PRJ/alpha",
            "src/A.java",
            "needle\n",
            "needle",
            ignore_case=True,
            regex_timeout_s=1.0,
            remaining=None,
        )


@pytest.mark.parametrize("fetch", ["files", "archive"])
def test_a_file_the_budget_stopped_before_searching_is_not_counted(
    server, monkeypatch, fetch
):
    """An unsearched file must not appear as scanned or as a complete result."""
    _state, base = server
    real_match = repo_search._match_rows
    matched_paths = []

    def stop_on_second(*args, **kwargs):
        matched_paths.append(args[1])
        if len(matched_paths) > 1:
            raise repo_search._SearchBudgetExceeded
        return real_match(*args, **kwargs)

    monkeypatch.setattr(repo_search, "_match_rows", stop_on_second)

    result = search_repositories(
        base,
        "needle",
        token=TOKEN,
        project="PRJ",
        engine="bytes",
        fetch=fetch,
        timeout_s=60.0,
        allow_http_loopback=True,
    )

    assert matched_paths[:2] == ["src/A.java", "src/B.java"]
    assert [row["repo"] for row in result["rows"]] == ["PRJ/alpha"]
    assert result["files_scanned"] == 1
    assert result["status"] == "timeout"
    assert result["truncated"] is True
    assert result["complete"] is False


def test_enumeration_time_is_inside_the_budget(server, monkeypatch):
    """Time spent listing repositories cannot grant a fresh request budget."""
    state, base = server
    now = [0.0]

    def slow_enumeration(*args, **kwargs):
        now[0] = 5.0
        return [("PRJ", "alpha"), ("PRJ", "beta")], None

    monkeypatch.setattr(repo_search, "_monotonic", lambda: now[0])
    monkeypatch.setattr(repo_search, "_repository_targets", slow_enumeration)

    with pytest.raises(AtlaWireError, match="budget was exhausted"):
        search_repositories(
            base,
            "needle",
            token=TOKEN,
            project="PRJ",
            engine="bytes",
            timeout_s=1.0,
            allow_http_loopback=True,
        )
    assert state.calls == []


def test_repository_enumeration_requests_no_page_after_expiry(server, monkeypatch):
    """Project/repository listing stops between pages when the budget is gone."""
    state, base = server
    now = [0.0]
    pages: list[int] = []

    def projects(*args, before_page=None, **kwargs):
        for page in range(2):
            before_page()
            pages.append(page)
            now[0] = 5.0
        return [{"key": "PRJ"}]

    monkeypatch.setattr(repo_scan, "list_projects", projects)
    monkeypatch.setattr(repo_search, "_monotonic", lambda: now[0])

    with pytest.raises(AtlaWireError, match="enumeration"):
        search_repositories(
            base,
            "needle",
            token=TOKEN,
            engine="bytes",
            timeout_s=1.0,
            allow_http_loopback=True,
        )
    assert pages == [0]
    assert state.calls == []


def test_the_file_listing_requests_no_page_after_expiry(server, monkeypatch):
    """A two-page listing stops before the next page when the budget is gone."""
    state, base = server
    now = [0.0]
    pages: list[int] = []

    def listing(*args, before_page=None, **kwargs):
        for page in range(2):
            before_page()
            pages.append(page)
            now[0] = 5.0
        return ["src/A.java"]

    monkeypatch.setattr(repo_search, "_monotonic", lambda: now[0])
    monkeypatch.setattr(repo_search, "list_repository_files", listing)

    with pytest.raises(AtlaWireError, match="budget was exhausted"):
        search_repositories(
            base,
            "needle",
            token=TOKEN,
            project="PRJ",
            engine="bytes",
            timeout_s=1.0,
            allow_http_loopback=True,
        )
    assert pages == [0]
    assert [call for call in state.calls if call.endswith("/files")] == []


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_a_non_finite_budget_is_refused(server, value):
    """A NaN or infinite timeout would disable the deadline, so it is refused."""
    _state, base = server

    with pytest.raises(AtlaWireError, match="positive number"):
        search_repositories(
            base,
            "needle",
            token=TOKEN,
            project="PRJ",
            engine="bytes",
            timeout_s=value,
            allow_http_loopback=True,
        )
