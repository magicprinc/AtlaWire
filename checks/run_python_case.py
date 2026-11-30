"""Supervise one frozen Python case: one receipt and one wall deadline.

Run from the bundle directory::

    python -I -S -B checks/run_python_case.py <runner> <bundle> <case> \
        <approval> <approval-sha256> <timeout-seconds>

The child's stdout is published only after it exits. A timeout discards any
partial success line and publishes exactly one ``timeout`` row; a child that
exits without a receipt publishes one ``blocked`` or ``error`` row.
"""

import json
import subprocess
import sys


def supervise(command, case, timeout_s, *, cwd=None):
    """Return one receipt line and the exit code to publish."""
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return (
            json.dumps({"case": case, "execution": "timeout", "wire_observed": False}),
            1,
        )
    output = completed.stdout.strip()
    if output:
        return output, completed.returncode
    status = "blocked" if completed.returncode == 2 else "error"
    return (
        json.dumps({"case": case, "execution": status, "wire_observed": False}),
        completed.returncode,
    )


def main(argv=None):
    (runner, bundle, case, approval, digest, timeout) = (
        sys.argv[1:] if argv is None else argv
    )
    command = [
        sys.executable,
        "-I",
        "-S",
        "-B",
        runner,
        "--bundle",
        bundle,
        "--case",
        case,
        "--approval",
        approval,
        "--approval-sha256",
        digest,
    ]
    line, code = supervise(command, case, int(timeout), cwd=bundle)
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
