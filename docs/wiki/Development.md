# Development

## Layout

| Path | Content |
|------|---------|
| `main.py` | TUI app (Textual) and the `vaultos` / `vaultos web` entry point. |
| `ui/` | TUI screens and dialogs. |
| `docker_manager.py` | All Docker operations. Used by the TUI and the web. |
| `config.py` | Defaults, labels, OS list and input validation. Used by the TUI and the web. |
| `expiry_store.py`, `templates.py`, `storage.py` | Files in `~/.vaultos`. |
| `web/` | VaultOS Web: FastAPI app (`app.py`), users / sessions / history (`auth.py`), App Store download queue (`store.py`), command line (`cli.py`), page (`static/`). |
| `tests/` | pytest tests. |

Put shared logic in `docker_manager.py` or `config.py`, so the TUI and the web stay the same.

## Tests

```bash
pip install -r requirements.txt pytest httpx
python -m pytest
```

Docker integration tests (`tests/test_docker_integration.py`) need a running Docker daemon. They pull images and create real containers, and are skipped when no daemon is reachable.

## CI and releases

* **Python application** (`python-app.yml`): flake8, pytest, package build and `twine check`, on pushes and pull requests to `main`.
* **Release** (`release.yml`): on `main`, when the version in `pyproject.toml` has no tag yet, it creates the GitHub release and starts the publish workflow.
* **Upload Python Package** (`python-publish.yml`): builds and publishes to [PyPI](https://pypi.org/project/vaultos/) with trusted publishing.

To release, change the version in `pyproject.toml` and `config.VERSION`, then merge to `main`.
