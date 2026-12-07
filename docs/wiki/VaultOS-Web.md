# VaultOS Web

A browser dashboard for the same containers. Start it with:

```bash
vaultos web                  # or: python main.py web
```

The first run creates the user `admin` and asks for its password (min 8 characters). Then open `http://127.0.0.1:8080/` and log in.

## Options

| Option | Default | Meaning |
|--------|---------|---------|
| `--host` | `127.0.0.1` | Address to listen on. The default allows this computer only. |
| `--port` | `8080` | Port to listen on. |

## Roles

| Role | Can do |
|------|--------|
| `viewer` | List containers and open desktops. |
| `operator` | Viewer, plus create, start, stop and delete containers. |
| `admin` | Operator, plus the *Users*, *Sessions* and *History* tabs. |

## Tabs

* **Containers**: the container list: ID, name, status, OS, desktop, port and time left. It refreshes every 10 seconds; expired containers are deleted during the refresh. Buttons: *Open*, *Start*, *Stop*, *Delete* (by role).
* **Create** (operator, admin): mode, OS and desktop or custom image, network, timer or folder, CPU cores, memory, desktop login, harden and GPU. See [Desktop Options](Desktop-Options).
* **Users** (admin): add users, change roles, reset passwords, remove users. The last admin cannot be removed or demoted. Nobody can remove their own account. A role change takes effect at once. Changing a user's role or password, or removing the user, ends that user's sessions.
* **Sessions** (admin): who is logged in, from which IP, since when, and last activity. *End session* logs a user out.
* **History** (admin): logins (also failed ones), logouts, desktop opens and every action, with time, user, target, IP and result. Filter by user. Passwords are never logged.
* **Account**: every user can change their own password.

## Command line user management

Each option runs and exits:

```bash
vaultos web --list-users
vaultos web --add-user dana --role operator     # asks for a password; default role viewer
vaultos web --set-password --user dana          # default user: admin
vaultos web --remove-user dana
```

Use `--set-password` to reset a forgotten admin password.

## Sessions and lockout

* A login session lasts 8 hours. All sessions end when the server restarts.
* 5 wrong passwords lock logins for 60 seconds.

See [Security](Security) before you use `--host 0.0.0.0`.
