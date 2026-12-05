"""
VaultOS Web API and page.

All /api routes except session/login need a valid session cookie. Requests that
change anything must also send the header `X-VaultOS: 1`: browsers cannot add
it to cross-site requests without a CORS preflight, which this server never allows.
"""
import time
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from config import NETWORK_MODES, OS_DESKTOP_MAP, VERSION, get_desktop_label
from docker_manager import display_name, get_host_port, get_network_mode, get_os_desktop

STATIC = Path(__file__).parent / "static"
COOKIE = "vaultos_session"
CSRF_HEADER = "x-vaultos"
MODES = ("default", "persistent", "ephemeral")

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class LoginBody(BaseModel):
    password: str = Field(max_length=1024)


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


def container_row(manager, c, now):
    os_name, desktop = get_os_desktop(c)
    expiry = manager.effective_expiry(c)
    port = get_host_port(c)
    return {
        "id": c.id,
        "short_id": c.short_id,
        "name": display_name(c),
        "status": c.status,
        "os": os_name,
        "desktop": desktop,
        "port": int(port) if str(port).isdigit() else None,
        "network": get_network_mode(c),
        "expires_in": None if expiry is None else max(0, int(expiry - now)),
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
    return config


def create_app(manager, passwords, sessions, clock=time.time):
    app = FastAPI(title="VaultOS Web", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        return response

    def require_session(request: Request):
        if not sessions.valid(request.cookies.get(COOKIE)):
            raise HTTPException(401, "Login required.")

    def require_csrf(request: Request):
        if request.headers.get(CSRF_HEADER) != "1":
            raise HTTPException(403, "Missing X-VaultOS header.")

    auth = [Depends(require_session)]
    change = [Depends(require_csrf), Depends(require_session)]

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

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/api/session")
    def session(request: Request):
        return {"authenticated": sessions.valid(request.cookies.get(COOKIE)), "version": VERSION}

    @app.post("/api/login", dependencies=[Depends(require_csrf)])
    def login(body: LoginBody, response: Response):
        wait = sessions.locked_for()
        if wait:
            raise HTTPException(429, f"Too many failed logins. Try again in {wait}s.")
        if not passwords.verify(body.password):
            sessions.record_failure()
            raise HTTPException(401, "Wrong password.")
        sessions.record_success()
        response.set_cookie(COOKIE, sessions.create(), httponly=True, samesite="strict",
                            max_age=sessions.lifetime, path="/")
        return {"ok": True}

    @app.post("/api/logout", dependencies=[Depends(require_csrf)])
    def logout(request: Request, response: Response):
        sessions.revoke(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/options", dependencies=auth)
    def options():
        return {
            "os": {o: [{"value": d, "label": get_desktop_label(d)} for d in ds] for o, ds in OS_DESKTOP_MAP.items()},
            "networks": list(NETWORK_MODES),
            "modes": list(MODES),
        }

    @app.get("/api/containers", dependencies=auth)
    def containers():
        now = clock()
        # Same as the dashboard refresh: expired containers are removed here
        return [container_row(manager, c, now) for c in run(manager.get_and_prune_containers)]

    @app.post("/api/containers", dependencies=change, status_code=201)
    def create(body: CreateBody):
        try:
            config = create_config(body)
        except ValueError as e:
            raise HTTPException(400, str(e))
        cid = run(manager.create_container, config)
        return {"id": cid}

    @app.post("/api/containers/{container_id}/start", dependencies=change)
    def start(container_id: str):
        run(manager.start_container, vaultos_container(container_id).id)
        return {"ok": True}

    @app.post("/api/containers/{container_id}/stop", dependencies=change)
    def stop(container_id: str):
        run(manager.stop_container, vaultos_container(container_id).id)
        return {"ok": True}

    @app.delete("/api/containers/{container_id}", dependencies=change)
    def delete(container_id: str):
        run(manager.delete_container, vaultos_container(container_id).id)
        return {"ok": True}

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
