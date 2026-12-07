# Terminal UI

Start with `vaultos` (or `python main.py`).

## Dashboard

The table lists every container VaultOS created: ID, name, status, OS, desktop, port, CPU, memory and time left before expiry.

* The list refreshes every 3 seconds. Expired containers are deleted during the refresh.
* CPU and memory are sampled every 5 seconds.
* Names show `(hardened)` and `(gpu)` when those options are on.
* Use the arrow keys to select a container.
* The status bar shows the Docker version, host OS, CPUs and memory, container counts, and the number and size of downloaded VaultOS images (updated every 30 seconds and when the image manager closes).

## Keys and buttons

| Key | Button | Action |
|-----|--------|--------|
| `c` | Create | Open the creation wizard. |
| | Start | Start the selected container. |
| | Stop | Stop the selected container. |
| `o` | Open | Open the desktop in your browser. |
| `l` | Logs | Show the container log. New lines follow; `f` toggles follow, `Esc` closes. |
| `s` | Shell | Open a shell in a popup as the desktop user (`abc` or your custom user). |
| `S` | | Open a root shell in a popup. |
| `e` | Expiry | Set a new time left, or *Never Expire*. |
| `i` | | Image manager (see below). |
| `w` | | VaultOS Web users, sessions and history (see below). |
| `d` | Delete | Delete the container (asks for confirmation). |
| `r` | Refresh | Refresh the list. |
| `?` | | About. |
| `q` | | Quit. |

## Shell popup

The shell opens in a popup inside the dashboard. It runs through the Docker API, so the `docker` command is not needed. The container must be running.

* Keys go to the shell, also `Tab`, `Esc`, `Ctrl+C` and `Ctrl+Q`.
* Full-screen programs (`top`, `vi`, `nano`) work. The shell follows the popup size.
* Paste with your terminal's paste key.
* Close: type `exit`, press `Ctrl+]`, or click *Close*.
* If the shell cannot start, the dashboard shows the error.

## Creation wizard

1. **Template** (optional): pick a saved template, or type a name in *Save settings as template* to save the settings when you click Create. *Delete* removes the selected template.
2. **Basic settings**: name, port, CPU cores, memory, network, desktop login, harden, GPU.
3. **Mode**: Default, Ephemeral (with a timer) or Persistent (with a folder).
4. **OS and desktop**, or a custom image.
5. **Advanced** (Persistent only): custom username and home folder mapping.

All options are described in [Desktop Options](Desktop-Options).

## Image manager (`i`)

* **Installed** tab: VaultOS images (webtop, Kali Linux, apps and `vaultos-custom-*`), their size and whether a container uses them. Remove one image, or *Remove unused* to free disk space. Images that a container uses are kept.
* **App Store** tab: every OS / desktop and app for this machine (webtop, Kali Linux and the [apps](Desktop-Options#apps)), in three lists:
  * *Downloaded*: desktops on this machine, with size, *in use*, and *update available* or *up to date*.
  * *Available*: desktops not downloaded yet.
  * *Updates*: downloaded desktops with a newer image in the registry. The check runs when the tab opens and when you press *Check Updates*.

  *Download* / *Update* pulls the selected desktop. *Update All* pulls every desktop in *Updates*. *Remove* deletes a downloaded desktop that no container uses. A download shows a progress bar with a percentage.
* The create wizard also shows a progress bar with a percentage when it must download the image first.

Running containers keep the old image until you create them again.

## Web users, sessions and history (`w`)

Manage [VaultOS Web](VaultOS-Web) from the TUI. It uses the same files as `vaultos web`, so set the same `VAULTOS_HOME` for both.

* **Users** tab: add a user (name, role, password), change the role, reset the password, remove the user. The last admin cannot be removed or demoted.
* **Sessions** tab: who is logged in to the web, from which IP, since when and last activity (updated at least every 30 seconds while the user is active). *End session* logs the user out at their next request. Shows *not running* when the web server is not running.
* **History** tab: the web History (newest 500), filter by user.
* Every change is logged in the web History as the user `tui`. Changing a user's role or password, or removing the user, ends that user's web sessions, as in the web.
