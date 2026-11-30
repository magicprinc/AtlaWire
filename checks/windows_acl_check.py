"""Verify the effective ACL of a synthetic saved profile on Windows.

This is an opt-in acceptance check, not part of the offline suite. It creates a
synthetic profile under the current user's home directory, inspects the
effective file and directory ACL, and removes the temporary directory. It never
reads or changes the configured live profile.

Run with::

    python -B checks/windows_acl_check.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from atlawire.credentials import save_credentials
from atlawire.file_publication import create_temporary_file, discard_temporary_file

TOKEN = "synthetic-windows-acl-check-token"
# Everyone, Authenticated Users, BUILTIN\Users and INTERACTIVE. SYSTEM and
# Administrators are expected platform administrators, not a user-data leak.
BROAD_SIDS = frozenset({"S-1-1-0", "S-1-5-11", "S-1-5-32-545", "S-1-5-4"})
_POWERSHELL = Path(r"C:\Program Files\PowerShell\7\pwsh.exe")


def _powershell(script: str, *, env: dict[str, str] | None = None) -> str:
    completed = subprocess.run(
        [str(_POWERSHELL), "-NoProfile", "-NonInteractive", "-Command", script],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    return completed.stdout


def _rules(path: Path) -> list[dict[str, str]]:
    script = (
        "$ErrorActionPreference='Stop';"
        f"$acl=Get-Acl -LiteralPath '{path}';"
        "$acl.Access | ForEach-Object {"
        "[pscustomobject]@{"
        "sid=$_.IdentityReference.Translate("
        "[System.Security.Principal.SecurityIdentifier]).Value;"
        "type=[string]$_.AccessControlType;"
        "rights=[string]$_.FileSystemRights"
        "}} | ConvertTo-Json -Compress"
    )
    value = json.loads(_powershell(script))
    return [value] if isinstance(value, dict) else value


def _identity(path: Path) -> dict[str, str]:
    script = (
        "$acl=Get-Acl -LiteralPath $env:ATLAWIRE_ACL_TARGET;"
        "[pscustomobject]@{"
        "owner=$acl.GetOwner([System.Security.Principal.SecurityIdentifier]).Value;"
        "user=[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value"
        "} | ConvertTo-Json -Compress"
    )
    return json.loads(
        _powershell(script, env={**os.environ, "ATLAWIRE_ACL_TARGET": str(path)})
    )


def main() -> int:
    root = Path(tempfile.mkdtemp(dir=Path.home(), prefix=".atlawire-acl-"))
    previous = os.environ.get("BBK_CREDENTIALS")
    os.environ["BBK_CREDENTIALS"] = str(root / "credentials.json")
    try:
        saved = save_credentials("jira", "https://jira.invalid", TOKEN)
        assert saved == root / "credentials.json" and saved.is_file()
        identity = _identity(saved)
        staging = create_temporary_file(saved)
        broad = []
        for label, path in (
            ("directory", root),
            ("staged file", staging),
            ("file", saved),
        ):
            for rule in _rules(path):
                if rule["type"] == "Allow" and rule["sid"] in BROAD_SIDS:
                    # Read access to a credential file is also disclosure.
                    broad.append(f"{label}: {rule['sid']} {rule['rights']}")
        discard_temporary_file(staging)
        probe = root / "write-probe"
        probe.write_bytes(b"ok")
        probe.unlink()
        owner_ok = identity["owner"] == identity["user"]
        passed = not broad and owner_ok
        print(
            json.dumps(
                {
                    "result": "pass" if passed else "fail",
                    "broad_allow_rules": broad,
                    "owner_is_current_user": owner_ok,
                    "owner_can_write": True,
                }
            )
        )
        return 0 if passed else 1
    finally:
        if previous is None:
            os.environ.pop("BBK_CREDENTIALS", None)
        else:
            os.environ["BBK_CREDENTIALS"] = previous
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
