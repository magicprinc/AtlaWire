# Local agent deployment: AtlaWire 0.9.16

This is the deployed state for local OpenCode agents on this Windows host. It is
not a public package release.

| Item | Value |
|---|---|
| Wheel | `C:/TMP/opencode/atlawire-release-0.9.16-final/dist/atlawire-0.9.16-py3-none-any.whl` |
| SHA-256 | `e80bcdcccdbb8f4c2aff6fef132bbce5b80c93664d1c9ddff350c9a1cf0c8dfe` |
| Runtime lock | `0722a5cb47911efab1eb040e26472dd7748d9bc8d92453627eda2885ff17ce19` |
| Environment | `C:/Z/py/.venv` (its `Scripts` directory is on PATH) |
| Previous state | `atlawire 0.9.15` wheel from the local candidate directory |
| Dependencies | unchanged: click 8.5.1, requests 2.34.2, markdownify 1.2.4 |

Verified after installation, from a directory outside the checkout:

```shell
atlawire --version                 # atlawire, version 0.9.16
atlawire --catalog --brief         # 92 commands, 317 operations
atlawire whoami --json             # jira, confluence, bitbucket all ok
atlawire jql "key = <known>" --limit 1 --json
```

The saved BBK profile is used; no token was passed on a command line and no
server data was written.

Rollback to the previous 0.9.15 wheel:

```shell
uv pip install --python C:/Z/py/.venv/Scripts/python.exe --no-deps --reinstall \
  C:/TMP/opencode/atlawire-release-0.9.15-final/dist/atlawire-0.9.15-py3-none-any.whl
```

Or remove the package: `uv pip uninstall --python C:/Z/py/.venv/Scripts/python.exe atlawire`.
