"""`vaultos web`: serves VaultOS Web and manages its users."""
import argparse
import getpass
import ipaddress
import sys

from web.auth import DEFAULT_ADMIN, MIN_PASSWORD_LENGTH, ROLES, HistoryLog, SessionManager, UserStore, default_sessions_path

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="vaultos web", description="Manage VaultOS containers from a browser.")
    parser.add_argument("--host", default=DEFAULT_HOST,
                        help=f"Address to listen on (default {DEFAULT_HOST}, this computer only)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Port to listen on (default {DEFAULT_PORT})")
    users = parser.add_argument_group("users (each option runs and exits)")
    users.add_argument("--set-password", action="store_true",
                       help=f"Set the password of --user (default '{DEFAULT_ADMIN}')")
    users.add_argument("--user", default=DEFAULT_ADMIN, help="User for --set-password")
    users.add_argument("--add-user", metavar="NAME", help="Add a user (asks for a password)")
    users.add_argument("--role", choices=ROLES, default="viewer", help="Role for --add-user (default viewer)")
    users.add_argument("--remove-user", metavar="NAME", help="Remove a user")
    users.add_argument("--list-users", action="store_true", help="List users and roles")
    return parser.parse_args(argv)


def is_loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def prompt_password(who, ask=None):
    """Asks for a new password twice. Returns it, or None if they differ or it is too short."""
    ask = ask or getpass.getpass
    first = ask(f"New password for '{who}' (min {MIN_PASSWORD_LENGTH} characters): ")
    if len(first) < MIN_PASSWORD_LENGTH:
        print(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.", file=sys.stderr)
        return None
    if ask("Repeat password: ") != first:
        print("Passwords do not match.", file=sys.stderr)
        return None
    return first


def manage_users(args, users):
    """Runs a user-management option. Returns an exit code, or None if none was given."""
    try:
        if args.list_users:
            for u in users.list():
                print(f"{u['name']}\t{u['role']}")
            return 0
        if args.remove_user:
            users.remove(args.remove_user)
            print(f"Removed '{args.remove_user}'.")
            return 0
        if args.add_user:
            password = prompt_password(args.add_user)
            if password is None:
                return 1
            name = users.add(args.add_user, password, args.role)
            print(f"Added '{name}' ({args.role}).")
            return 0
        if args.set_password:
            password = prompt_password(args.user)
            if password is None:
                return 1
            users.set_password(args.user, password)
            print(f"Password for '{args.user}' saved to {users.path}.")
            return 0
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    return None


def run(argv=None, users=None, history=None, serve=None, sessions=None):
    """Returns an exit code."""
    args = parse_args(argv if argv is not None else [])
    users = users or UserStore()

    code = manage_users(args, users)
    if code is not None:
        return code

    if not users.has_users():
        if not sys.stdin.isatty():
            print("No users yet. Run `vaultos web --set-password` to create the admin first.", file=sys.stderr)
            return 1
        print(f"First run: create the admin user '{DEFAULT_ADMIN}'.")
        password = prompt_password(DEFAULT_ADMIN)
        if password is None:
            return 1
        users.set_password(DEFAULT_ADMIN, password)

    if not is_loopback(args.host):
        print(f"Warning: listening on {args.host} makes VaultOS Web reachable from other machines over plain HTTP.\n"
              "Operators and admins can create containers and mount host folders. Put it behind a TLS "
              "reverse proxy on a trusted network.", file=sys.stderr)

    from docker_manager import DockerManager
    from web.app import create_app
    try:
        manager = DockerManager()
    except RuntimeError as e:
        print(e, file=sys.stderr)
        return 1

    sessions = sessions or SessionManager(path=default_sessions_path())
    app = create_app(manager, users, sessions, history or HistoryLog())
    print(f"VaultOS Web on http://{args.host}:{args.port}/  (Ctrl+C to stop)")
    if serve is None:
        import uvicorn
        serve = uvicorn.run
    try:
        serve(app, host=args.host, port=args.port, log_level="warning")
    finally:
        sessions.close()
    return 0
