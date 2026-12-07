import hashlib
import io
import os
import platform
import socket
import time
import uuid
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor

import docker
from docker.errors import NotFound

from config import (
    CONTAINER_PORT,
    CUSTOM_IMAGE_LABEL,
    DEFAULT_DESKTOP_USER,
    DEFAULT_CPUS,
    DEFAULT_MEMORY_GB,
    GPU_DEVICE_PATH,
    LABEL_APP,
    LABEL_APP_VALUE,
    LABEL_DESKTOP,
    LABEL_EXPIRES,
    LABEL_GPU,
    LABEL_HARDENED,
    LABEL_NETWORK,
    LABEL_OS,
    LABEL_PORT,
    LABEL_USER,
    LEGACY_CONTAINER_PORT,
    KALI_REPO,
    WEBTOP_REPO,
    app_for_image,
    catalog_entries,
    is_app_group,
    image_ref_for,
    image_tag_for,
    parse_os_desktop_from_tag,
    parse_timer_seconds,
    validate_cpus,
    validate_image_ref,
    validate_memory_gb,
    validate_network_mode,
    host_mode_ports,
    validate_port,
    validate_username,
    validate_web_login,
)
from expiry_store import ExpiryStore

NAME_PREFIX = "vaultos-"


def build_custom_dockerfile(base_image, username):
    """
    Returns a Dockerfile that renames the LSIO 'abc' user to `username`.
    `username` must already be validated with config.validate_username.
    The account password stays locked; sudo works without a password,
    the same as the stock 'abc' user.
    """
    validate_username(username)
    # Detect the distro at build time: tags do not reliably say which base an image uses.
    install = "if command -v apk >/dev/null 2>&1; then apk add --no-cache sudo shadow bash; fi && "
    return f"""
FROM {base_image}
ENV USER={username}
ENV HOME=/home/{username}
RUN {install}usermod -l {username} abc && \\
    (groupmod -n {username} abc || true) && \\
    if [ -d "/home/abc" ]; then mv /home/abc /home/{username}; else mkdir -p /home/{username}; fi && \\
    usermod -d /home/{username} {username} && \\
    ln -s /home/{username} /home/abc && \\
    chown -R {username}:{username} /home/{username} && \\
    (chown -R {username}:{username} /config || true) && \\
    (find /etc/cont-init.d /etc/services.d /etc/s6-overlay -type f \\
        -exec sed -i 's/abc/{username}/g' {{}} + || true) && \\
    passwd -l {username} && \\
    mkdir -p /etc/sudoers.d && \\
    echo '{username} ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/{username} && \\
    chmod 0440 /etc/sudoers.d/{username}
"""


def is_port_free(port):
    """True if nothing on the host listens on `port`."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def get_network_mode(container):
    """'host' or 'bridge'."""
    labels = container.labels or {}
    if labels.get(LABEL_NETWORK) == "host":
        return "host"
    mode = (container.attrs.get("HostConfig") or {}).get("NetworkMode")
    return "host" if mode == "host" else "bridge"


def get_host_port(container):
    """Host port of the webtop GUI (HTTPS), or 'N/A'."""
    if get_network_mode(container) == "host":
        return (container.labels or {}).get(LABEL_PORT) or "N/A"
    ports = container.attrs.get("NetworkSettings", {}).get("Ports") or {}
    for key in (CONTAINER_PORT, LEGACY_CONTAINER_PORT):
        if ports.get(key):
            return ports[key][0].get("HostPort", "N/A")
    return "N/A"


def compute_stats(raw):
    """
    (cpu_percent, mem_used_bytes, mem_limit_bytes) from a Docker stats sample,
    or None when the sample has no usable data (e.g. container just stopped).
    """
    try:
        cpu, pre = raw["cpu_stats"], raw.get("precpu_stats") or {}
        cpu_delta = cpu["cpu_usage"]["total_usage"] - pre.get("cpu_usage", {}).get("total_usage", 0)
        sys_delta = cpu.get("system_cpu_usage", 0) - pre.get("system_cpu_usage", 0)
        online = cpu.get("online_cpus") or len(cpu["cpu_usage"].get("percpu_usage") or []) or 1
        cpu_pct = (cpu_delta / sys_delta) * online * 100.0 if sys_delta > 0 and cpu_delta >= 0 else 0.0

        mem = raw["memory_stats"]
        detail = mem.get("stats") or {}
        # Same as `docker stats`: exclude page cache (cgroup v2: inactive_file, v1: total_inactive_file)
        cache = detail.get("inactive_file", detail.get("total_inactive_file", 0))
        used = max(mem["usage"] - cache, 0)
        return cpu_pct, used, mem.get("limit", 0)
    except (KeyError, TypeError):
        return None


# Opens the user's home and starts bash when the image has it, else sh.
SHELL_SCRIPT = 'cd "$HOME" 2>/dev/null; if command -v bash >/dev/null 2>&1; then exec bash -l; else exec sh -l; fi'


def get_shell_user(container):
    """Desktop user of a container (custom username or LSIO's default 'abc')."""
    return (container.labels or {}).get(LABEL_USER) or DEFAULT_DESKTOP_USER


SHELL_TERM = "xterm-256color"


class PullProgress:
    """
    Overall percentage of a `docker pull` from its stream of layer events.
    Each layer counts 80% for its download and 20% for its extraction.
    The percentage never goes down, also when Docker announces more layers.
    """
    DOWNLOAD_SHARE = 0.8

    def __init__(self):
        self.layers = {}   # layer id -> [download fraction, extract fraction]
        self.percent = 0.0
        self.done = False

    @staticmethod
    def _fraction(chunk):
        detail = chunk.get("progressDetail") or {}
        total = detail.get("total") or 0
        return min(1.0, detail.get("current", 0) / total) if total else 0.0

    def feed(self, chunk):
        """Takes one decoded pull event. Returns the overall percentage (0-100)."""
        status = chunk.get("status", "")
        layer = chunk.get("id")
        if status.startswith("Status:") or status.startswith("Digest:"):
            self.done = status.startswith("Status:")
            if self.done:
                self.percent = 100.0
            return self.percent
        if not layer or status.startswith("Pulling from"):
            return self.percent
        state = self.layers.setdefault(layer, [0.0, 0.0])
        if status == "Downloading":
            state[0] = max(state[0], self._fraction(chunk))
        elif status in ("Verifying Checksum", "Download complete"):
            state[0] = 1.0
        elif status == "Extracting":
            state[0], state[1] = 1.0, max(state[1], self._fraction(chunk))
        elif status in ("Pull complete", "Already exists"):
            state[0] = state[1] = 1.0
        share = self.DOWNLOAD_SHARE
        total = sum(share * d + (1 - share) * e for d, e in self.layers.values()) / len(self.layers)
        # Stay below 100 until Docker reports the pull as finished
        self.percent = max(self.percent, min(99.0, total * 100))
        return self.percent


class ShellSession:
    """Interactive shell in a container: a Docker exec with a TTY and a raw socket."""

    def __init__(self, api, exec_id, sock):
        self.api = api
        self.exec_id = exec_id
        self._sock = sock
        # docker-py wraps the socket (SocketIO) on Unix; the raw socket has send/recv
        self._raw = getattr(sock, "_sock", sock)

    def send(self, data):
        self._raw.sendall(data)

    def recv(self, size=65536):
        """Shell output. b"" when the shell has ended."""
        return self._raw.recv(size)

    def resize(self, rows, cols):
        self.api.exec_resize(self.exec_id, height=rows, width=cols)

    def exit_code(self):
        return self.api.exec_inspect(self.exec_id).get("ExitCode")

    def close(self):
        # Shutdown ends the shell's input and wakes a blocked recv. The socket itself is
        # closed through docker-py's response: closing the socket first makes that
        # response print "I/O operation on closed file" when it is garbage collected.
        try:
            self._raw.shutdown(socket.SHUT_RDWR)
        except Exception:
            try:
                self._raw.close()  # Sockets without shutdown (Windows named pipes)
            except Exception:
                pass
        # Close docker-py's HTTP response now, in the right order, instead of at garbage collection
        response = getattr(self._sock, "_response", None)
        if response is not None:
            try:
                response.close()
            except Exception:
                pass


CUSTOM_IMAGE_PREFIX = "vaultos-custom-"


def parse_log_timestamp(stamp):
    """Seconds since the epoch from a Docker log timestamp (RFC 3339, nanoseconds), or None."""
    if not stamp.endswith("Z") or "T" not in stamp:
        return None
    base, _, fraction = stamp[:-1].partition(".")
    try:
        when = datetime.strptime(base, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    digits = (fraction + "000000")[:6] if fraction.isdigit() else "0"
    return when.timestamp() + int(digits) / 1e6


def is_vaultos_tag(tag):
    """Tags VaultOS manages: webtop, Kali and app base images and its custom-user builds."""
    return tag.startswith((WEBTOP_REPO + ":", KALI_REPO + ":", CUSTOM_IMAGE_PREFIX)) or app_for_image(tag) is not None


def is_hardened(container):
    return (container.labels or {}).get(LABEL_HARDENED) == "true"


def has_gpu(container):
    return (container.labels or {}).get(LABEL_GPU) == "true"


def gpu_available(path=GPU_DEVICE_PATH):
    """True if this host has a GPU device folder to pass into containers."""
    return os.path.isdir(path)


def display_name(container):
    """Container name with markers for its options, e.g. 'vaultos-a (hardened, gpu)'."""
    marks = [m for m, on in (("hardened", is_hardened(container)), ("gpu", has_gpu(container))) if on]
    return f"{container.name} ({', '.join(marks)})" if marks else container.name


def has_persistent_data(container):
    """True if the container has a host folder mounted (persistent mode)."""
    return any(m.get("Type") == "bind" for m in container.attrs.get("Mounts") or [])


def get_os_desktop(container):
    """(os, desktop) from VaultOS labels, falling back to the image tag."""
    labels = container.labels or {}
    if labels.get(LABEL_OS) and labels.get(LABEL_DESKTOP):
        return labels[LABEL_OS], labels[LABEL_DESKTOP]
    image_ref = container.attrs.get("Config", {}).get("Image", "")
    return parse_os_desktop_from_tag(image_ref)


class DockerManager:
    def __init__(self):
        try:
            self.client = docker.from_env()
            ver = self.client.version()
        except Exception as e:
            raise RuntimeError(f"Could not connect to Docker Daemon: {e}")
        self.engine_version = ver.get('Version', 'Unknown')
        self.api_version = ver.get('ApiVersion', 'Unknown')
        self.expiry_store = ExpiryStore()

    def effective_expiry(self, container):
        """Expiry timestamp (local override first, then label), or None."""
        return self.expiry_store.effective(container.id, (container.labels or {}).get(LABEL_EXPIRES))

    def set_expiry(self, container_id, seconds_from_now):
        """Sets expiry to now + seconds, or removes it when seconds_from_now is None."""
        expiry = time.time() + seconds_from_now if seconds_from_now is not None else None
        self.expiry_store.set(container_id, expiry)
        return expiry

    def get_stats(self, containers):
        """{container_id: (cpu_pct, mem_used, mem_limit)} for running containers. Slow; call off the UI thread."""
        running = [c for c in containers if c.status == 'running']
        if not running:
            return {}

        def one(c):
            try:
                return c.id, compute_stats(c.stats(stream=False))
            except Exception:
                return c.id, None

        with ThreadPoolExecutor(max_workers=min(8, len(running))) as pool:
            return {cid: st for cid, st in pool.map(one, running) if st is not None}

    def list_containers(self):
        """Returns VaultOS containers (by label or by name prefix)."""
        try:
            by_label = self.client.containers.list(
                all=True, filters={"label": f"{LABEL_APP}={LABEL_APP_VALUE}"}
            )
            by_name = self.client.containers.list(all=True, filters={"name": NAME_PREFIX})
            seen = {c.id: c for c in by_label}
            for c in by_name:
                # Docker's name filter is a substring match; keep prefix matches only.
                if c.name.startswith(NAME_PREFIX):
                    seen.setdefault(c.id, c)
            return list(seen.values())
        except Exception as e:
            print(f"Error listing containers: {e}")
            return []

    def create_container(self, config: dict, progress_callback=None, percent_callback=None) -> str:
        """
        Creates a container based on the config dictionary.
        progress_callback: function(str) -> None, called with status updates during pull/build.
        percent_callback: function(float) -> None, called with the download percentage (0-100).
        """
        try:
            port = validate_port(config.get('port'))
            network = validate_network_mode(config.get('network'))
            needed = host_mode_ports(port) if network == "host" else (port,)
            for p in needed:
                if not is_port_free(p):
                    raise ValueError(f"Port {p} is already in use on the host.")

            gpu = bool(config.get('gpu'))
            if gpu and not gpu_available():
                raise ValueError(
                    f"GPU acceleration needs {GPU_DEVICE_PATH} on the host "
                    "(Linux with an Intel or AMD GPU)."
                )

            mode = config.get('type', 'default')
            name = f"{NAME_PREFIX}{uuid.uuid4().hex[:5]}-{config.get('name')}"

            # 1. Image
            custom_image = config.get('image') if mode != 'default' else None
            if custom_image:
                # Any webtop-compatible image (serves the desktop on HTTPS 3001)
                base_image = validate_image_ref(custom_image)
                os_name = desktop = CUSTOM_IMAGE_LABEL
                image_tag = "custom-" + hashlib.sha1(base_image.encode()).hexdigest()[:12]
            else:
                if mode == 'default':
                    os_name, desktop = 'alpine', 'xfce'
                else:
                    os_name = config.get('os', 'alpine')
                    desktop = config.get('desktop', 'xfce')
                arch = self._get_architecture()
                image_tag = image_tag_for(os_name, desktop, arch)
                base_image = image_ref_for(os_name, desktop, arch)

            # 2. Labels. Validate the timer now, but start the clock only when the
            #    container starts (pull/build can take longer than the timer).
            labels = {LABEL_APP: LABEL_APP_VALUE, LABEL_OS: os_name, LABEL_DESKTOP: desktop}
            timer_seconds = None
            if mode == 'ephemeral' and config.get('timer'):
                timer_seconds = parse_timer_seconds(config.get('timer'))

            cpus = validate_cpus(config.get('cpus', DEFAULT_CPUS), os.cpu_count())
            memory_gb = validate_memory_gb(config.get('memory_gb', DEFAULT_MEMORY_GB))
            web_user, web_password = validate_web_login(config.get('web_user'), config.get('web_password'))

            username = None
            if mode == 'persistent' and config.get('advanced') and config.get('username'):
                username = validate_username(config.get('username'))
                if is_app_group(os_name):
                    raise ValueError("A custom username and home folder are for desktops, not apps.")
            labels[LABEL_USER] = username or DEFAULT_DESKTOP_USER

            # 3. Pull base image if needed
            self._ensure_image(base_image, progress_callback, percent_callback)

            # 4. Custom user layer (persistent advanced)
            final_image = base_image
            if username:
                final_image = self.build_custom_image(base_image, image_tag, username, progress_callback)

            # 5. Volumes
            volumes = {}
            if mode == 'persistent':
                if config.get('volume'):
                    volumes[config.get('volume')] = {'bind': '/config', 'mode': 'rw'}
                if username and config.get('homedir'):
                    volumes[config.get('homedir')] = {'bind': f'/home/{username}', 'mode': 'rw'}

            environment = {'PUID': '1000', 'PGID': '1000', 'TZ': 'Etc/UTC'}
            if web_password:
                # webtop HTTP basic auth; CUSTOM_USER defaults to 'abc' when not given
                environment['PASSWORD'] = web_password
                if web_user:
                    environment['CUSTOM_USER'] = web_user

            if config.get('harden'):
                # webtop: disables sudo, terminals, "open with" tools, file transfers
                # and the browser command runner for the desktop user.
                environment['HARDEN_DESKTOP'] = 'true'
                labels[LABEL_HARDENED] = 'true'

            device_args = {}
            if gpu:
                # webtop finds the render node and gives the desktop user access to it
                device_args['devices'] = [f"{GPU_DEVICE_PATH}:{GPU_DEVICE_PATH}"]
                labels[LABEL_GPU] = 'true'

            labels[LABEL_NETWORK] = network
            labels[LABEL_PORT] = str(port)
            if network == "host":
                https_port, http_port = host_mode_ports(port)
                environment['CUSTOM_HTTPS_PORT'] = str(https_port)
                environment['CUSTOM_PORT'] = str(http_port)
                network_args = {'network_mode': 'host'}
            else:
                network_args = {'ports': {CONTAINER_PORT: port}}

            if timer_seconds is not None:
                labels[LABEL_EXPIRES] = str(time.time() + timer_seconds)

            container = self.client.containers.run(
                final_image,
                name=name,
                **network_args,
                **device_args,
                labels=labels,
                environment=environment,
                detach=True,
                shm_size="1gb",
                mem_limit=int(memory_gb * 1024 ** 3),
                nano_cpus=int(cpus * 1e9),
                restart_policy={"Name": "unless-stopped"} if mode != 'ephemeral' else None,
                volumes=volumes
            )
            if timer_seconds is not None:
                # Create + start can take seconds (layer unpack). Start the clock once the
                # container runs; the label stays as a fallback for other machines.
                self.expiry_store.set(container.id, time.time() + timer_seconds)
            return container.id

        except Exception as e:
            raise RuntimeError(f"Failed to create container: {e}")

    def _ensure_image(self, image, progress_callback=None, percent_callback=None):
        try:
            self.client.images.get(image)
        except NotFound:
            if progress_callback:
                progress_callback(f"Image {image} not found. Starting download...")
                self._pull_with_progress(image, progress_callback, percent_callback)
            else:
                print(f"Pulling {image}...")
                self.client.images.pull(image)

    def _get_architecture(self):
        machine = platform.machine().lower()
        if machine in ['aarch64', 'arm64']:
            return 'arm64v8'
        return 'amd64'

    def build_custom_image(self, base_image, base_tag, username, progress_callback=None) -> str:
        """Builds a layer on top of base_image that renames 'abc' to username. Returns the new tag."""
        dockerfile = build_custom_dockerfile(base_image, username)
        tag_name = f"vaultos-custom-{username}:{base_tag}"
        if progress_callback:
            progress_callback(f"Building custom image {tag_name}...")
        try:
            self.client.images.build(fileobj=io.BytesIO(dockerfile.encode('utf-8')), tag=tag_name, rm=True)
            return tag_name
        except docker.errors.BuildError as e:
            log = "".join(chunk.get('stream', '') for chunk in (e.build_log or []))
            print("Build Logs:", log)
            raise RuntimeError(f"Build failed: {e}")
        except Exception as e:
            raise RuntimeError(f"Build failed: {e}")

    def get_and_prune_containers(self):
        """Removes expired containers and returns the remaining VaultOS containers."""
        active_containers = []
        now = time.time()
        containers = self.list_containers()
        for c in containers:
            expiry = self.effective_expiry(c)
            if expiry is not None:
                if now > expiry:
                    try:
                        c.remove(force=True)
                    except NotFound:
                        pass
                    except Exception as e:
                        print(f"Failed to remove expired container {c.name}: {e}")
                        active_containers.append(c)
                    continue
            active_containers.append(c)
        if containers:
            # Drop overrides for containers that are gone (only when listing worked)
            self.expiry_store.forget(self.expiry_store.known_ids() - {c.id for c in active_containers})
        return active_containers

    def start_container(self, container_id: str):
        try:
            self.client.containers.get(container_id).start()
        except Exception as e:
            raise RuntimeError(f"Failed to start container: {e}")

    def stop_container(self, container_id: str):
        try:
            self.client.containers.get(container_id).stop()
        except Exception as e:
            raise RuntimeError(f"Failed to stop container: {e}")

    def delete_container(self, container_id: str):
        try:
            self.client.containers.get(container_id).remove(force=True)
        except Exception as e:
            raise RuntimeError(f"Failed to delete container: {e}")

    def list_images(self):
        """
        VaultOS-related images, newest first, as dicts:
        {id, tags (VaultOS tags only), size, created, in_use (by any container)}.
        """
        # Any container counts, not only VaultOS ones. Sparse listings carry "ImageID".
        used = {c.attrs.get("ImageID") for c in self.client.containers.list(all=True, sparse=True)}
        result = []
        for image in self.client.images.list():
            tags = sorted(t for t in image.tags if is_vaultos_tag(t))
            if not tags:
                continue
            result.append({
                "id": image.id,
                "tags": tags,
                "size": image.attrs.get("Size", 0),
                "created": image.attrs.get("Created", ""),
                "in_use": image.id in used,
            })
        result.sort(key=lambda i: i["created"], reverse=True)
        return result

    def remove_image(self, image):
        """
        Removes VaultOS's tags from an image (list_images entry). Docker deletes the
        image when no tags are left; tags added by others are kept. Refuses images in use.
        """
        if image["in_use"]:
            raise RuntimeError(f"{image['tags'][0]} is used by a container.")
        for tag in image["tags"]:
            try:
                self.client.images.remove(tag)
            except NotFound:
                pass
            except Exception as e:
                raise RuntimeError(f"Failed to remove {tag}: {e}")

    def remove_unused_images(self):
        """Removes every VaultOS image no container uses. Returns (removed tags, errors)."""
        removed, errors = [], []
        for image in self.list_images():
            if image["in_use"]:
                continue
            try:
                self.remove_image(image)
                removed.extend(image["tags"])
            except RuntimeError as e:
                errors.append(str(e))
        return removed, errors

    def open_shell(self, container_id: str, user=None) -> ShellSession:
        """Starts an interactive shell. user=None runs as the container's default user (root)."""
        api = self.client.api
        exec_id = api.exec_create(
            container_id, ["sh", "-c", SHELL_SCRIPT], stdin=True, tty=True,
            user=user or "", environment={"TERM": SHELL_TERM},
        )["Id"]
        sock = api.exec_start(exec_id, tty=True, socket=True)
        return ShellSession(api, exec_id, sock)

    def read_logs(self, container_id: str, tail: int = 500, since: float = None):
        """
        Log lines for the web viewer: the last `tail` lines, or with `since` (a value
        returned before) only the lines written after it. Returns
        {"lines": [text, ...], "last": timestamp of the newest line (or since, or now)}.
        """
        try:
            container = self.client.containers.get(container_id)
            kwargs = {"stdout": True, "stderr": True, "timestamps": True, "tail": tail}
            if since is not None:
                kwargs["since"] = int(since)  # Whole seconds: lines up to `since` are dropped below
            raw = container.logs(**kwargs)
        except Exception as e:
            raise RuntimeError(f"Failed to read logs: {e}")
        lines, last = [], since
        for line in raw.decode("utf-8", "replace").splitlines():
            stamp, _, text = line.partition(" ")
            ts = parse_log_timestamp(stamp)
            if ts is None:
                ts, text = last, line
            elif since is not None and ts <= since:
                continue
            lines.append(text)
            if ts is not None:
                last = ts
        # No timestamped line yet: continue from now, so the next call does not repeat the tail
        return {"lines": lines, "last": last if last is not None else time.time()}

    def open_log_stream(self, container_id: str, tail: int = 500):
        """
        Returns a stream of log chunks (bytes): the last `tail` lines, then new
        lines as they come. Call .close() on it to stop following.
        """
        try:
            container = self.client.containers.get(container_id)
            return container.logs(stream=True, follow=True, tail=tail, timestamps=False)
        except Exception as e:
            raise RuntimeError(f"Failed to read logs: {e}")

    def catalog(self):
        """
        Every webtop desktop VaultOS offers for this machine, as dicts:
        {os, desktop, image, downloaded, size, in_use}.
        """
        used = {c.attrs.get("ImageID") for c in self.client.containers.list(all=True, sparse=True)}
        present = {tag: image for image in self.client.images.list() for tag in image.tags}
        result = []
        for os_name, desktop, ref in catalog_entries(self._get_architecture()):
            image = present.get(ref)
            result.append({
                "os": os_name,
                "desktop": desktop,
                "image": ref,
                "downloaded": image is not None,
                "size": image.attrs.get("Size", 0) if image else 0,
                "in_use": bool(image and image.id in used),
            })
        return result

    def _image_id(self, ref):
        try:
            return self.client.images.get(ref).id
        except NotFound:
            return None

    def pull_image(self, ref, progress_callback=None, percent_callback=None):
        """
        Downloads an image, or updates it if already present.
        Returns 'downloaded', 'updated' or 'up to date'.
        progress_callback gets status text, percent_callback the percentage (0-100).
        Containers keep the old image until they are re-created.
        """
        before = self._image_id(ref)
        try:
            self._pull_with_progress(ref, progress_callback or (lambda _msg: None), percent_callback)
        except Exception as e:
            raise RuntimeError(f"Failed to download {ref}: {e}")
        if before is None:
            return "downloaded"
        return "up to date" if self._image_id(ref) == before else "updated"

    def _pull_with_progress(self, image_name, callback, percent_callback=None):
        # rsplit so registries with a port (host:5000/repo:tag) parse correctly
        repo, sep, tag = image_name.rpartition(":")
        if not sep or "/" in tag:
            repo, tag = image_name, "latest"
        progress = PullProgress()
        last = -1
        try:
            for chunk in self.client.api.pull(repo, tag=tag, stream=True, decode=True):
                if chunk.get('error'):
                    raise RuntimeError(chunk['error'])
                if percent_callback:
                    percent = int(progress.feed(chunk))
                    if percent != last:  # Only when the whole number changes
                        last = percent
                        percent_callback(percent)
                msg = chunk.get('status', '')
                if chunk.get('id'):
                    msg += f" [{chunk['id']}]"
                if chunk.get('progress'):
                    msg += f" {chunk['progress']}"
                callback(msg)
        except Exception as e:
            callback(f"Download failed: {e}")
            raise

    def check_updates(self, refs):
        """
        Compares downloaded images with their registry. Returns {ref: True (update
        available), False (up to date) or None (not downloaded, or the check failed)}.
        """
        def one(ref):
            try:
                local = self.client.images.get(ref)
            except Exception:
                return ref, None
            try:
                remote = self.client.images.get_registry_data(ref).id
            except Exception:
                return ref, None
            digests = local.attrs.get("RepoDigests") or []
            return ref, not any(d.endswith("@" + remote) for d in digests)

        if not refs:
            return {}
        with ThreadPoolExecutor(max_workers=min(4, len(refs))) as pool:
            return dict(pool.map(one, refs))

    def get_docker_status(self):
        """
        Docker host and engine details plus a summary of the downloaded VaultOS images:
        {connected, engine_version, api_version, os, kernel, arch, cpus, memory,
         root_dir, images: {count, size, in_use}}.
        """
        info = self.client.info()
        images = self.list_images()
        return {
            "connected": True,
            "engine_version": info.get("ServerVersion") or self.engine_version,
            "api_version": self.api_version,
            "os": info.get("OperatingSystem", ""),
            "kernel": info.get("KernelVersion", ""),
            "arch": info.get("Architecture", ""),
            "cpus": info.get("NCPU", 0),
            "memory": info.get("MemTotal", 0),
            "root_dir": info.get("DockerRootDir", ""),
            "images": {
                "count": len(images),
                "size": sum(i["size"] for i in images),
                "in_use": sum(1 for i in images if i["in_use"]),
            },
        }

    def get_system_info(self, containers=None):
        """Engine info plus VaultOS container counts. Pass `containers` to avoid another Docker call."""
        try:
            if containers is None:
                containers = self.list_containers()
            running = sum(1 for c in containers if c.status == 'running')
            return {
                'engine_version': self.engine_version,
                'api_version': self.api_version,
                'total': len(containers),
                'running': running,
                'stopped': len(containers) - running,
                'connected': True
            }
        except Exception:
            return {
                'engine_version': 'N/A',
                'api_version': 'N/A',
                'total': 0,
                'running': 0,
                'stopped': 0,
                'connected': False
            }


if __name__ == "__main__":
    try:
        dm = DockerManager()
        print("Docker connected successfully.")
        print("Existing VaultOS Containers:", dm.list_containers())
    except Exception as e:
        print(f"Init failed: {e}")
