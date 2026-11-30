"""Run every locally bound case once and record exactly one receipt per case.

Python rows are launched through ``checks/run_python_case.py``, the same
supervisor the documented single-row command uses: each row is bounded by its
own ``timeout_s`` and a timeout, a blocked preflight or a missing receipt yields
one row with a nonzero status. CLI rows carry their own per-row timeout inside
the frozen runner.

The approval file is input, not output: this script only writes one when
``--approval-label`` is given, and the label is stored verbatim so a receipt can
never be mistaken for an independent sign-off.

Usage::

    python -I -S -B checks/run_acceptance.py --bundle DIR [--approval-label TEXT]

``DIR`` holds the wheel, the installed runtime, ``live-cases-pending.jsonl``,
``preflight-pending.json`` (or its approval) and the ``outputs`` directory.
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
# The supervisor enforces the row timeout; the outer bound only catches a wedge
# in the supervisor itself.
_SUPERVISOR_MARGIN_SECONDS = 30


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
    return case["timeout_s"] + _SUPERVISOR_MARGIN_SECONDS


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
    kept = {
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
    }
    env = {k: v for k, v in source.items() if k.lower() in kept}
    env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    return env


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--approval-label")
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
    cases = _pending(bundle)
    if args.approval_label:
        approval = write_approval(bundle, runner, cases, args.approval_label)
    else:
        approval = bundle / "approval.json"
        if not approval.is_file():
            raise SystemExit(
                "an approval file is required; pass --approval-label to record one"
            )
    if not supervisor.is_file() or not runner.is_file():
        raise SystemExit(
            "the frozen runner and supervisor must sit next to this script"
        )
    digest = sha256(approval.read_bytes()).hexdigest()
    outputs = bundle / "outputs"
    if outputs.is_dir():
        for stale in outputs.glob("*.bin"):
            stale.unlink()
    env = _env(os.environ)
    passed = failed = 0
    last_start = None
    with results.open("x", encoding="utf-8") as stream:
        for case in cases:
            if last_start is not None:
                sleep(max(0.0, args.pace - (monotonic() - last_start)))
            last_start = monotonic()
            command = command_for(
                case,
                bundle=bundle,
                python=python,
                runner=runner,
                supervisor=supervisor,
                approval=approval,
                digest=digest,
            )
            completed = subprocess.run(
                command,
                cwd=bundle,
                env=env,
                check=False,
                capture_output=True,
                timeout=outer_timeout(case),
                stdin=subprocess.DEVNULL,
            )
            line = completed.stdout.decode("utf-8", "replace").strip()
            try:
                receipt = json.loads(line)
            except ValueError:
                receipt = {"case": case["id"], "execution": "runner_error"}
            stream.write(
                json.dumps(
                    {
                        "case": case["id"],
                        "operation": case["operation"],
                        "interface": case["interface"],
                        "exit": completed.returncode,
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
