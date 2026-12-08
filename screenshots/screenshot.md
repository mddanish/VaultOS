# VaultOS Screenshots & Visual Guide

## Dashboard Views

### Main Dashboard
The primary interface of VaultOS. 
- **Grid Layout**: Shows a responsive table of active containers, desktops and apps.
- **Columns**: Container ID, Name, Status, OS, Desktop, Host Port, live CPU and Memory, and the Expiration Timer.
- **Status Bar**: Docker version, host OS, CPUs and memory, container counts, and the number and size of downloaded VaultOS images.
- **Toolbar**: `Create`, `Start`, `Stop`, `Open`, `Logs`, `Shell`, `Expiry`, `Delete`, `Refresh`.

![Dashboard Grid](TUI2.png)

### Image Manager (`i`)
The *App Store* tab lists every desktop and app as *Downloaded*, *Available* and *Updates*, with size, in-use state and update status.

![Image Manager](TUI1.png)

---

## Container Creation Wizard

### Step 1: Mode Selection

#### Default Mode
The standard, quick-start configuration.
- **Template**: Use a saved template, or save these settings as one.
- **Name** and **Port**: A simple identifier (e.g., `vault1`) and the local host port (e.g., `3001`).
- **CPU, Memory, Desktop Login, Network, Harden and GPU**: Optional settings on the same step.
- **Mode Selected**: `Default`.

![Default Mode](Default.png)

#### Persistent Mode
For environments that require data retention.
- **Mode Selected**: `Persistent`.
- **Volume Path** (Step 2): A host path (e.g., `/data/vault2/config`) keeps `/config` data when the container is re-created.
- **Advanced Options** (Step 2): The checkbox "Enable Advanced Options" adds Step 3.

![Persistent Mode 1](Persistant1.png)

#### Ephemeral Mode
For temporary, disposable workspaces.
- **Mode Selected**: `Ephemeral`.
- **Timer Input** (Step 2): A timer field (e.g., `30s`, `2h`) sets the lifespan of the container.

![Ephemeral Mode](Epheremal1.png)

### Step 2: Distribution & Desktop, or App
Selecting the environment flavor.
- **OS or app type**: Alpine, Arch, Debian, Fedora, Ubuntu and Kali Linux, or an app type: Browser, Developer, Security or Office.
- **Desktop Environment**: The desktops available for that OS (XFCE, KDE, MATE, i3).
- **App**: For an app type, the app to run (for example Firefox). The Ephemeral example below runs Firefox.
- **Custom image**: Optional, replaces OS and Desktop.

![Distribution Selection](Persistant2.png)
![Ephemeral Desktop Selection](Epheremal2.png)

### Step 3: Advanced Configuration
Only available in Persistent mode with "Advanced Options" checked.
- **Custom User**: Replaces the default `abc` user with a custom username (e.g., `mario`).
- **Home Mapping**: Maps a host directory to the custom user's home (e.g., `/data/vault2/home` -> `/home/mario`).

![Advanced Config](Persistant3.png)

---

## Desktop Access

### In-Browser Session (`Browser.png`)
Once the container is running:
- **WebTop Interface**: Access the full Linux GUI directly from your browser (e.g., Chrome, Firefox).
- **Features**: Includes clipboard sharing, sound support (depending on image), and responsive resizing.
- **URL**: Accessible at `https://localhost:<PORT>`.

![Browser Desktop](Browser.png)
