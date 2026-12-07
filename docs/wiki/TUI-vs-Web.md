# TUI vs Web

Both interfaces manage the same containers. Use the TUI for full control on the Docker host. Use VaultOS Web for day-to-day use from a browser and for several users.

| Feature | TUI | Web |
|---------|:---:|:---:|
| List containers: ID, name, status, OS, desktop, port, time left | Yes | Yes |
| Live CPU / memory per container | Yes | Yes (every 5 s) |
| Docker status (version, host, CPUs, memory) | Yes (status bar) | Yes (Docker tab) |
| Downloaded VaultOS images (list) | Yes (image manager) | Yes (Docker tab) |
| Delete expired containers automatically | Yes (every 3 s) | Yes (every 10 s) |
| Open desktop | Yes (opens your browser) | Yes (new tab, logged in History) |
| Start / stop / delete | Yes | Yes (operator, admin) |
| Create: Default / Ephemeral / Persistent mode | Yes | Yes |
| Create: OS and desktop, app, custom image | Yes | Yes |
| Create: network (bridge / host) | Yes | Yes |
| Create: CPU cores, memory | Yes | Yes |
| Create: desktop login, harden, GPU | Yes | Yes |
| Create: custom username, home folder mapping | Yes | Yes |
| Templates | Yes | Yes (operator, admin; same file) |
| Change expiry / never expire | Yes | Yes (operator, admin) |
| Container logs | Yes | Yes (operator, admin) |
| Shell (user or root) | Yes | Yes (operator: desktop user, admin: also root) |
| App Store: downloaded / available / updates, download, update, remove | Yes | Yes (operator, admin change images) |
| Download progress with percentage and bar | Yes | Yes |
| Remove one or all unused images | Yes | Yes (operator, admin; Docker tab) |
| Users and roles | Yes (`w`) | Yes (admin) |
| Web sessions and history | Yes (`w`; changes logged as `tui`) | Yes (admin) |
| Login | No (local terminal) | Yes |
| Remote access | No (local terminal) | Yes (see [Security](Security)) |

Notes:

* Both interfaces create containers through the same code (`docker_manager.py`), so the same input is accepted or refused in both.
* An expiry changed in the TUI or the web is used by both (it is stored in `~/.vaultos/expiry.json`).
* Web users, sessions and history are the same in both: the TUI reads and changes the web's files.
