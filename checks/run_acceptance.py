"""Run every locally bound case once and record exactly one receipt per case.

Python rows are launched through ``checks/run_python_case.py``, the same
supervisor the documented single-row command uses: each row is bounded by its
own ``timeout_s`` and a timeout, a blocked preflight or a missing receipt yields
one row with a nonzero status. CLI rows carry their own per-row timeout inside
the frozen runner.

The approval file is input, not output: this script only writes one when
``--approval-label`` is given, and the label is stored verbatim so a receipt can
never be mistaken for an independent sign-off. A supplied approval must match
the digest the maintainer handed over separately, and an ``outputs`` directory
that already holds a binary is refused instead of cleaned, so no earlier
evidence can be deleted by a later batch.

Usage::

    python -I -S -B checks/run_acceptance.py --bundle DIR \
        (--approval-sha256 DIGEST | --approval-label TEXT)

``DIR`` holds the wheel, the installed runtime, ``live-cases-pending.jsonl``,
``preflight-pending.json``, ``approval.json`` and an empty ``outputs``.
"""

import argparse
import json
import os
import subprocess
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from time import monotonic, sleep

_PACE_SECONDS = 10.0
# The frozen runner, not this script, enforces the row deadline. The outer bound
# only catches a wedged child, so it must stay well above preflight plus the row
# timeout; otherwise it can fire first and cut a correct row short.
_WEDGE_MARGIN_SECONDS = 180
_ENV_PASSTHROUGH = {
    "systemroot",
    "windir",
    "path",
    "temp",
    "tmp",
    "appdata",
    "localappdata",
    "userprofile",
    "homedrive",
    "homepath",
    "home",
    "systemdrive",
    # The runner verifies this absolute saved-profile path against the receipt;
    # the batch must not substitute the default profile behind its back.
    "bbk_credentials",
}


def command_for(case, *, bundle, python, runner, supervisor, approval, digest):
    """The exact argv for one case, mirroring the documented single-row command."""
    base = [str(python), "-I", "-S", "-B"]
    if case["interface"] == "python":
        return [
            *base,
            str(supervisor),
            str(runner),
            str(bundle),
            case["id"],
            str(approval),
            digest,
            str(case["timeout_s"]),
        ]
    return [
        *base,
        str(runner),
        "--bundle",
        str(bundle),
        "--case",
        case["id"],
        "--approval",
        str(approval),
        "--approval-sha256",
        digest,
    ]


def outer_timeout(case):
    return case["timeout_s"] + _WEDGE_MARGIN_SECONDS


def write_approval(bundle, runner, cases, label):
    approval = {
        "verdict": "approved",
        "reviewer": label,
        "approved_cases": [case["id"] for case in cases],
        "runner_sha256": sha256(runner.read_bytes()).hexdigest(),
        "receipt_sha256": sha256(
            (bundle / "preflight-pending.json").read_bytes()
        ).hexdigest(),
    }
    path = bundle / "approval.json"
    path.write_text(json.dumps(approval, indent=2), encoding="utf-8")
    return path


def _pending(bundle):
    sheet = (bundle / "live-cases-pending.jsonl").read_bytes()
    return [
        row
        for row in map(json.loads, sheet.splitlines())
        if row["state"] == "awaiting_review"
    ]


def _env(source):
    env = {k: v for k, v in source.items() if k.lower() in _ENV_PASSTHROUGH}
    env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    return env


def _launch(command, case, timeout, *, cwd, env):
    """Run one child and always return a receipt, never a traceback."""
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            check=False,
            capture_output=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return 1, {"case": case["id"], "execution": "timeout"}
    except OSError:
        return 2, {"case": case["id"], "execution": "blocked"}
    line = completed.stdout.decode("utf-8", "replace").strip()
    try:
        receipt = json.loads(line)
    except ValueError:
        # No receipt: exit 2 is the frozen runner's blocked preflight, anything
        # else is an unclassified runner error.
        status = "blocked" if completed.returncode == 2 else "runner_error"
        receipt = {"case": case["id"], "execution": status}
    return completed.returncode, receipt


def _resolve_approval(bundle, label, digest):
    if label:
        runner = Path(__file__).resolve().parent / "run_frozen_live_case.py"
        return write_approval(bundle, runner, _pending(bundle), label)
    approval = bundle / "approval.json"
    if not approval.is_file():
        raise SystemExit(
            "an approval file is required; pass --approval-label to record one"
        )
    if not digest:
        raise SystemExit(
            "the maintainer's --approval-sha256 is required with an existing approval"
        )
    if sha256(approval.read_bytes()).hexdigest() != digest:
        raise SystemExit("the approval file does not match the supplied digest")
    return approval


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--approval-label")
    parser.add_argument("--approval-sha256")
    parser.add_argument("--pace", type=float, default=_PACE_SECONDS)
    args = parser.parse_args(argv)
    bundle = args.bundle.resolve()
    here = Path(__file__).resolve().parent
    python = bundle / "installed/Scripts/python.exe"
    runner = here / "run_frozen_live_case.py"
    supervisor = here / "run_python_case.py"
    results = bundle / "acceptance-results.jsonl"
    if results.exists():
        raise SystemExit(f"{results} already exists")
    if not supervisor.is_file() or not runner.is_file():
        raise SystemExit(
            "the frozen runner and supervisor must sit next to this script"
        )
    outputs = bundle / "outputs"
    if outputs.is_dir() and any(outputs.glob("*.bin")):
        raise SystemExit("outputs/ already holds a binary; use a fresh destination")
    cases = _pending(bundle)
    approval = _resolve_approval(bundle, args.approval_label, args.approval_sha256)
    digest = sha256(approval.read_bytes()).hexdigest()
    env = _env(os.environ)
    passed = failed = 0
    last_start = None
    with results.open("x", encoding="utf-8") as stream:
        for case in cases:
            if last_start is not None:
                sleep(max(0.0, args.pace - (monotonic() - last_start)))
            last_start = monotonic()
            exit_code, receipt = _launch(
                command_for(
                    case,
                    bundle=bundle,
                    python=python,
                    runner=runner,
                    supervisor=supervisor,
                    approval=approval,
                    digest=digest,
                ),
                case,
                outer_timeout(case),
                cwd=bundle,
                env=env,
            )
            stream.write(
                json.dumps(
                    {
                        "case": case["id"],
                        "operation": case["operation"],
                        "interface": case["interface"],
                        "exit": exit_code,
                        "receipt": receipt,
                        "at": datetime.now(UTC).isoformat(),
                    },
                    separators=(",", ":"),
                )
                + "\n"
            )
            stream.flush()
            if receipt.get("execution") == "completed":
                passed += 1
                print(f"PASS {case['id']}")
            else:
                failed += 1
                print(f"FAIL {case['id']} {receipt.get('execution')}")
    print(f"acceptance: {passed} passed, {failed} failed, {len(cases)} total")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
