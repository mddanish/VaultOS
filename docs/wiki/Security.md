# Security

## VaultOS Web

* The server speaks plain HTTP. By default it listens on `127.0.0.1` (this computer only).
* Operators and admins control Docker on this machine, including mounting host folders. Treat these roles like root access to the host.
* Only use `--host 0.0.0.0` on a trusted network, behind a reverse proxy with TLS.
* Passwords are stored as salted PBKDF2 hashes in `~/.vaultos/web.json` (mode 0600). Passwords are never logged.
* Sessions last 8 hours and end when the server restarts. 5 wrong passwords lock logins for 60 seconds.
* Give users the lowest role they need. See [VaultOS Web](VaultOS-Web#roles).

## Desktops

* The desktop login is HTTP basic auth over the container's self-signed HTTPS. Use it only on a trusted local network.
* Use *Harden desktop* for shared or kiosk-style desktops.
* Persistent and home folder mappings give the container access to those host folders.
* GPU passthrough gives the container access to `/dev/dri`.

## Terminal UI

The TUI has no login. Anyone who can run it can control Docker, the same as anyone who can run `docker`.
