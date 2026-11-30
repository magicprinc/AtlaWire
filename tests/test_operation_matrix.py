"""The per-operation contract matrix stays green for the whole registry."""

import importlib.util
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_MATRIX = _load("operation_matrix", _ROOT / "checks" / "operation_matrix.py")


def test_every_registered_operation_passes_the_matrix(tmp_path):
    report = tmp_path / "matrix.json"

    assert _MATRIX.main(["--json", str(report)]) == 0

    summary = json.loads(report.read_text(encoding="utf-8"))
    assert summary["failed"] == 0
    assert summary["checked"] == summary["operations"] >= 317
    assert set(summary["products"]) == {"jira", "confluence", "bitbucket"}


def test_the_matrix_catches_a_broken_route():
    """A route/argument mismatch must fail, not pass on the real registry alone."""
    operations = _MATRIX.list_operations()
    broken = {**operations[0], "path": operations[0]["path"] + "?debug=1"}

    assert "path carries a scheme, separator or query" in _MATRIX.check_operation(
        broken
    )
