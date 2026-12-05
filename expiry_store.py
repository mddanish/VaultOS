"""
Local expiry overrides.

Docker labels cannot change after a container is created, so changes to an
expiry (extend, set, or remove) are saved in a small JSON file instead.
An override wins over the container's `vaultos.expires` label:
  - a number  -> new expiry timestamp
  - null      -> never expires
"""
import json
import os
import threading
from pathlib import Path


def default_path():
    base = os.environ.get("VAULTOS_HOME") or (Path.home() / ".vaultos")
    return Path(base) / "expiry.json"


class ExpiryStore:
    def __init__(self, path=None):
        self.path = Path(path) if path else default_path()
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {k: (float(v) if v is not None else None) for k, v in data.items()}
        except (OSError, ValueError, AttributeError, TypeError):
            return {}

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f)
        os.replace(tmp, self.path)

    def effective(self, container_id, label_value):
        """Expiry timestamp for a container, or None if it never expires."""
        with self._lock:
            if container_id in self._data:
                return self._data[container_id]
        try:
            return float(label_value) if label_value else None
        except ValueError:
            return None

    def set(self, container_id, expiry_ts):
        """Saves a new expiry timestamp, or None for never."""
        with self._lock:
            self._data[container_id] = expiry_ts
            self._save()

    def forget(self, container_ids):
        """Drops overrides for containers that no longer exist."""
        with self._lock:
            removed = [cid for cid in container_ids if cid in self._data]
            for cid in removed:
                del self._data[cid]
            if removed:
                self._save()

    def known_ids(self):
        with self._lock:
            return set(self._data)
