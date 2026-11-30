# Local agent deployment: AtlaWire 0.9.18

This is the deployed state for local OpenCode agents on this Windows host. It is
not a public package release.

| Item | Value |
|---|---|
| Wheel | `C:/TMP/opencode/atlawire-release-0.9.18-final/dist/atlawire-0.9.18-py3-none-any.whl` |
| SHA-256 | `8c580b4d9209434fe9c98330749578c57a54f7b4bbe668ca3a906b818dad1ea4` |
| Runtime lock | `9acbc1d1ac33df366d7ed0f56f77b938ec2b94cd99ff7e3f38f28ef64d2ce234` |
| Environment | `C:/Z/py/.venv` (its `Scripts` directory is on PATH) |
| Previous state | `atlawire 0.9.17` wheel from the local candidate directory |
| Dependencies | unchanged: click 8.5.1, requests 2.34.2, markdownify 1.2.4 |

Verified after installation, from a directory outside the checkout:

```shell
atlawire --version                 # atlawire, version 0.9.18
atlawire --catalog --brief         # 92 commands, 317 operations
atlawire whoami --json             # jira, confluence, bitbucket all ok
atlawire jql "key = <known>" --limit 1 --json
```

The saved BBK profile is used; no token was passed on a command line and no
server data was written.

Rollback to the previous 0.9.17 wheel:

```shell
uv pip install --python C:/Z/py/.venv/Scripts/python.exe --no-deps --reinstall \
  C:/TMP/opencode/atlawire-release-0.9.17-final/dist/atlawire-0.9.17-py3-none-any.whl
```

Or remove the package: `uv pip uninstall --python C:/Z/py/.venv/Scripts/python.exe atlawire`.
