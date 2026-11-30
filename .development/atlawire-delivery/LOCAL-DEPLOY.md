# Local agent deployment: AtlaWire 0.9.15

This is the deployed state for local OpenCode agents on this Windows host. It is
not a public package release.

| Item | Value |
|---|---|
| Wheel | `C:/TMP/opencode/atlawire-release-0.9.15-final/dist/atlawire-0.9.15-py3-none-any.whl` |
| SHA-256 | `186da2fc0961971de0462a83347764cdeae336d85c34f9287501f247b012a907` |
| Runtime lock | `4e7e5d091950847017c4cfeea9303a87b493f77c6040bdd80d9ab320dc4dea1b` |
| Environment | `C:/Z/py/.venv` (its `Scripts` directory is on PATH) |
| Previous state | `atlawire 0.9.14` wheel from the local candidate directory |
| Dependencies | unchanged: click 8.5.1, requests 2.34.2, markdownify 1.2.4 |

Verified after installation, from a directory outside the checkout:

```shell
atlawire --version                 # atlawire, version 0.9.15
atlawire --catalog --brief         # 92 commands, 317 operations
atlawire whoami --json             # jira, confluence, bitbucket all ok
atlawire jql "key = <known>" --limit 1 --json
```

The saved BBK profile is used; no token was passed on a command line and no
server data was written.

Rollback to the previous 0.9.14 wheel:

```shell
uv pip install --python C:/Z/py/.venv/Scripts/python.exe --no-deps --reinstall \
  C:/TMP/opencode/atlawire-release-0.9.14-final/dist/atlawire-0.9.14-py3-none-any.whl
```

Or remove the package: `uv pip uninstall --python C:/Z/py/.venv/Scripts/python.exe atlawire`.
