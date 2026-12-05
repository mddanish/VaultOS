"""Small helpers for VaultOS's local data folder (~/.vaultos, or $VAULTOS_HOME)."""
import json
import os
from pathlib import Path


def vaultos_home():
    return Path(os.environ.get("VAULTOS_HOME") or (Path.home() / ".vaultos"))


def read_json(path, default):
    """Parsed JSON from path, or `default` if the file is missing or invalid."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json_atomic(path, data):
    """Writes JSON through a temp file so a crash never leaves a half-written file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
    os.replace(tmp, path)
