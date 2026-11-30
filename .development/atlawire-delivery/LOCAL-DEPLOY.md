# Local agent deployment: AtlaWire 0.9.14

This is the deployed state for local OpenCode agents on this Windows host. It is
not a public package release.

| Item | Value |
|---|---|
| Wheel | `C:/TMP/opencode/atlawire-release-0.9.14-final/dist/atlawire-0.9.14-py3-none-any.whl` |
| SHA-256 | `9544efea3aa75c68df10f6cd07450610a296bef8f89b515672a27d75599054cb` |
| Runtime lock | `b6eff6b1e4cf0e58472e113f7211049cec0e6d9ae6473f3e916e0b3bc4567eff` |
| Environment | `C:/Z/py/.venv` (its `Scripts` directory is on PATH) |
| Previous state | editable `atlawire 0.9.10` from `D:/REPO/github/AtlaWire` |
| Dependencies | unchanged: click 8.5.1, requests 2.34.2, markdownify 1.2.4 |

Verified after installation, from a directory outside the checkout:

```shell
atlawire --version                 # atlawire, version 0.9.14
atlawire --catalog --brief         # 92 commands, 317 operations
atlawire whoami --json             # jira, confluence, bitbucket all ok
atlawire jql "key = <known>" --limit 1 --json
```

The saved BBK profile is used; no token was passed on a command line and no
server data was written.

Rollback to the previous editable checkout:

```shell
uv pip install --python C:/Z/py/.venv/Scripts/python.exe --no-deps \
  --reinstall -e D:/REPO/github/AtlaWire
```

Or remove the package: `uv pip uninstall --python C:/Z/py/.venv/Scripts/python.exe atlawire`.
