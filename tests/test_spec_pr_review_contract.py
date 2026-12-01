"""Contracts for the review packet's bounds and URL parsing."""

import json

import pytest
from click.testing import CliRunner

from atlawire import pr_review
from atlawire.cli import cli
from atlawire.http import AtlaWireError
from atlawire.pr_review import (
    _capped,
    _counts_complete,
    _FileFacts,
    _no_diff_checks,
    _partial_reasons,
    _render_symbols_markdown,
    parse_pr_link,
)


def _facts(*, source=None, destination=None):
    return _FileFacts(0, 0, 0, False, (), (), source, destination)


def test_counts_complete_accepts_matching_files():
    rows = [{"path": "A.java"}]

    assert _counts_complete(rows, {"A.java": _facts(destination="A.java")}, {}) is True


def test_counts_complete_rejects_a_listed_file_missing_from_the_diff():
    rows = [{"path": "A.java"}, {"path": "B.java"}]

    assert _counts_complete(rows, {"A.java": _facts(destination="A.java")}, {}) is False


def test_counts_complete_rejects_a_diff_entry_missing_from_the_list():
    rows = [{"path": "A.java"}]
    diff = {
        "A.java": _facts(destination="A.java"),
        "B.java": _facts(destination="B.java"),
    }

    assert _counts_complete(rows, diff, {}) is False


def test_counts_complete_rejects_a_diff_with_no_listed_rows():
    assert _counts_complete([], {"A.java": _facts(destination="A.java")}, {}) is False


def test_counts_complete_accepts_a_delete_listed_by_source_path():
    rows = [{"path": "A.java"}]

    assert _counts_complete(rows, {}, {"A.java": _facts(source="A.java")}) is True


def test_parse_pr_link_accepts_a_normal_url():
    assert parse_pr_link(
        "https://host/projects/PRJ/repos/widgets/pull-requests/123"
    ) == ("PRJ/widgets", 123)


def test_parse_pr_link_rejects_an_oversized_id():
    url = "https://host/projects/PRJ/repos/widgets/pull-requests/" + "9" * 5000

    with pytest.raises(AtlaWireError):
        parse_pr_link(url)


def test_pr_review_cli_rejects_an_oversized_url_without_a_traceback():
    url = "https://host/projects/PRJ/repos/widgets/pull-requests/" + "9" * 5000

    result = CliRunner().invoke(cli, ["pr-review", url, "--token-from-env"])

    assert result.exit_code != 0
    assert "Traceback" not in result.output
    assert "pull-requests" in result.output


def test_capped_flags_a_dropped_tail():
    values, truncated = _capped([1, 2, 3], 2)

    assert values == [1, 2]
    assert truncated is True
    assert _capped([1, 2], 2) == ([1, 2], False)


def test_no_diff_checks_reports_totals_and_the_name_cap():
    packet = {
        "files_total": 1200,
        "commits_total": 700,
        "description": "text",
    }

    checks = _no_diff_checks(
        packet, [], [], [f"test_{index}.py" for index in range(12)]
    )

    assert checks["files_total"] == 1200
    assert checks["commits"] == 700
    assert len(checks["test_names"]) == 10
    assert checks["truncated"] == ["test_names"]


def test_partial_reasons_name_a_shortened_check_list():
    packet = {
        "description_truncated": False,
        "commits_truncated": False,
        "commits": [],
        "files_truncated": False,
        "diff": {
            "requested": True,
            "text_truncated": False,
            "counts_complete": True,
        },
        "ticket": None,
        "checks": {
            "analysis_complete": True,
            "analysis_limited": False,
            "files_not_analyzed": [],
            "unavailable_files": [],
            "truncated": ["red_flags", "big_methods"],
        },
    }

    reasons = _partial_reasons(packet)

    assert any("red_flags" in reason and "big_methods" in reason for reason in reasons)


def test_markdown_symbols_names_the_display_cap():
    symbol = {
        "status": "added",
        "name": "m",
        "kind": "method",
        "file": "A.java",
        "line": 1,
        "lines_before": 0,
        "lines_after": 1,
        "complexity": 1,
        "javadoc": False,
    }
    checks = {"symbols": [dict(symbol, line=index) for index in range(41)]}

    rendered = "\n".join(_render_symbols_markdown(checks))

    assert "Showing the first 40 of 41 changed symbols" in rendered


def _packet_with(text, *, returned):
    diff = {
        "requested": True,
        "context": 2,
        "text": text,
        "text_bytes": returned,
        "text_returned_bytes": returned,
        "text_truncated": False,
    }
    return {"diff": diff}


def test_bound_diff_text_keeps_a_short_diff_untouched():
    packet = _packet_with("x" * 40, returned=40)

    assert pr_review.bound_diff_text(packet, 0) == packet
    assert pr_review.bound_diff_text(packet, 40) == packet


def test_bound_diff_text_marks_the_cut_and_recounts_bytes():
    packet = _packet_with("abcdefghij" * 10, returned=100)

    bounded = pr_review.bound_diff_text(packet, 25)

    assert bounded["diff"]["text"] == "abcdefghij" * 2 + "abcde"
    assert bounded["diff"]["text_truncated"] is True
    assert bounded["diff"]["text_returned_bytes"] == 25
    # The unfetched original bound stays visible for reconciliation.
    assert bounded["diff"]["text_bytes"] == 100


def test_bound_diff_text_handles_utf8_without_splitting_a_character():
    packet = _packet_with("ё" * 30, returned=60)

    bounded = pr_review.bound_diff_text(packet, 10)

    assert bounded["diff"]["text"] == "ё" * 10
    assert bounded["diff"]["text_returned_bytes"] == 20


def test_pr_review_applies_the_diff_budget(monkeypatch):
    packet = {
        "diff": {
            "text": "x" * 500,
            "text_bytes": 500,
            "text_returned_bytes": 500,
            "text_truncated": False,
        }
    }
    monkeypatch.setattr("atlawire.cli.collect_pr_review", lambda *a, **k: packet)

    result = CliRunner().invoke(
        cli,
        [
            "pr-review",
            "PRJ/widgets",
            "5",
            "--max-diff-chars",
            "100",
            "--base-url",
            "https://bb.example.com",
            "--token-from-env",
        ],
        env={"ATLAWIRE_BITBUCKET_TOKEN": "synthetic"},
    )

    assert result.exit_code == 0, result.output
    document = json.loads(result.output)
    assert len(document["diff"]["text"]) == 100
    assert document["diff"]["text_truncated"] is True
