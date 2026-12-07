"""
VaultOS Web API and page.

All /api routes except session/login need a valid session cookie, and each
route checks the user's role (see web.auth). Requests that change anything must
also send the header `X-VaultOS: 1`: browsers cannot add it to cross-site
requests without a CORS preflight, which this server never allows.
Logins, logouts and every action are written to the history log.
"""
import asyncio
import threading
import time
from pathlib import Path
from typing import Optional, Union

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool, StrictFloat, StrictInt, field_validator
from starlette.exceptions import HTTPException as StarletteHTTPException

from config import (
    APP_GROUPS, NETWORK_MODES, OS_DESKTOP_MAP, OS_LABELS, VERSION, get_desktop_label, parse_timer_seconds,
    validate_username,
)
from docker_manager import (
    display_name, get_host_port, get_network_mode, get_os_desktop, get_shell_user, has_gpu, is_hardened,
)
from web.auth import DEFAULT_ADMIN, ROLES, can
from templates import TemplateStore, template_from_config
from web.shell import bridge
from web.store import PullJobs

STATIC = Path(__file__).parent / "static"
COOKIE = "vaultos_session"
CSRF_HEADER = "x-vaultos"
MODES = ("default", "persistent", "ephemeral")

SECURITY_HEADERS = {
    # img-src data: is for Bootstrap's built-in SVG icons (close button, select arrow, switches)
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
# The shell page runs in a frame of the main page, and xterm.js sets inline styles.
# Only this page allows them; the main page keeps the stricter policy above.
SHELL_PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
    ),
    "X-Frame-Options": "SAMEORIGIN",
}


class LoginBody(BaseModel):
    username: str = Field(default=DEFAULT_ADMIN, max_length=64)
    password: str = Field(max_length=1024)


class NewUserBody(BaseModel):
    name: str = Field(max_length=64)
    role: str
    password: str = Field(max_length=1024)


class UserUpdateBody(BaseModel):
    role: Optional[str] = None
    password: Optional[str] = Field(default=None, max_length=1024)


class PasswordBody(BaseModel):
    current: str = Field(max_length=1024)
    new: str = Field(max_length=1024)


STATS_CACHE_SECONDS = 4


class StorePullBody(BaseModel):
    images: list[str] = Field(min_length=1, max_length=50)


class StoreImageBody(BaseModel):
    image: str = Field(max_length=255)


class ExpiryBody(BaseModel):
    timer: Optional[str] = Field(default=None, max_length=20)  # e.g. 30m, 2h, 1d
    never: bool = False


class TemplateBody(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    settings: dict[str, Union[StrictBool, StrictInt, StrictFloat, str]] = Field(max_length=30)

    @field_validator("settings")
    @classmethod
    def short_values(cls, value):
        if any(isinstance(v, str) and len(v) > 255 for v in value.values()):
            raise ValueError("Template values are limited to 255 characters.")
        return value


class ImageIdBody(BaseModel):
    id: str = Field(pattern=r"^[0-9a-f]{12}$")  # Short ID, as GET /api/system lists it


class StoreCheckBody(BaseModel):
    force: bool = False


class CreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    port: int
    type: str = "default"
    os: Optional[str] = None
    desktop: Optional[str] = None
    image: Optional[str] = Field(default=None, max_length=255)
    timer: Optional[str] = Field(default=None, max_length=16)
    volume: Optional[str] = Field(default=None, max_length=4096)
    network: str = "bridge"
    harden: bool = False
    gpu: bool = False
    cpus: float = 2
    memory_gb: float = 1
    web_user: str = Field(default="", max_length=32)
    web_password: str = Field(default="", max_length=256)
    # Persistent only, like the TUI's Advanced step: desktop user name and its home folder on the host
    advanced: bool = False
    username: str = Field(default="", max_length=32)
    homedir: str = Field(default="", max_length=4096)


def container_row(manager, c, now):
    os_name, desktop = get_os_desktop(c)
    expiry = manager.effective_expiry(c)
    port = get_host_port(c)
    return {
        "id": c.id,
        "short_id": c.short_id,
        "name": display_name(c),
        "base_name": c.name,
        "status": c.status,
        "os": os_name,
        "desktop": desktop,
        "port": int(port) if str(port).isdigit() else None,
        "network": get_network_mode(c),
        "expires_in": None if expiry is None else max(0, int(expiry - now)),
        "hardened": is_hardened(c),
        "gpu": has_gpu(c),
    }


def create_config(body: CreateBody):
    """Wizard-style config dict for DockerManager.create_container. Raises ValueError."""
    if body.type not in MODES:
        raise ValueError("Mode must be default, persistent or ephemeral.")
    config = {
        "name": body.name, "port": body.port, "type": body.type, "network": body.network,
        "harden": body.harden, "gpu": body.gpu, "cpus": body.cpus, "memory_gb": body.memory_gb,
        "web_user": body.web_user, "web_password": body.web_password,
    }
    if body.type != "default":
        if body.image and body.image.strip():
            config["image"] = body.image.strip()
        elif body.os in OS_DESKTOP_MAP and body.desktop in OS_DESKTOP_MAP[body.os]:
            config["os"], config["desktop"] = body.os, body.desktop
        else:
            raise ValueError("Choose an OS and desktop, or a custom image.")
    if body.type == "ephemeral":
        if not body.timer:
            raise ValueError("Timer is required for ephemeral containers.")
        config["timer"] = body.timer
    if body.type == "persistent":
        if not body.volume or not body.volume.strip():
            raise ValueError("Volume path is required for persistent containers.")
        config["volume"] = body.volume.strip()
        if body.advanced:
            if not body.username.strip() or not body.homedir.strip():
                raise ValueError("Username and home folder are required for advanced options.")
            config["advanced"] = True
            config["username"] = validate_username(body.username.strip())
            config["homedir"] = body.homedir.strip()
    return config


def create_app(manager, users, sessions, history, clock=time.time, jobs=None, templates=TemplateStore):
    """templates: called with no arguments for a TemplateStore (read fresh, so TUI changes show up)."""
    if jobs is None:
        jobs = PullJobs(manager)
    if jobs.on_finish is None:
        # Each finished download goes into the history, like the other actions
        jobs.on_finish = lambda job: history.add(
            job["user"], "download image", job["image"], job["ip"],
            ok=job["state"] == "done", detail=job["error"] or "",
        )
    app = FastAPI(title="VaultOS Web", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        return response

    def client_ip(request):
        return request.client.host if request.client else ""

    def current_user(request: Request):
        """(name, role) of the logged-in user. The role is read on every request,
        so role changes and removed users take effect at once."""
        name = sessions.get(request.cookies.get(COOKIE))
        role = users.role(name) if name else None
        if not role:
            raise HTTPException(401, "Login required.")
        return name, role

    def require_csrf(request: Request):
        if request.headers.get(CSRF_HEADER) != "1":
            raise HTTPException(403, "Missing X-VaultOS header.")

    def allowed(permission):
        def check(request: Request):
            name, role = current_user(request)
            if not can(role, permission):
                raise HTTPException(403, f"Your role ({role}) cannot do this.")
            return name
        return check

    def changes(permission):
        return [Depends(require_csrf), Depends(allowed(permission))]

    def vaultos_container(container_id):
        for c in manager.list_containers():
            if c.id == container_id:
                return c
        raise HTTPException(404, "No such VaultOS container.")

    def run(action, *args):
        try:
            return action(*args)
        except (RuntimeError, ValueError) as e:
            raise HTTPException(400, str(e))

    def logged(request, user, action, target, work):
        """Runs work(); records the action as succeeded or failed, then returns or raises."""
        try:
            result = work()
        except HTTPException as e:
            history.add(user, action, target, client_ip(request), ok=False, detail=e.detail)
            raise
        history.add(user, action, target, client_ip(request))
        return result

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/shell", include_in_schema=False)
    def shell_page():
        # The WebSocket checks the login and role; this page is only the terminal
        return FileResponse(STATIC / "shell.html", headers=SHELL_PAGE_HEADERS)

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # ---------- session ----------

    @app.get("/api/session")
    def session(request: Request):
        name = sessions.get(request.cookies.get(COOKIE))
        role = users.role(name) if name else None
        return {"authenticated": bool(role), "user": name if role else None, "role": role, "version": VERSION}

    @app.post("/api/login", dependencies=[Depends(require_csrf)])
    def login(body: LoginBody, request: Request, response: Response):
        ip = client_ip(request)
        wait = sessions.locked_for()
        if wait:
            raise HTTPException(429, f"Too many failed logins. Try again in {wait}s.")
        name = body.username.strip().lower()
        role = users.verify(name, body.password)
        if not role:
            sessions.record_failure()
            history.add(name[:64], "login", ip=ip, ok=False, detail="wrong username or password")
            raise HTTPException(401, "Wrong username or password.")
        sessions.record_success()
        history.add(name, "login", ip=ip)
        response.set_cookie(COOKIE, sessions.create(name, ip), httponly=True, samesite="strict",
                            max_age=sessions.lifetime, path="/")
        return {"user": name, "role": role}

    @app.post("/api/logout", dependencies=[Depends(require_csrf)])
    def logout(request: Request, response: Response):
        s = sessions.revoke(request.cookies.get(COOKIE))
        if s:
            history.add(s["user"], "logout", ip=client_ip(request))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.post("/api/account/password", dependencies=[Depends(require_csrf)])
    def change_own_password(body: PasswordBody, request: Request):
        name, _ = current_user(request)

        def work():
            if not users.verify(name, body.current):
                raise HTTPException(400, "Current password is wrong.")
            run(users.set_password, name, body.new)
        logged(request, name, "change password", name, work)
        return {"ok": True}

    # ---------- containers ----------

    @app.get("/api/options", dependencies=[Depends(allowed("view"))])
    def options():
        return {
            "os": {o: [{"value": d, "label": get_desktop_label(d)} for d in ds] for o, ds in OS_DESKTOP_MAP.items()},
            "os_labels": {o: OS_LABELS.get(o, o) for o in OS_DESKTOP_MAP},
            "apps": list(APP_GROUPS),
            "networks": list(NETWORK_MODES),
            "modes": list(MODES),
            "roles": list(ROLES),
        }

    @app.get("/api/system", dependencies=[Depends(allowed("view"))])
    def system():
        """Docker status and the downloaded VaultOS images."""
        try:
            status = manager.get_docker_status()
            images = manager.list_images()
        except Exception as e:
            return {"docker": {"connected": False, "error": str(e)}, "images": []}
        return {
            "docker": status,
            "images": [
                {"id": i["id"].split(":")[-1][:12], "tags": i["tags"], "size": i["size"],
                 "created": i["created"], "in_use": i["in_use"]}
                for i in images
            ],
        }

    # ---------- templates (shared with the TUI wizard) ----------

    def template_store():
        try:
            return templates()
        except OSError as e:
            raise HTTPException(500, f"Could not read templates: {e}")

    @app.get("/api/templates", dependencies=[Depends(allowed("manage"))])
    def list_templates():
        store = template_store()
        return [{"name": n, "settings": store.get(n)} for n in store.names()]

    @app.post("/api/templates", dependencies=[Depends(require_csrf)], status_code=201)
    def save_template(body: TemplateBody, request: Request, user: str = Depends(allowed("manage"))):
        def work():
            store = template_store()
            try:
                return store.save(body.name, template_from_config(body.settings))
            except ValueError as e:
                raise HTTPException(400, str(e))
            except OSError as e:
                raise HTTPException(500, f"Could not save template: {e}")
        name = logged(request, user, "save template", body.name.strip(), work)
        return {"name": name}

    @app.delete("/api/templates/{name}", dependencies=[Depends(require_csrf)])
    def delete_template(name: str, request: Request, user: str = Depends(allowed("manage"))):
        def work():
            store = template_store()
            if name not in store.names():
                raise HTTPException(404, "No such template.")
            try:
                store.delete(name)
            except OSError as e:
                raise HTTPException(500, f"Could not delete template: {e}")
        logged(request, user, "delete template", name, work)
        return {"ok": True}

    # ---------- images (Docker tab) ----------

    def short_id(image):
        return image["id"].split(":")[-1][:12]

    @app.post("/api/images/remove", dependencies=[Depends(require_csrf)])
    def image_remove(body: ImageIdBody, request: Request, user: str = Depends(allowed("manage"))):
        """Removes one VaultOS image (webtop, Kali or vaultos-custom-*) that no container uses."""
        images = run(manager.list_images)
        image = next((i for i in images if short_id(i) == body.id), None)
        target = ", ".join(image["tags"]) if image else body.id

        def work():
            if image is None:
                raise HTTPException(404, "No such VaultOS image.")
            if image["in_use"]:
                raise HTTPException(400, "This image is used by a container. Delete the container first.")
            if set(image["tags"]) & jobs.active():
                raise HTTPException(400, "This image is downloading.")
            run(manager.remove_image, image)
        logged(request, user, "remove image", target, work)
        return {"removed": image["tags"]}

    @app.post("/api/images/prune", dependencies=[Depends(require_csrf)])
    def image_prune(request: Request, user: str = Depends(allowed("manage"))):
        """Removes every VaultOS image no container uses (like Remove All Unused in the TUI)."""
        active = jobs.active()
        removed, errors = [], []
        for image in run(manager.list_images):
            if image["in_use"] or set(image["tags"]) & active:
                continue
            try:
                manager.remove_image(image)
                removed.extend(image["tags"])
            except RuntimeError as e:
                errors.append(str(e))
        history.add(user, "remove unused images", f"{len(removed)} tag(s)", client_ip(request),
                    ok=not errors, detail="; ".join(errors))
        return {"removed": removed, "errors": errors}

    # ---------- app store ----------

    def store_catalog():
        try:
            return manager.catalog()
        except Exception as e:
            raise HTTPException(503, f"Docker is not reachable: {e}")

    def public_job(job):
        return {k: job[k] for k in ("id", "image", "user", "state", "percent", "message", "result", "error")}

    @app.get("/api/store", dependencies=[Depends(allowed("view"))])
    def store():
        """Desktops VaultOS offers, the download queue, and the last update check (no network)."""
        entries = store_catalog()
        active = jobs.active()
        updates, checked = jobs.updates, jobs.updates_checked
        return {
            "entries": [
                {**e, "busy": e["image"] in active,
                 "update": updates.get(e["image"]) if e["downloaded"] else None}
                for e in entries
            ],
            "jobs": [public_job(j) for j in jobs.list()],
            "checked": checked,
        }

    @app.get("/api/store/jobs", dependencies=[Depends(allowed("view"))])
    def store_jobs():
        return [public_job(j) for j in jobs.list()]

    @app.post("/api/store/check", dependencies=[Depends(require_csrf), Depends(allowed("view"))])
    def store_check(body: StoreCheckBody):
        refs = [e["image"] for e in store_catalog() if e["downloaded"]]
        try:
            updates, checked = jobs.check_updates(refs, force=body.force)
        except Exception as e:
            raise HTTPException(503, f"Update check failed: {e}")
        return {"updates": updates, "checked": checked}

    @app.post("/api/store/pull", dependencies=[Depends(require_csrf)], status_code=202)
    def store_pull(body: StorePullBody, request: Request, user: str = Depends(allowed("manage"))):
        offered = {e["image"] for e in store_catalog()}
        unknown = [ref for ref in body.images if ref not in offered]
        if unknown:
            raise HTTPException(400, f"Not in the App Store: {unknown[0]}")
        return {"jobs": [public_job(jobs.add(ref, user, client_ip(request))) for ref in dict.fromkeys(body.images)]}

    @app.post("/api/store/remove", dependencies=[Depends(require_csrf)])
    def store_remove(body: StoreImageBody, request: Request, user: str = Depends(allowed("manage"))):
        def work():
            if body.image not in {e["image"] for e in store_catalog()}:
                raise HTTPException(400, f"Not in the App Store: {body.image}")
            if body.image in jobs.active():
                raise HTTPException(400, "This image is downloading.")
            image = next((i for i in run(manager.list_images) if body.image in i["tags"]), None)
            if image is None:
                raise HTTPException(404, "This image is not downloaded.")
            if image["in_use"]:
                raise HTTPException(400, "This image is used by a container. Delete the container first.")
            run(manager.remove_image, image)
        logged(request, user, "remove image", body.image, work)
        return {"ok": True}

    @app.get("/api/containers", dependencies=[Depends(allowed("view"))])
    def containers():
        now = clock()
        # Same as the dashboard refresh: expired containers are removed here
        return [container_row(manager, c, now) for c in run(manager.get_and_prune_containers)]

    stats_cache = {"time": None, "data": {}}
    stats_lock = threading.Lock()

    @app.get("/api/stats", dependencies=[Depends(allowed("view"))])
    def stats():
        """Live CPU % and memory of running containers, sampled at most every few seconds for all users."""
        with stats_lock:
            now = clock()
            if stats_cache["time"] is None or now - stats_cache["time"] >= STATS_CACHE_SECONDS:
                try:
                    sample = manager.get_stats(manager.list_containers())
                except Exception as e:
                    raise HTTPException(503, f"Docker is not reachable: {e}")
                stats_cache["data"] = {
                    cid: {"cpu": round(cpu, 1), "mem_used": used, "mem_limit": limit}
                    for cid, (cpu, used, limit) in sample.items()
                }
                stats_cache["time"] = now
            return stats_cache["data"]

    @app.post("/api/containers", dependencies=[Depends(require_csrf)], status_code=201)
    def create(body: CreateBody, request: Request, user: str = Depends(allowed("manage"))):
        def work():
            try:
                config = create_config(body)
            except ValueError as e:
                raise HTTPException(400, str(e))
            return run(manager.create_container, config)
        cid = logged(request, user, "create", body.name, work)
        return {"id": cid}

    def container_action(action, method):
        def handler(container_id: str, request: Request, user: str = Depends(allowed("manage"))):
            def work():
                c = vaultos_container(container_id)
                run(method, c.id)
                return c
            logged(request, user, action, container_id[:12], work)
            return {"ok": True}
        return handler

    app.post("/api/containers/{container_id}/start", dependencies=[Depends(require_csrf)])(
        container_action("start", manager.start_container))
    app.post("/api/containers/{container_id}/stop", dependencies=[Depends(require_csrf)])(
        container_action("stop", manager.stop_container))
    app.delete("/api/containers/{container_id}", dependencies=[Depends(require_csrf)])(
        container_action("delete", manager.delete_container))

    @app.post("/api/containers/{container_id}/expiry", dependencies=[Depends(require_csrf)])
    def change_expiry(container_id: str, body: ExpiryBody, request: Request, user: str = Depends(allowed("manage"))):
        """Sets the time left from now, or removes the expiry (same as the TUI's Expiry)."""
        if not body.never:
            try:
                seconds = parse_timer_seconds(body.timer or "")
            except ValueError as e:
                raise HTTPException(400, str(e))
        target = f"{container_id[:12]}: {'never' if body.never else body.timer.strip()}"

        def work():
            c = vaultos_container(container_id)
            try:
                return run(manager.set_expiry, c.id, None if body.never else seconds)
            except OSError as e:
                raise HTTPException(500, f"Could not save expiry: {e}")
        expiry = logged(request, user, "change expiry", target, work)
        return {"expires_in": None if expiry is None else max(0, int(expiry - clock()))}

    @app.get("/api/containers/{container_id}/logs")
    def container_logs(container_id: str, request: Request, user: str = Depends(allowed("manage")),
                       tail: int = Query(500, ge=1, le=5000), since: Optional[float] = Query(None, ge=0)):
        """Last lines of a container's log, or with `since` (the previous `last`) only newer lines."""
        if since is None:
            # Opening the viewer is logged; the follow-up polls are not
            return logged(request, user, "view logs", container_id[:12],
                          lambda: run(manager.read_logs, vaultos_container(container_id).id, tail))
        return run(manager.read_logs, vaultos_container(container_id).id, tail, since)

    def same_origin(ws: WebSocket):
        """Browsers always send Origin on WebSockets; it must be this server (no cross-site shells)."""
        origin = ws.headers.get("origin") or ""
        host = ws.headers.get("host") or ""
        return bool(host) and origin in (f"http://{host}", f"https://{host}")

    @app.websocket("/api/containers/{container_id}/shell")
    async def shell(ws: WebSocket, container_id: str, root: bool = False):
        """Interactive shell: the desktop user for operators and admins, root for admins only."""
        ip = ws.client.host if ws.client else ""
        token = ws.cookies.get(COOKIE)
        name = sessions.get(token)
        role = users.role(name) if name else None
        if not same_origin(ws):
            await ws.close(code=1008)  # Refused during the handshake: no cross-site shells
            return

        async def refuse(code, reason):
            # Accepted first, so the page can show why
            await ws.accept()
            await ws.close(code=code, reason=reason[:120])

        if not role:
            return await refuse(4401, "Login required.")
        if not can(role, "admin" if root else "manage"):
            return await refuse(4403, "Only admins can open a root shell." if root else "Not allowed.")
        try:
            c = await asyncio.to_thread(vaultos_container, container_id)
        except HTTPException:
            return await refuse(4404, "No such VaultOS container.")
        who = "root" if root else get_shell_user(c)
        action, target = ("open root shell" if root else "open shell"), f"{container_id[:12]} as {who}"
        if c.status != "running":
            history.add(name, action, target, ip, ok=False, detail="The container is not running.")
            return await refuse(4400, "The container is not running.")
        try:
            session = await asyncio.to_thread(manager.open_shell, c.id, None if root else who)
        except Exception as e:
            history.add(name, action, target, ip, ok=False, detail=str(e))
            return await refuse(4500, f"Could not open a shell: {e}")
        history.add(name, action, target, ip)
        await ws.accept()

        def still_allowed():
            # Logout, a removed user or a lower role ends the shell at the next key
            current = sessions.get(token)
            r = users.role(current) if current else None
            return current == name and bool(r) and can(r, "admin" if root else "manage")

        try:
            await bridge(ws, session, still_allowed)
        finally:
            try:
                await ws.close()
            except RuntimeError:
                pass  # Already closed by the browser

    @app.post("/api/containers/{container_id}/open", dependencies=[Depends(require_csrf)])
    def open_desktop(container_id: str, request: Request, user: str = Depends(allowed("open"))):
        """Records a desktop connection and returns the port to open."""
        def work():
            row = container_row(manager, vaultos_container(container_id), clock())
            if row["status"] != "running" or not row["port"]:
                raise HTTPException(400, "The container is not running.")
            return row
        row = logged(request, user, "open", container_id[:12], work)
        return {"port": row["port"]}

    # ---------- admin: users, sessions, history ----------

    @app.get("/api/users", dependencies=[Depends(allowed("admin"))])
    def list_users():
        return users.list()

    @app.post("/api/users", dependencies=[Depends(require_csrf)], status_code=201)
    def add_user(body: NewUserBody, request: Request, admin: str = Depends(allowed("admin"))):
        name = body.name.strip().lower()
        logged(request, admin, "add user", f"{name} ({body.role})",
               lambda: run(users.add, name, body.password, body.role))
        return {"name": name, "role": body.role}

    @app.patch("/api/users/{name}", dependencies=[Depends(require_csrf)])
    def update_user(name: str, body: UserUpdateBody, request: Request, admin: str = Depends(allowed("admin"))):
        if body.role is None and body.password is None:
            raise HTTPException(400, "Nothing to change.")
        if body.role is not None:
            logged(request, admin, "change role", f"{name} -> {body.role}", lambda: run(users.set_role, name, body.role))
        if body.password is not None:
            logged(request, admin, "reset password", name, lambda: run(users.set_password, name, body.password))
        if name != admin:
            # Make the user log in again with the new role or password
            sessions.revoke_user(name)
        return {"ok": True}

    @app.delete("/api/users/{name}", dependencies=[Depends(require_csrf)])
    def remove_user(name: str, request: Request, admin: str = Depends(allowed("admin"))):
        def work():
            if name == admin:
                raise HTTPException(400, "You cannot remove your own account.")
            run(users.remove, name)
        logged(request, admin, "remove user", name, work)
        sessions.revoke_user(name)
        return {"ok": True}

    @app.get("/api/sessions", dependencies=[Depends(allowed("admin"))])
    def active_sessions(request: Request):
        mine = sessions.session_id(request.cookies.get(COOKIE))
        return [
            {"id": s["id"], "user": s["user"], "ip": s["ip"], "created": s["created"],
             "last_seen": s["last_seen"], "current": s["id"] == mine}
            for s in sessions.active()
        ]

    @app.delete("/api/sessions/{session_id}", dependencies=[Depends(require_csrf)])
    def end_session(session_id: str, request: Request, admin: str = Depends(allowed("admin"))):
        def work():
            user = sessions.revoke_id(session_id)
            if user is None:
                raise HTTPException(404, "No such session.")
            return user
        logged(request, admin, "end session", session_id, work)
        return {"ok": True}

    @app.get("/api/history", dependencies=[Depends(allowed("admin"))])
    def get_history(limit: int = Query(200, ge=1, le=1000), user: Optional[str] = Query(None, max_length=64)):
        return history.recent(limit, user or None)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code, headers=SECURITY_HEADERS)

    @app.exception_handler(RequestValidationError)
    async def invalid_body(request: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        field = ".".join(str(p) for p in first.get("loc", ())[1:]) or "request"
        return JSONResponse({"error": f"Invalid {field}: {first.get('msg', 'bad value')}"},
                            status_code=400, headers=SECURITY_HEADERS)

    return app
