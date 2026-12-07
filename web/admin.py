"""
Web user, session and history management for the TUI.

Uses the same files as VaultOS Web (~/.vaultos/web.json and friends), so the
TUI and the web server see the same users. Every change is written to the web
History as the user 'tui'. Changing a user's role or password, or removing the
user, ends that user's web sessions, as it does in the web.
"""
from web.auth import HistoryLog, UserStore, WebSessionsView

TUI_USER = "tui"


class WebAdmin:
    def __init__(self, users=None, sessions=None, history=None):
        self.users = users or UserStore()
        self.sessions = sessions or WebSessionsView()
        self.history = history or HistoryLog()

    def _logged(self, action, target, work):
        """Runs work(); writes the result to History. ValueError is the message for the user."""
        try:
            result = work()
        except ValueError as e:
            self.history.add(TUI_USER, action, target, ok=False, detail=str(e))
            raise
        except OSError as e:
            self.history.add(TUI_USER, action, target, ok=False, detail=str(e))
            raise ValueError(f"Could not save: {e}") from e
        self.history.add(TUI_USER, action, target)
        return result

    def list_users(self):
        return self.users.list()

    def add_user(self, name, password, role):
        name = (name or "").strip().lower()
        return self._logged("add user", f"{name} ({role})", lambda: self.users.add(name, password, role))

    def set_role(self, name, role):
        self._logged("change role", f"{name} -> {role}", lambda: self.users.set_role(name, role))
        self.sessions.end_user(name)

    def reset_password(self, name, password):
        self._logged("reset password", name, lambda: self.users.set_password(name, password))
        self.sessions.end_user(name)

    def remove_user(self, name):
        self._logged("remove user", name, lambda: self.users.remove(name))
        self.sessions.end_user(name)

    def list_sessions(self):
        """(updated, sessions): see WebSessionsView.list."""
        return self.sessions.list()

    def end_session(self, session_id):
        def work():
            if not self.sessions.end(session_id):
                raise ValueError("No such session.")
        self._logged("end session", session_id, work)

    def recent_history(self, limit=200, user=None):
        return self.history.recent(limit, user or None)
