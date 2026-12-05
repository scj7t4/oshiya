"""Command-line interface: ``oshiya <command> ...``."""

import argparse
import getpass
import logging
import sys
import tempfile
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
from oshiya.build import Buildah, BuildError, build_image
from oshiya.lock import build_lockfile, write_lockfile
from oshiya.parse import DevContainerConfig, parse_devcontainer
from oshiya.report import format_report
from oshiya.resolve import (
    FeatureFetchError,
    FeatureMetadataError,
    FeatureOrderError,
    Lockfile,
    LockfileError,
    RegistryClient,
    RegistryError,
    Resolution,
    lockfile_path,
    read_lockfile,
    resolve_features,
)

logger = logging.getLogger(__name__)

# The config oshiya reads when none is named. It has the same format as devcontainer.json.
DEFAULT_CONFIG_PATH = Path(".devcontainer/oshiya.json")

type Prompt = Callable[[str], str]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oshiya", description="Build Dev Container Features into an OCI image."
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")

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

    inspect = commands.add_parser(
        "inspect",
        help="show the feature dependency tree and install order",
        description=(
            "Fetch every feature listed in the config (and what they depend on), "
            "then print the dependency tree and the install order oshiya would use. "
            "Features are pulled at the versions in the lockfile when there is one. "
            "Nothing is built."
        ),
    )
    inspect.add_argument(
        "config",
        nargs="?",
        type=Path,
        help=f"path to the config file (default: {DEFAULT_CONFIG_PATH})",
    )
    inspect.add_argument(
        "-l",
        "--lockfile",
        type=Path,
        help="lockfile to resolve versions from (default: oshiya-lock.json next to the config, "
        "if there is one)",
    )
    inspect.add_argument("--authfile", type=Path, help=authfile_help)
    inspect.set_defaults(handler=_inspect)

    build = commands.add_parser(
        "build",
        help="build an image with the features installed",
        description=(
            "Resolve the features as 'inspect' does (at the versions in the lockfile when "
            "there is one), then use buildah to start from the base image, run each "
            "feature's install.sh in its own step, and commit the result. The "
            "devcontainer.metadata label is added to the image. buildah's isolation and "
            "storage driver come from BUILDAH_ISOLATION and STORAGE_DRIVER."
        ),
    )
    build.add_argument(
        "config",
        nargs="?",
        type=Path,
        help=f"path to the config file (default: {DEFAULT_CONFIG_PATH})",
    )
    build.add_argument("-t", "--tag", required=True, help="name for the image, e.g. myimage:1")
    build.add_argument(
        "-l",
        "--lockfile",
        type=Path,
        help="lockfile to resolve versions from (default: oshiya-lock.json next to the config, "
        "if there is one)",
    )
    build.add_argument(
        "--keep-on-failure",
        action="store_true",
        help="when a feature fails to install, keep the working container and the "
        "intermediate images (instead of removing them) so the failure can be inspected; "
        "the log says how to inspect and remove them",
    )
    build.add_argument("--authfile", type=Path, help=authfile_help)
    build.set_defaults(handler=_build)

    lock = commands.add_parser(
        "lock",
        help="write a lockfile recording what each feature resolved to",
        description=(
            "Fetch every OCI feature listed in the config (and what they depend on) and "
            "write oshiya-lock.json next to the config (or to --output), in the "
            "devcontainer lockfile format."
        ),
    )
    lock.add_argument(
        "config",
        nargs="?",
        type=Path,
        help=f"path to the config file (default: {DEFAULT_CONFIG_PATH})",
    )
    lock.add_argument(
        "-o",
        "--output",
        type=Path,
        help="where to write the lockfile (default: oshiya-lock.json next to the config); "
        "pass it to 'inspect' and 'build' with --lockfile",
    )
    lock.add_argument("--authfile", type=Path, help=authfile_help)
    lock.set_defaults(handler=_lock)

    return parser


def run(
    argv: Sequence[str],
    *,
    stdin: TextIO | None = None,
    prompt: Prompt = input,
    prompt_password: Prompt = getpass.getpass,
    stdout: TextIO | None = None,
    registry_client: RegistryClient | None = None,
    buildah: Buildah | None = None,
) -> int:
    """Parse ``argv`` and run the command; return the exit code.

    The input sources are parameters so tests can supply them.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        # No command given: show the full help, including the command list.
        (stdout or sys.stdout).write(parser.format_help())
        return 2
    args.stdin = stdin or sys.stdin
    args.prompt = prompt
    args.prompt_password = prompt_password
    args.stdout = stdout or sys.stdout
    args.registry_client = registry_client
    args.buildah = buildah or Buildah()
    try:
        return args.handler(args)
    except (
        ValueError,
        OSError,
        AuthFileError,
        LoginError,
        FeatureFetchError,
        FeatureMetadataError,
        FeatureOrderError,
        LockfileError,
        RegistryError,
        BuildError,
    ) as error:
        logger.error("%s", error)
        return 1


def _login(args: argparse.Namespace) -> int:
    args.registry = normalize_registry(args.registry)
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
    args.registry = normalize_registry(args.registry)
    auth_file = args.authfile or default_auth_file()
    if not remove_credentials(args.registry, auth_file):
        logger.error("Not logged in to %s (no entry in %s)", args.registry, auth_file)
        return 1
    logger.info("Removed login for %s from %s", args.registry, auth_file)
    return 0


def _resolve_config(
    args: argparse.Namespace, work_dir: Path, *, use_lockfile: bool = False
) -> tuple[Path, DevContainerConfig, Resolution, RegistryClient]:
    """Parse the config named in ``args`` and resolve its features into ``work_dir``.

    Fetched features stay in ``work_dir``, so the caller decides how long they live.

    With ``use_lockfile``, versions come from ``--lockfile``, else from the lockfile next
    to the config when it exists.
    """
    config_path = args.config or DEFAULT_CONFIG_PATH
    if not config_path.is_file():
        hint = "" if args.config else "; pass the path of a config file to use another"
        raise ValueError(f"config file not found: {config_path}{hint}")
    config = parse_devcontainer(config_path)
    client = args.registry_client or RegistryClient(auth_file=args.authfile)
    lockfile = _find_lockfile(args, config_path) if use_lockfile else None
    resolution = resolve_features(config, config_path.resolve().parent, work_dir, client, lockfile)
    return config_path, config, resolution, client


def _find_lockfile(args: argparse.Namespace, config_path: Path) -> Lockfile | None:
    """The lockfile named by ``--lockfile``, else the one next to the config, else None."""
    if args.lockfile:
        if not args.lockfile.is_file():
            raise ValueError(f"lockfile not found: {args.lockfile}")
        path = args.lockfile
    else:
        path = lockfile_path(config_path)
        if not path.is_file():
            logger.info("No lockfile at %s; resolving versions from the registry", path)
            return None
    logger.info("Using lockfile %s", path)
    return read_lockfile(path)


def _inspect(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory(prefix="oshiya-inspect-") as work_dir:
        _, _, resolution, _ = _resolve_config(args, Path(work_dir), use_lockfile=True)
    args.stdout.write(format_report(resolution))
    return 0


def _build(args: argparse.Namespace) -> int:
    # The extracted features are copied into the container, so they must outlive resolution.
    with tempfile.TemporaryDirectory(prefix="oshiya-build-") as work_dir:
        _, config, resolution, _ = _resolve_config(args, Path(work_dir), use_lockfile=True)
        build_image(config, resolution, args.buildah, args.tag, args.authfile, args.keep_on_failure)
    return 0


def _lock(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory(prefix="oshiya-lock-") as work_dir:
        config_path, _, resolution, client = _resolve_config(args, Path(work_dir))
    path = args.output or lockfile_path(config_path)
    lockfile = build_lockfile(resolution, client)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_lockfile(path, lockfile)
    logger.info("Wrote %s (%d features locked)", path, len(lockfile["features"]))
    return 0
