# VaultOS Web

A browser dashboard for the same containers. Start it with:

```bash
vaultos web                  # or: python main.py web
```

The first run creates the user `admin` and asks for its password (min 8 characters). Then open `http://127.0.0.1:8080/` and log in.

![VaultOS Web](https://raw.githubusercontent.com/mddanish/VaultOS/main/screenshots/Web.png)

The page loads no files from the internet, so it also works without internet access. On small screens the menu opens with the button at the top left.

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

* **Containers**: counts (total, running, stopped, expiring within an hour) and the container list: name, ID, status, OS, desktop, port, live CPU and memory (running containers, updated every 5 seconds), and time left, with `hardened` and `gpu` tags. Search by name, ID, OS or port, and filter by status. The time left counts down every second; the list refreshes every 10 seconds, and expired containers are deleted during the refresh. Buttons: *Open*, *Start* / *Stop*, and a *More actions* menu (⋮) with *Shell*, *Root shell*, *Logs*, *Change expiry* and *Delete* (by role). *Delete* asks for confirmation.
* **Create** button (operator, admin): opens the create form.
* **Shell** (operator, admin): in the *More actions* menu of a running container. Opens a terminal in a dialog as the desktop user (`abc` or your custom user). *Root shell* is for admins only. Full-screen programs (`top`, `vi`, `nano`) work, and the terminal follows the dialog size. Type `exit` or close the dialog to end the shell. Same as `s` / `S` in the TUI; logged in *History* as `open shell` / `open root shell`. Logging out, or a role change, ends open shells.
* **Logs** (operator, admin): in the *More actions* menu of a container. Shows the last 500 lines and adds new lines every 2 seconds while *Follow new lines* is on (the page keeps the newest 5000 lines). Same as `l` in the TUI; opening a log is logged in *History* as `view logs`.
* **Change expiry** (operator, admin): in the *More actions* menu of a container. Enter a new time left from now (for example `30m`, `2h`, `1d`) and click *Set*, or click *Never expire*. Same as `e` in the TUI; logged in *History* as `change expiry`.
* **App Store** (every role): every desktop (webtop and Kali Linux) and [app](Desktop-Options#apps) as cards in three lists: *Downloaded*, *Available* and *Updates* (downloaded desktops with a newer image in the registry). *Check for updates* asks the registry; the result is kept for 10 minutes. Operators and admins can *Download*, *Update*, *Update all* (every desktop in *Updates*) and *Remove* (refused for images that a container uses or that are downloading). Downloads run on the server one at a time, show a percentage and a progress bar, continue when you close the page, and are logged in *History* as `download image`. Viewers can see the store and check for updates, but cannot change images.
* **Docker** (every role): Docker engine and API version, host OS, kernel, CPUs and memory, and the downloaded VaultOS images (webtop, Kali Linux, apps and `vaultos-custom-*`) with ID, size, date and *In use* / *Unused*. Shows an error when Docker is not reachable. Operators and admins can *Remove* an unused image (also `vaultos-custom-*` builds that the App Store does not list) or click *Remove all unused* to free disk space, like the TUI's *Installed* tab. Images that a container uses or that are downloading are kept. Only VaultOS's own tags are removed. Logged in *History* as `remove image` / `remove unused images`.
* **Create form**: template (use, save, delete; shared with the TUI wizard in `~/.vaultos/templates.json`, without name, port and login password), mode, OS and desktop (or app type and app) or custom image, network, timer or folder, advanced options (persistent: custom username and home folder), CPU cores, memory, desktop login, harden and GPU. Errors show in the form. See [Desktop Options](Desktop-Options).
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
* The TUI (`w`) can also manage users, see and end sessions, and read History. See [Terminal UI](Terminal-UI).
* 5 wrong passwords lock logins for 60 seconds.

See [Security](Security) before you use `--host 0.0.0.0`.
