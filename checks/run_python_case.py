"""Supervise one frozen Python case: one receipt and one wall deadline.

Run from the bundle directory::

    python -I -S -B checks/run_python_case.py <runner> <bundle> <case> \
        <approval> <approval-sha256> <timeout-seconds>

The child's stdout is published only after it exits. A timeout discards any
partial success line and publishes exactly one ``timeout`` row. A child that
exits without a receipt, or that cannot start at all, publishes one ``blocked``
or ``error`` row; every non-completed path returns a nonzero status so a caller
cannot mistake a missing receipt for a pass.
"""

import json
import subprocess
import sys


def _receipt(output):
    """Return the child receipt, or ``None`` when stdout is not one."""
    if not output:
        return None
    try:
        receipt = json.loads(output)
    except ValueError:
        return None
    return receipt if isinstance(receipt, dict) and "execution" in receipt else None


def _row(case, execution):
    return json.dumps({"case": case, "execution": execution, "wire_observed": False})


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
        return _row(case, "timeout"), 1
    except OSError:
        # A missing interpreter, bundle or working directory is a blocked row,
        # not a traceback with no receipt.
        return _row(case, "blocked"), 2
    output = completed.stdout.strip()
    if _receipt(output) is not None:
        return output, completed.returncode
    # A zero exit without a receipt is still a failure: nothing verified the row.
    status = "blocked" if completed.returncode == 2 else "error"
    return _row(case, status), completed.returncode or 1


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
