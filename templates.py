"""
Wizard templates: named sets of create-wizard settings, saved in
~/.vaultos/templates.json. Container name, port and the desktop login
password are never stored.
"""
import re
import threading

from storage import read_json, vaultos_home, write_json_atomic

TEMPLATE_FIELDS = (
    "type", "network", "harden", "gpu", "cpus", "memory_gb", "web_user",
    "os", "desktop", "image", "timer", "volume", "advanced", "username", "homedir",
)
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,39}$")


def validate_template_name(name):
    name = (name or "").strip()
    if not NAME_PATTERN.match(name):
        raise ValueError("Template name: 1-40 letters, digits, spaces, '.', '_' or '-'.")
    return name


def template_from_config(config):
    """Keeps only the reusable wizard fields (drops name, port, password and empty values)."""
    return {k: config[k] for k in TEMPLATE_FIELDS if k in config and config[k] not in (None, "")}


class TemplateStore:
    def __init__(self, path=None):
        self.path = path or (vaultos_home() / "templates.json")
        self._lock = threading.Lock()
        data = read_json(self.path, {})
        self._data = {
            name: template_from_config(t) for name, t in (data.items() if isinstance(data, dict) else [])
            if isinstance(t, dict)
        }

    def names(self):
        with self._lock:
            return sorted(self._data, key=str.lower)

    def get(self, name):
        with self._lock:
            return dict(self._data.get(name, {}))

    def save(self, name, config):
        name = validate_template_name(name)
        with self._lock:
            self._data[name] = template_from_config(config)
            write_json_atomic(self.path, self._data)
        return name

    def delete(self, name):
        with self._lock:
            if self._data.pop(name, None) is not None:
                write_json_atomic(self.path, self._data)
