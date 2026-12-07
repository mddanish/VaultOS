# VaultOS
### A Simple Desktop Container Manager

VaultOS is a terminal-based user interface (TUI), with an optional web dashboard, for managing "Desktop" Docker containers. It allows you to effortlessly spin up ephemeral or persistent Linux desktop environments (like Alpine XFCE, Ubuntu KDE, etc.) accessible directly via your web browser.

Built with Python and [Textual](https://textual.textualize.io/).

![VaultOS Dashboard](https://raw.githubusercontent.com/mddanish/VaultOS/main/screenshots/TUI2.png)

---

## 🏗️ Features

*   **Dashboards**: Real-time overview of active containers with connection status and live CPU / memory usage, plus Docker host details and the downloaded VaultOS images.
*   **Desktop Login**: Optional username and password for the web desktop (webtop HTTP basic auth).
*   **Resource Limits**: Choose CPU cores and memory per container.
*   **Templates**: Save wizard settings as named presets and reuse them (shared by the TUI and the web).
*   **Hardened Desktops**: Optional lock-down for shared or kiosk-style desktops.
*   **GPU Acceleration**: Optional Intel/AMD GPU passthrough (`/dev/dri`) on Linux hosts.
*   **Image Cleanup**: See which VaultOS images are unused and free disk space. Only VaultOS's own tags are removed; images any container uses are kept.
*   **App Store**: Every desktop (webtop and Kali Linux) and app as *Downloaded*, *Available* and *Updates*; download, update or remove with a percentage progress bar (TUI and web). Custom images in the wizard.
*   **VaultOS Web**: Manage containers from a browser (`vaultos web`) with users, roles and session history.
*   **Quick Actions**: Open a desktop in your browser, change or remove an expiry, and delete with confirmation.
*   **Creation Wizard**: Step-by-step wizard to deploy new desktops.
    *   **Multiple Distros**: Alpine, Arch, Debian, Fedora, Ubuntu and Kali Linux.
    *   **Desktop Environments**: XFCE, KDE, MATE, i3.
    *   **Apps**: Run one app instead of a full desktop: browsers (Firefox, Chromium, Brave, LibreWolf, Ungoogled Chromium, Zen), developer tools (VSCodium, VS Code, GitHub Desktop, GitQlient, DB Browser for SQLite), security (Wireshark, Remmina, KeePassXC) and office (LibreOffice, Thunderbird, Obsidian).
*   **Modes**:
    *   **Ephemeral**: Temporary disposable desktops with auto-expiry timers (e.g., "30s", "15m", "1h", "1d").
    *   **Persistent**: Durable environments with data persistence.
*   **Advanced Configuration**: Custom usernames, home directory mapping, and service script patching.
*   **Cross-Platform**: Automatic path handling for Windows and Linux.

---

## 💡 Why VaultOS?

VaultOS serves as a lightweight, terminal-centric alternative to robust but complex solutions like **KASM Workspaces**.

*   **vs KASM**: KASM is a full enterprise suite requiring significant setup and resources. **VaultOS** is designed for developers and power users who want *instant*, disposable, or persistent desktops directly from their CLI without managing heavy infrastructure.
*   **Simplicity**: No database or extra services—just Python, Docker, and your terminal. The web dashboard is optional and runs from the same package.

---

## ⚙️ Prerequisites

### 1. Docker
You must have Docker installed and running.

*   **Windows / Mac**: Download [Docker Desktop](https://www.docker.com/products/docker-desktop/).
    *   *Windows Tip*: Ensure "File Sharing" is enabled for your C: drive if mapping volumes.
*   **Linux**:
    ```bash
    curl -fsSL https://get.docker.com -o get-docker.sh
    sudo sh get-docker.sh
    ```

### 2. Python
Requires **Python 3.9** or higher.

---

## 🚀 Installation & Quick Start

### From PyPI
```bash
pip install vaultos
vaultos          # terminal UI
vaultos web      # web dashboard
```

### From Source

#### 1. Download & Extract
Clone the repository or download the ZIP file and extract it to a folder (e.g., `vaultos`).

#### 2. Setup Environment

**Windows (PowerShell)**:
```powershell
# Navigate to folder
cd vaultos

# Create Virtual Environment
python -m venv venv

# Activate
.\venv\Scripts\activate

# Install Dependencies
pip install -r requirements.txt
```

**Linux / Mac**:
```bash
# Navigate to folder
cd vaultos

# Create Virtual Environment
python3 -m venv venv

# Activate
source venv/bin/activate

# Install Dependencies
pip install -r requirements.txt
```

---

## 🎮 Usage Guide

Start the application:
```bash
python main.py
```

Or install it as a package (`pip install .` or `pip install vaultos`) and run `vaultos`.

📖 Full documentation: [VaultOS Wiki](https://github.com/mddanish/VaultOS/wiki)

### TUI and Web
Both interfaces manage the same containers and can run at the same time.

| Feature | TUI | Web |
|---------|:---:|:---:|
| List, open, start, stop, delete | ✅ | ✅ |
| Create (mode, OS/desktop, custom image, network, CPU, memory, login, harden, GPU) | ✅ | ✅ |
| Custom username and home folder (Advanced) | ✅ | ✅ |
| Live CPU / memory | ✅ | ✅ |
| Docker status and downloaded VaultOS images | ✅ | ✅ |
| Change expiry / never expire | ✅ | ✅ |
| App Store (download, update, remove desktops, with progress) | ✅ | ✅ |
| Container logs (follow new lines) | ✅ | ✅ |
| Remove one or all unused VaultOS images (also custom builds) | ✅ | ✅ |
| Templates (shared file) | ✅ | ✅ |
| Shell | ✅ | ✅ |
| Users, roles, sessions, history | ✅ | ✅ |

### Running Tests
```bash
python -m pytest
```
Docker integration tests (`tests/test_docker_integration.py`) need a running Docker daemon. They pull images and create real containers, and are skipped when no daemon is reachable.

### The Dashboard
*   **Navigation**: Use arrow keys to select containers.
*   **Status bar**: Docker version, host OS, CPUs and memory, container counts, and the number and size of downloaded VaultOS images.
*   **Buttons**: Create, Start, Stop, Open, Logs, Shell, Expiry, Delete, Refresh. Start and Stop have no key.
*   **Keybindings**:
    *   `c`: Create New Container
    *   `o`: Open selected desktop in browser
    *   `e`: Change expiry (new time left, or Never Expire)
    *   `l`: View logs of selected container (follows new lines; `f` toggles follow, `Esc` closes)
    *   `s`: Open a shell in a popup as the desktop user (`abc` or your custom user). Type `exit`, press `Ctrl+]` or click *Close* to return to the dashboard. Full-screen programs (`top`, `vi`, `nano`) work, and the shell follows the popup size.
    *   `S`: Open a root shell in a popup
    *   `i`: Manage images. *Installed* tab: list VaultOS images (webtop, Kali Linux, apps and `vaultos-custom-*`), remove one, or remove all unused. *App Store* tab: every OS/desktop for this machine (including Kali Linux and the apps), in three lists: *Downloaded*, *Available* and *Updates* (downloaded desktops with a newer image in the registry; checked when the tab opens and with *Check Updates*). *Download* / *Update* pulls the selected desktop, *Update All* pulls every desktop in *Updates*, *Remove* deletes a downloaded desktop no container uses. Downloads show a progress bar with a percentage. Running containers keep the old image until they are re-created.
    *   `w`: Web users, sessions and history (same files as `vaultos web`). *Users*: add, change role, reset password, remove. *Sessions*: who is logged in to the web; *End session* logs them out. *History*: the web History, filter by user. Changes are logged in History as the user `tui`, and changing a user's role or password, or removing the user, ends that user's web sessions.
    *   `d`: Delete selected container (asks for confirmation)
    *   `r`: Refresh List
    *   `q`: Quit
    *   `?`: About / Developer Info

### Creating a Desktop Container
1.  Press `c` to open the Wizard.
2.  **Template (optional)**: Pick a saved template to fill in the wizard, or type a name in *Save settings as template* to save this wizard's settings when you click Create. Templates are stored in `~/.vaultos/templates.json`; container name, port and the login password are never saved. *Delete* removes the selected template.
3.  **Basic Config**: Set a name (e.g., `dev-box`), a local port (e.g., `3001`), CPU cores and memory (default 2 cores, 1 GB).
    *   **Network**: *Bridge* (default) maps your port to the container. *Host* shares the host's network: the desktop listens directly on your port (HTTPS) and port + 1 (HTTP), and both must be free. Host networking is fully supported on Linux; Docker Desktop on Windows/Mac has limits.
    *   **Harden desktop (optional)**: Sets webtop's `HARDEN_DESKTOP`: the desktop user loses `sudo`, terminals and "open with" tools, and browser file transfers are off. Hardened containers show `(hardened)` after their name. Admins can still use the dashboard's shell (`s` / `S`) and the web shell, which runs through the Docker API (`exec`).
    *   **GPU acceleration (optional)**: Passes the host's `/dev/dri` into the container for hardware-accelerated graphics and video. Needs a Linux host with an Intel or AMD GPU (NVIDIA needs the NVIDIA Container Toolkit and is not covered). Creation fails with a clear message if `/dev/dri` is missing. GPU containers show `(gpu)` after their name.
    *   **Desktop Login (optional)**: Set a password (min 8 characters) to require a login. The login user defaults to `abc`. Leave the password empty for no login. This is basic auth, suitable only for a trusted local network.
4.  **Choose Mode**:
    *   **Default**: Quick Alpine/XFCE box.
    *   **Ephemeral**: Add a timer (`s`, `m`, `h` or `d`, e.g. `30m`, `2h`) to auto-delete the container.
    *   **Persistent**: Map a local folder to safeguard your data.
5.  **OS Selection**: Choose your flavor (Ubuntu, Arch, etc.), or enter a **custom image** (`name[:tag]`, e.g. a webtop image you built with extra apps). A custom image replaces the OS/Desktop choice and must serve the desktop like webtop does (HTTPS on port 3001). Its containers show `Custom` as OS and Desktop.
6.  **Advanced (Persistent Only)**: 
    *   Define a **Custom Username** (replaces the default `abc`). Lowercase letters, digits, `_` and `-` only; `abc` and `root` are reserved. The account has no password (locked) and keeps passwordless `sudo`, like the default `abc` user.
    *   Map your Home Directory for seamless file access.
    *   *Note: VaultOS automatically patches system scripts to ensure VNC works with your custom user.*

### Accessing the Desktop
Once running, open your browser and go to:
`https://localhost:<PORT>` (e.g., https://localhost:3001)

VaultOS maps your port to the container's HTTPS port `3001`. The certificate is self-signed, so accept the browser warning. HTTPS is required for full functionality (video/audio use WebCodecs, which browsers block over plain HTTP).

### VaultOS Web
Manage containers from a browser instead of the terminal (see *TUI and Web* above for what it covers):
```bash
python main.py web            # or: vaultos web
```
![VaultOS Web](https://raw.githubusercontent.com/mddanish/VaultOS/main/screenshots/Web.png)

*   The first run creates the user `admin` and asks for its password (min 8 characters). Then open `http://127.0.0.1:8080/` and log in.
*   The page works offline: Bootstrap, its icons and xterm.js ship with VaultOS (see `web/static/vendor/LICENSES.md`).
*   Options: `--host` (default `127.0.0.1`, this computer only) and `--port` (default `8080`).
*   **Roles**:
    *   `admin`: everything below, plus the *Users*, *Sessions* and *History* tabs.
    *   `operator`: create, start, stop, delete and open containers.
    *   `viewer`: list and open containers.
*   **Users** tab (admin): add users, change roles, reset passwords, remove users. The last admin cannot be removed or demoted, and nobody can remove their own account. A changed role takes effect at once; changing a user's role or password, or removing them, ends their sessions.
*   **Sessions** tab (admin): who is logged in, from which IP, since when and last activity. *End session* logs a user out.
*   **History** tab (admin): logins (including failed ones), logouts, desktop opens and every action, with time, user, target, IP and result. Filter by user. Passwords are never logged. The history is kept in `~/.vaultos/web_history.jsonl`.
*   **App Store** tab: every desktop (webtop and Kali Linux) and app as *Downloaded*, *Available* and *Updates* cards. *Check for updates* compares downloaded desktops with the registry (cached 10 minutes). Operators and admins can *Download*, *Update*, *Update all* and *Remove* (not for images in use). Downloads run one at a time on the server with a percentage and progress bar, keep running when the page is closed, and are logged in *History*. Viewers see the store but cannot change it.
*   **Advanced options** (persistent mode): the create form's *Advanced options* switch sets a custom desktop user name and a host folder mounted as its home, like the TUI wizard's Advanced step.
*   **Shell** (operator, admin): *Shell* in a running container's ⋮ menu opens a terminal in a dialog as the desktop user; *Root shell* is for admins only. Type `exit` or close the dialog to end it. Logged in *History* as `open shell` / `open root shell`.
*   **Templates** (operator, admin): the create form can *Use template* to fill in its settings, *Save settings as template* when you click Create, and delete a template. Same `~/.vaultos/templates.json` as the TUI wizard; name, port and the login password are never saved.
*   **CPU / Memory** (every role): live CPU % and memory use / limit of running containers with small bars, updated every 5 seconds (one sample is shared by all users).
*   **More actions** (⋮, operator, admin): *Logs*, *Change expiry* and *Delete*.
*   **Logs** (operator, admin): *Logs* in the ⋮ menu shows its last 500 log lines and follows new lines every 2 seconds (switch *Follow new lines* off to stop), like `l` in the TUI. Opening a log is logged in *History*.
*   **Change expiry** (operator, admin): *Change expiry* in the ⋮ menu sets a new time left from now (e.g. `30m`, `2h`, `1d`) or *Never expire*, like `e` in the TUI. Logged in *History*.
*   **Docker** tab (every role): Docker engine and API version, host OS, CPUs and memory, and the downloaded VaultOS images with size, date and whether a container uses them. Operators and admins can *Remove* an unused image (including `vaultos-custom-*` builds) or *Remove all unused*, like the TUI's *Installed* tab; images in use or downloading are kept. Logged in *History*.
*   **Account** tab: every user can change their own password.
*   Users can also be managed from the command line (each option runs and exits):
    ```bash
    vaultos web --list-users
    vaultos web --add-user dana --role operator     # asks for a password
    vaultos web --set-password --user dana          # default user: admin
    vaultos web --remove-user dana
    ```
*   Users are stored with salted PBKDF2 password hashes in `~/.vaultos/web.json` (file mode 0600). A `web.json` from VaultOS 1.9.0 is read as the user `admin`.
*   Security: sessions last 8 hours and end when the server restarts; 5 wrong passwords lock logins for 60 seconds. The server speaks plain HTTP. Operators and admins control Docker on this machine (including mounting host folders), so only use `--host 0.0.0.0` on a trusted network behind a TLS reverse proxy.

---

## 📸 Screenshots

### Container Creation Wizard

**1. Smart Defaults (Step 1)**  
*Quickly configure the basic container properties.*
![Step 1 Default](https://raw.githubusercontent.com/mddanish/VaultOS/main/screenshots/Default.png)

**2. Ephemeral Mode**  
*Set up disposable environments with auto-expiry timers.*
![Ephemeral Mode](https://raw.githubusercontent.com/mddanish/VaultOS/main/screenshots/Epheremal1.png)

**3. Persistent Mode & Advanced Options**  
*Configure data persistence and enable advanced settings.*
![Persistent Mode](https://raw.githubusercontent.com/mddanish/VaultOS/main/screenshots/Persistant1.png)

**4. Advanced User Configuration**  
*Define custom usernames and map home directories for seamless integration.*
![Advanced Config](https://raw.githubusercontent.com/mddanish/VaultOS/main/screenshots/Persistant3.png)

### The Dashboard

**Dynamic Grid & Status**  
*Monitor container health, expiry times, and resource usage.*
![Dashboard View](https://raw.githubusercontent.com/mddanish/VaultOS/main/screenshots/TUI2.png)

### In-Browser Experience

**Seamless Desktop Access**  
*Access your full Linux Desktop environment directly in the browser via WebTop technology. No VNC client required.*
![Web Desktop](https://raw.githubusercontent.com/mddanish/VaultOS/main/screenshots/Browser.png)

---

## ⚠️ Important Notes & Warnings

*   **WebSocket Issues**: If you use a custom username and experience disconnection, ensure you are using the latest version of VaultOS. The application patches internal container scripts (`/etc/cont-init.d`) to match your username.
*   **Volume Permissions**: On Linux, creating persistent volumes might result in files owned by `root` or `1000:1000`. VaultOS attempts to `chown` directories, but user-namespace remapping in standard Docker can vary.
*   **Distros**: Alpine, Arch, Debian, Fedora and Ubuntu, each with i3, KDE, MATE or XFCE, plus Kali Linux with XFCE (`lscr.io/linuxserver/kali-linux`).
*   **Apps**: Single-app LinuxServer images (`lscr.io/linuxserver/<app>`) on the same base as webtop. A custom username and home folder are for desktops only.
*   **Enterprise Linux**: `el` images are deprecated upstream and are no longer offered.
*   **Resource Limits**: Containers default to **2 CPU Cores** and **1GB RAM**. You can change this per container in the wizard; CPU cannot exceed the host's core count.
*   **Expiry Changes**: Docker labels cannot change after creation, so expiry changes are saved in `~/.vaultos/expiry.json`. They apply only on this machine, in both the TUI and the web.
*   **Data Folder**: `~/.vaultos` holds `expiry.json`, `templates.json`, `web.json` and `web_history.jsonl`. Set `VAULTOS_HOME` to use another folder (set it the same way for the TUI and the web).

---

## 🔮 Roadmap

### TUI Enhancements
*   [x] Live CPU / memory usage per container.
*   [x] Open in browser, change expiry, confirm delete.
*   [x] Desktop login and per-container resource limits.
*   [x] Live Log Viewer within the TUI.
*   [x] Direct Shell Access (`exec`) from the dashboard, in a popup terminal.
*   [x] Network Configuration (Bridge/Host mode toggles).
*   [x] App Store of desktops (download, update, remove, update check) and custom images.

### VaultOS Web
*   [x] **Web-Based Interface**: Browser dashboard to manage containers without a terminal (`vaultos web`).
*   [x] **Login**: Session cookies and login lockout.
*   [x] **User Roles**: Multiple users with admin, operator and viewer roles.
*   [x] **Session History**: Active sessions, plus a history of logins, desktop opens and actions.

---

## 👨‍💻 Developer Guide

**Author**: Mohammed Danish Amber  
**Email**: md.danish.amber@live.com  
**Repository**: [github.com/mddanish/VaultOS](https://github.com/mddanish/VaultOS)  
**Wiki**: [github.com/mddanish/VaultOS/wiki](https://github.com/mddanish/VaultOS/wiki)

*Built with ❤️ for the open-source community.*

---

## 🏆 Credits & Acknowledgments

*   **[LinuxServer.io](https://www.linuxserver.io/)**: A massive thank you to the LSIO team for their incredible work on [Webtop](https://docs.linuxserver.io/images/docker-webtop) Docker images. VaultOS relies heavily on these high-quality, base images to provide smooth, functional desktop environments.

---

## 📜 License

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)**.

You are free to use, modify, and distribute this software.

See [LICENSE](https://github.com/mddanish/VaultOS/blob/main/LICENSE) for more details.
