"""`vaultos web`: serves VaultOS Web."""
import argparse
import getpass
import ipaddress
import sys

from web.auth import MIN_PASSWORD_LENGTH, PasswordStore, SessionManager

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="vaultos web", description="Manage VaultOS containers from a browser.")
    parser.add_argument("--host", default=DEFAULT_HOST,
                        help=f"Address to listen on (default {DEFAULT_HOST}, this computer only)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Port to listen on (default {DEFAULT_PORT})")
    parser.add_argument("--set-password", action="store_true", help="Set or change the admin password, then exit")
    return parser.parse_args(argv)


def is_loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def prompt_password(ask=None):
    """Asks for a new admin password twice. Returns it, or None if they differ or it is too short."""
    ask = ask or getpass.getpass
    first = ask(f"New VaultOS Web admin password (min {MIN_PASSWORD_LENGTH} characters): ")
    if len(first) < MIN_PASSWORD_LENGTH:
        print(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.", file=sys.stderr)
        return None
    if ask("Repeat password: ") != first:
        print("Passwords do not match.", file=sys.stderr)
        return None
    return first


def run(argv=None, passwords=None, serve=None):
    """Returns an exit code."""
    args = parse_args(argv if argv is not None else [])
    passwords = passwords or PasswordStore()

    if args.set_password or not passwords.is_set():
        if not sys.stdin.isatty() and not args.set_password:
            print("No admin password set. Run `vaultos web --set-password` first.", file=sys.stderr)
            return 1
        password = prompt_password()
        if password is None:
            return 1
        passwords.set_password(password)
        print(f"Admin password saved to {passwords.path}.")
        if args.set_password:
            return 0

    if not is_loopback(args.host):
        print(f"Warning: listening on {args.host} makes VaultOS Web reachable from other machines over plain HTTP.\n"
              "Anyone who logs in can create containers and mount host folders. Put it behind a TLS "
              "reverse proxy on a trusted network.", file=sys.stderr)

    from docker_manager import DockerManager
    from web.app import create_app
    try:
        manager = DockerManager()
    except RuntimeError as e:
        print(e, file=sys.stderr)
        return 1

    app = create_app(manager, passwords, SessionManager())
    print(f"VaultOS Web on http://{args.host}:{args.port}/  (Ctrl+C to stop)")
    if serve is None:
        import uvicorn
        serve = uvicorn.run
    serve(app, host=args.host, port=args.port, log_level="warning")
    return 0
