import re

# Keep in sync with pyproject.toml (checked by tests/test_version.py)
VERSION = "1.24.0"

# Supported webtop tags. Enterprise Linux ("el") tags are deprecated upstream
# (linuxserver/docker-webtop, 07.05.26) and are no longer offered.
OS_DESKTOP_MAP = {
    "alpine": ["i3", "kde", "mate", "xfce"],
    "arch": ["i3", "kde", "mate", "xfce"],
    "debian": ["i3", "kde", "mate", "xfce"],
    "fedora": ["i3", "kde", "mate", "xfce"],
    "ubuntu": ["i3", "kde", "mate", "xfce"],
    "kali": ["xfce"],
}

# Single-app images from LinuxServer.io on the same Selkies base as webtop: they
# serve the app on HTTPS 3001 and keep settings in /config. Each app is its own
# repository with one multi-arch "latest" tag. Grouped like an OS, with the app
# as the "desktop", so the wizard, list, labels and App Store work unchanged.
APP_GROUPS = {
    "browser": ["firefox", "chromium", "brave", "librewolf", "ungoogled-chromium", "zen"],
    "developer": ["vscodium", "vscode", "github-desktop", "gitqlient", "sqlitebrowser"],
    "security": ["wireshark", "remmina", "keepassxc"],
    "office": ["libreoffice", "thunderbird", "obsidian"],
}
OS_DESKTOP_MAP.update(APP_GROUPS)
APP_REPO_PREFIX = "lscr.io/linuxserver/"
APP_TAG = "latest"
APP_LABELS = {
    "firefox": "Firefox", "chromium": "Chromium", "brave": "Brave", "librewolf": "LibreWolf",
    "ungoogled-chromium": "Ungoogled Chromium", "zen": "Zen Browser",
    "vscodium": "VSCodium", "vscode": "VS Code", "github-desktop": "GitHub Desktop",
    "gitqlient": "GitQlient", "sqlitebrowser": "DB Browser for SQLite",
    "wireshark": "Wireshark", "remmina": "Remmina", "keepassxc": "KeePassXC",
    "libreoffice": "LibreOffice", "thunderbird": "Thunderbird", "obsidian": "Obsidian",
}

OS_OPTIONS = [
    ("Alpine", "alpine"),
    ("Arch", "arch"),
    ("Debian", "debian"),
    ("Fedora", "fedora"),
    ("Ubuntu", "ubuntu"),
    ("Kali Linux", "kali"),
    ("Browser (app)", "browser"),
    ("Developer (app)", "developer"),
    ("Security (app)", "security"),
    ("Office (app)", "office"),
]

WEBTOP_REPO = "lscr.io/linuxserver/webtop"
# Kali Linux (Xfce) is a separate LinuxServer image on the same Selkies base,
# so it serves the desktop on HTTPS 3001 like webtop. One multi-arch tag.
KALI_REPO = "lscr.io/linuxserver/kali-linux"
KALI_TAG = "latest"

# Selkies-based webtop images serve the GUI over HTTPS on 3001.
# Port 3000 is plain HTTP and must be reverse-proxied, so it is not used.
CONTAINER_PORT = "3001/tcp"
LEGACY_CONTAINER_PORT = "3000/tcp"

# Labels written on every container VaultOS creates.
LABEL_APP = "app"
LABEL_APP_VALUE = "vaultOS"
LABEL_EXPIRES = "vaultos.expires"
LABEL_OS = "vaultos.os"
LABEL_DESKTOP = "vaultos.desktop"
LABEL_USER = "vaultos.user"
LABEL_NETWORK = "vaultos.network"
LABEL_PORT = "vaultos.port"
LABEL_HARDENED = "vaultos.hardened"
LABEL_GPU = "vaultos.gpu"

# Intel/AMD GPU device folder passed into a container for GPU acceleration (Linux).
GPU_DEVICE_PATH = "/dev/dri"

# bridge: Docker maps <port> to the container's HTTPS port.
# host: the container shares the host network; webtop listens on <port> (HTTPS)
# and <port>+1 (HTTP) via CUSTOM_HTTPS_PORT / CUSTOM_PORT.
NETWORK_MODES = ("bridge", "host")
DEFAULT_DESKTOP_USER = "abc"

TIMER_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
TIMER_PATTERN = re.compile(r"^\s*(\d+)\s*([smhd])\s*$", re.IGNORECASE)

USERNAME_PATTERN = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
RESERVED_USERNAMES = {"abc", "root"}


def is_app_group(os_name):
    """True for a single-app group (browser, developer, ...), False for a desktop OS."""
    return os_name in APP_GROUPS


def get_desktop_label(key):
    if not key:
        return "Unknown"
    if key in APP_LABELS:
        return APP_LABELS[key]
    return key.upper() if len(key) <= 3 else key.capitalize()


def parse_timer_seconds(timer_str):
    """Converts '30s', '15m', '2h' or '1d' to seconds. Raises ValueError on bad input."""
    m = TIMER_PATTERN.match(timer_str or "")
    if not m:
        raise ValueError(f"Invalid timer '{timer_str}'. Use a number followed by s, m, h or d (e.g. 30m).")
    seconds = int(m.group(1)) * TIMER_UNITS[m.group(2).lower()]
    if seconds <= 0:
        raise ValueError("Timer must be greater than zero.")
    return seconds


def validate_username(username):
    """Raises ValueError unless username is a safe Linux user name."""
    if not username or not USERNAME_PATTERN.match(username):
        raise ValueError(
            "Invalid username. Use lowercase letters, digits, '_' or '-', "
            "start with a letter or '_', max 32 characters."
        )
    if username in RESERVED_USERNAMES:
        raise ValueError(f"Username '{username}' is reserved.")
    return username


def validate_port(port):
    """Returns port as int. Raises ValueError if not in 1-65535."""
    try:
        value = int(port)
    except (TypeError, ValueError):
        raise ValueError(f"Invalid port '{port}'.")
    if not 1 <= value <= 65535:
        raise ValueError(f"Port {value} is out of range (1-65535).")
    return value


def image_tag_for(os_name, desktop, arch):
    """Returns the webtop tag for an OS/desktop pair (Kali: a name for custom-user builds)."""
    if os_name == "kali" or is_app_group(os_name):
        return f"{arch}-{os_name}-{desktop}"
    if os_name == "alpine" and desktop == "xfce":
        return "latest"
    return f"{arch}-{os_name}-{desktop}"


def image_ref_for(os_name, desktop, arch):
    """Full image reference for an OS/desktop pair."""
    if os_name == "kali":
        return f"{KALI_REPO}:{KALI_TAG}"
    if is_app_group(os_name):
        return f"{APP_REPO_PREFIX}{desktop}:{APP_TAG}"
    return f"{WEBTOP_REPO}:{image_tag_for(os_name, desktop, arch)}"


def app_for_image(image_ref):
    """(group, app) for an app image reference, or None."""
    if not image_ref or not image_ref.startswith(APP_REPO_PREFIX):
        return None
    repo = image_ref[len(APP_REPO_PREFIX):].split(":", 1)[0]
    for group, apps in APP_GROUPS.items():
        if repo in apps:
            return group, repo
    return None


def parse_os_desktop_from_tag(image_ref):
    """Best-effort (os, desktop) from a webtop or Kali image reference. Returns ('N/A', 'N/A') if unknown."""
    if image_ref and image_ref.startswith(KALI_REPO + ":"):
        return "kali", "xfce"
    app = app_for_image(image_ref)
    if app:
        return app
    if not image_ref or not image_ref.startswith(WEBTOP_REPO + ":"):
        return "N/A", "N/A"
    tag = image_ref.rsplit(":", 1)[-1]
    if tag == "latest":
        return "alpine", "xfce"
    parts = tag.split("-")
    if len(parts) >= 3 and parts[-2] in OS_DESKTOP_MAP:
        return parts[-2], parts[-1]
    if len(parts) == 2 and parts[0] in OS_DESKTOP_MAP:
        return parts[0], parts[1]
    return "N/A", "N/A"


# Labels used for containers made from a custom image (not a webtop OS/desktop pair).
CUSTOM_IMAGE_LABEL = "custom"

# name[:tag] with an optional registry host and port. Digests are not accepted.
IMAGE_REF_PATTERN = re.compile(
    r"^[a-z0-9]+(?:[._-][a-z0-9]+)*(?:\.[a-z0-9-]+)*(?::[0-9]{1,5})?"
    r"(?:/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*)*"
    r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?$"
)


def validate_image_ref(ref):
    """Returns a custom image reference with a tag (':latest' if none was given)."""
    ref = (ref or "").strip()
    if not ref or len(ref) > 255 or not IMAGE_REF_PATTERN.match(ref):
        raise ValueError("Image: use name[:tag], e.g. lscr.io/linuxserver/webtop:ubuntu-kde (lowercase name).")
    if ":" not in ref.rsplit("/", 1)[-1]:
        ref += ":latest"
    return ref


def catalog_entries(arch):
    """Every OS/desktop pair VaultOS offers: (os, desktop, image reference)."""
    return [
        (os_name, desktop, image_ref_for(os_name, desktop, arch))
        for os_name, desktops in OS_DESKTOP_MAP.items() for desktop in desktops
    ]


OS_LABELS = dict((value, label) for label, value in OS_OPTIONS)
# Shorter names for the container list and App Store
OS_LABELS.update({"browser": "Browser", "developer": "Developer", "security": "Security", "office": "Office"})


def format_os_label(os_name):
    if not os_name or os_name == "N/A":
        return "N/A"
    return OS_LABELS.get(os_name, os_name.capitalize())


def format_desktop_label(desktop):
    return get_desktop_label(desktop) if desktop and desktop != "N/A" else "N/A"


DEFAULT_CPUS = 2
DEFAULT_MEMORY_GB = 1

WEB_USER_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,32}$")


def validate_cpus(value, host_cpus=None):
    """Returns CPU cores as float. Raises ValueError if <= 0 or above host_cpus."""
    try:
        cpus = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"Invalid CPU value '{value}'.")
    if cpus <= 0:
        raise ValueError("CPU cores must be greater than zero.")
    if host_cpus and cpus > host_cpus:
        raise ValueError(f"CPU cores ({cpus:g}) exceed host cores ({host_cpus}).")
    return cpus


def validate_memory_gb(value):
    """Returns memory in GB as float. Raises ValueError if below 0.5."""
    try:
        gb = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"Invalid memory value '{value}'.")
    if gb < 0.5:
        raise ValueError("Memory must be at least 0.5 GB.")
    return gb


def validate_web_login(user, password):
    """
    Checks the optional webtop HTTP login. Returns (user, password); empty strings
    mean no login. A user without a password is rejected (webtop ignores it).
    """
    user = (user or "").strip()
    password = password or ""
    if user and not WEB_USER_PATTERN.match(user):
        raise ValueError("Invalid login user. Use letters, digits, '.', '_' or '-' (max 32).")
    if user and not password:
        raise ValueError("Login user needs a password.")
    if password and len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    return user, password


def format_bytes(n):
    """1536 -> '1.5K', 1073741824 -> '1.0G'."""
    value = float(n)
    for unit in ("B", "K", "M", "G", "T"):
        if value < 1024 or unit == "T":
            return f"{value:.0f}{unit}" if unit == "B" else f"{value:.1f}{unit}"
        value /= 1024


def validate_network_mode(mode):
    """Returns the network mode ('bridge' when empty). Raises ValueError if unknown."""
    mode = (mode or "bridge").lower()
    if mode not in NETWORK_MODES:
        raise ValueError(f"Unknown network mode '{mode}'. Use bridge or host.")
    return mode


def host_mode_ports(port):
    """(https_port, http_port) a host-network container listens on."""
    port = validate_port(port)
    if port + 1 > 65535:
        raise ValueError("In host mode the port must be at most 65534 (HTTP uses port + 1).")
    return port, port + 1
