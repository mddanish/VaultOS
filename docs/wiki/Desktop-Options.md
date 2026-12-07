# Desktop Options

These options are the same in the TUI wizard and in the web *Create* tab, unless a line says *TUI only*.

## Name and port

* **Name**: the container name, for example `dev-box`.
* **Port**: the port on your computer, for example `3001`. Open the desktop at `https://localhost:<port>`. The port must be free.

The desktop uses HTTPS with a self-signed certificate. Accept the browser warning. HTTPS is required: video and audio use WebCodecs, which browsers block over plain HTTP.

## Mode

| Mode | Description |
|------|-------------|
| Default | A quick Alpine / XFCE desktop. |
| Ephemeral | Deleted automatically after a timer: a number with `s`, `m`, `h` or `d`, for example `30m` or `2h`. |
| Persistent | Maps a folder on your computer into the container, so data is kept. |

## OS and desktop

| OS | Desktops |
|----|----------|
| Alpine, Arch, Debian, Fedora, Ubuntu | i3, KDE, MATE, XFCE |
| Kali Linux | XFCE |

Kali Linux uses the LinuxServer image `lscr.io/linuxserver/kali-linux:latest` (amd64 and arm64). It serves the desktop like webtop (HTTPS on port 3001) and supports the same options.

Enterprise Linux (`el`) images are deprecated upstream and are not offered.

## Apps

Instead of a full desktop, a container can run one app. Choose the app type as the OS (*Browser*, *Developer*, *Security* or *Office*), then the app:

| Type | Apps |
|------|------|
| Browser | Firefox, Chromium, Brave, LibreWolf, Ungoogled Chromium, Zen Browser |
| Developer | VSCodium, VS Code, GitHub Desktop, GitQlient, DB Browser for SQLite |
| Security | Wireshark, Remmina, KeePassXC |
| Office | LibreOffice, Thunderbird, Obsidian |

* Each app is a LinuxServer image (`lscr.io/linuxserver/<app>:latest`, amd64 and arm64) on the same base as webtop. It is served in the browser over HTTPS on port 3001, like a desktop.
* Persistent and Ephemeral mode, network, CPU, memory, desktop login, harden and GPU work as for desktops. *Default* mode always uses the Alpine XFCE desktop.
* Advanced options (custom username and home folder) are for desktops only. The wizard and the web form turn them off when an app is chosen.
* Apps appear in the App Store next to the desktops, and in the container list as type and app (for example *Browser* / *Firefox*).

**Custom image**: enter `name[:tag]`, for example a webtop image you built with extra apps. It replaces the OS / desktop choice. It must serve the desktop like webtop (HTTPS on port 3001). The list shows `Custom` as OS and desktop.

## Network

* **Bridge** (default): Docker maps your port to the container.
* **Host**: the container shares the host network. The desktop listens on your port (HTTPS) and port + 1 (HTTP). Both ports must be free. Full support on Linux only; Docker Desktop on Windows / Mac has limits.

## Resources

* **CPU cores**: default 2. Must be more than 0 and not more than the host's cores.
* **Memory**: default 1 GB. Minimum 0.5 GB.

## Desktop login

Set a password (min 8 characters) to require a login. The login user defaults to `abc` (letters, digits, `.`, `_`, `-`, max 32). Leave the password empty for no login. This is HTTP basic auth: use it only on a trusted local network.

## Harden desktop

Sets webtop's `HARDEN_DESKTOP`. The desktop user loses `sudo`, terminals and "open with" tools, and browser file transfers are off. The list shows `(hardened)`. Admins can still use the TUI and web shell, which runs through the Docker API (`exec`).

## GPU acceleration

Passes the host's `/dev/dri` into the container for hardware graphics and video. Needs a Linux host with an Intel or AMD GPU. NVIDIA needs the NVIDIA Container Toolkit and is not covered. Creation fails with a clear message if `/dev/dri` is missing. The list shows `(gpu)`.

## Advanced (Persistent mode)

* **Custom username**: replaces the default `abc`. Lowercase letters, digits, `_` and `-`. `abc` and `root` are reserved. The account has no password (locked) and has passwordless `sudo`. VaultOS builds a `vaultos-custom-*` image and patches the init scripts for the new user.
* **Home folder mapping**: maps a folder on your computer as the user's home.
* In the web, turn on *Advanced options* in the create form; both fields are then required.
