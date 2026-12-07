# Installation

## Requirements

* **Docker**, installed and running.
  * Windows / Mac: [Docker Desktop](https://www.docker.com/products/docker-desktop/). On Windows, enable file sharing for the drive if you map folders.
  * Linux: `curl -fsSL https://get.docker.com -o get-docker.sh && sudo sh get-docker.sh`
* **Python 3.9** or higher.
* The `docker` command on `PATH` (only for the TUI shell feature).

## Install from PyPI

```bash
pip install vaultos
```

This installs the `vaultos` command with both interfaces.

## Install from source

```bash
git clone https://github.com/mddanish/VaultOS.git
cd VaultOS
python -m venv venv
source venv/bin/activate        # Windows: .\venv\Scripts\activate
pip install -r requirements.txt
```

From source, run `python main.py` instead of `vaultos` (or run `pip install .` to get the `vaultos` command).

## Start

| Interface | Command | Notes |
|-----------|---------|-------|
| Terminal UI | `vaultos` (or `python main.py`) | Opens the dashboard in the terminal. |
| VaultOS Web | `vaultos web` (or `python main.py web`) | First run asks for the `admin` password. Then open `http://127.0.0.1:8080/`. |

## Upgrade

```bash
pip install --upgrade vaultos
```

Your data in `~/.vaultos` is kept. See [Data and Configuration](Data-and-Configuration).
