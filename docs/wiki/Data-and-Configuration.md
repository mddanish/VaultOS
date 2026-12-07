# Data and Configuration

VaultOS keeps its files in `~/.vaultos`. Set `VAULTOS_HOME` to use a different folder. Set it the same way for the TUI and the web, so they share the files.

| File | Used by | Content |
|------|---------|---------|
| `expiry.json` | TUI, Web | Expiry times changed after creation. Docker labels cannot change, so changes are kept here. They apply only on this computer. |
| `templates.json` | TUI, Web | Saved wizard templates. Container name, port and login password are never saved. |
| `web.json` | Web, TUI | Users, roles and salted PBKDF2 password hashes. Mode 0600. A `web.json` from VaultOS 1.9.0 is read as the user `admin`. |
| `web_history.jsonl` | Web, TUI | History of logins, logouts, desktop opens and actions. Mode 0600. |
| `web_sessions.json` | Web, TUI | Live web sessions (user, IP, times; no session tokens) for the TUI. Written by the web server, removed when it stops. Mode 0600. |
| `web_sessions_requests.jsonl` | TUI, Web | Sessions the TUI asked the web server to end. Cleared when the web server starts. Mode 0600. |

## Container labels

VaultOS marks its containers with Docker labels (`app=vaultOS` and `vaultos.*`: expiry, OS, desktop, user, network, port, hardened, GPU). Both interfaces read these labels, so a container created in one interface shows in the other.

## Defaults

| Setting | Value |
|---------|-------|
| CPU cores | 2 |
| Memory | 1 GB |
| Desktop user | `abc` |
| Container HTTPS port | 3001 |
| Web address | `127.0.0.1:8080` |
| Web session length | 8 hours |
| Web lockout | 60 seconds after 5 wrong passwords |
