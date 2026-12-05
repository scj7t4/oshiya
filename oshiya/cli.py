"""Command-line interface: ``oshiya <command> ...``."""

import argparse
import getpass
import logging
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO

from oshiya.auth import (
    AuthFileError,
    Credentials,
    LoginError,
    default_auth_file,
    normalize_registry,
    remove_credentials,
    store_credentials,
    verify_credentials,
)

logger = logging.getLogger(__name__)

type Prompt = Callable[[str], str]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oshiya", description="Build Dev Container Features into an OCI image."
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    authfile_help = (
        "credentials file (default: $REGISTRY_AUTH_FILE or ~/.config/containers/auth.json)"
    )

    login = commands.add_parser(
        "login",
        help="save credentials for a registry",
        description="Check credentials against a registry, then save them for later pulls.",
    )
    login.add_argument("registry", help="registry host, e.g. ghcr.io")
    login.add_argument("-u", "--username", help="user name (prompted for if omitted)")
    login.add_argument(
        "--password-stdin",
        action="store_true",
        help="read the password (or token) from standard input instead of prompting",
    )
    login.add_argument("--authfile", type=Path, help=authfile_help)
    login.set_defaults(handler=_login)

    logout = commands.add_parser(
        "logout",
        help="forget saved credentials for a registry",
        description="Remove a registry's saved credentials.",
    )
    logout.add_argument("registry", help="registry host, e.g. ghcr.io")
    logout.add_argument("--authfile", type=Path, help=authfile_help)
    logout.set_defaults(handler=_logout)

    return parser


def run(
    argv: Sequence[str],
    *,
    stdin: TextIO | None = None,
    prompt: Prompt = input,
    prompt_password: Prompt = getpass.getpass,
) -> int:
    """Parse ``argv`` and run the command; return the exit code.

    The input sources are parameters so tests can supply them.
    """
    args = build_parser().parse_args(argv)
    args.stdin = stdin or sys.stdin
    args.prompt = prompt
    args.prompt_password = prompt_password
    try:
        args.registry = normalize_registry(args.registry)
        return args.handler(args)
    except (ValueError, AuthFileError, LoginError) as error:
        logger.error("%s", error)
        return 1


def _login(args: argparse.Namespace) -> int:
    if args.password_stdin and not args.username:
        raise ValueError("--password-stdin requires --username")
    username = args.username or args.prompt("Username: ").strip()
    if args.password_stdin:
        password = args.stdin.read().rstrip("\r\n")
    else:
        password = args.prompt_password("Password: ")
    if not username or not password:
        raise ValueError(f"{args.registry}: a username and password are required")

    credentials = Credentials(username, password)
    if not verify_credentials(args.registry, credentials):
        logger.warning(
            "%s allows anonymous access; credentials were saved without being checked",
            args.registry,
        )
    auth_file = args.authfile or default_auth_file()
    store_credentials(args.registry, credentials, auth_file)
    logger.info("Login succeeded for %s (saved to %s)", args.registry, auth_file)
    return 0


def _logout(args: argparse.Namespace) -> int:
    auth_file = args.authfile or default_auth_file()
    if not remove_credentials(args.registry, auth_file):
        logger.error("Not logged in to %s (no entry in %s)", args.registry, auth_file)
        return 1
    logger.info("Removed login for %s from %s", args.registry, auth_file)
    return 0
