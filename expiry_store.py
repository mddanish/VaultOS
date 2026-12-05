"""
Local expiry overrides.

Docker labels cannot change after a container is created, so changes to an
expiry (extend, set, or remove) are saved in a small JSON file instead.
An override wins over the container's `vaultos.expires` label:
  - a number  -> new expiry timestamp
  - null      -> never expires
"""
import threading
from pathlib import Path

from storage import read_json, vaultos_home, write_json_atomic


def default_path():
    return vaultos_home() / "expiry.json"


class ExpiryStore:
    def __init__(self, path=None):
        self.path = Path(path) if path else default_path()
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self):
        data = read_json(self.path, {})
        try:
            return {k: (float(v) if v is not None else None) for k, v in data.items()}
        except (ValueError, AttributeError, TypeError):
            return {}

    def _save(self):
        write_json_atomic(self.path, self._data)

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
