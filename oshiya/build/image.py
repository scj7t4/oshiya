"""Build the image: one working container, one ``buildah run`` per feature.

For each feature, in install order:

1. ``buildah config --env`` applies the feature's ``containerEnv`` (``${VAR}`` is
   expanded against the image's environment so far, as a Dockerfile ``ENV`` would), so
   its own ``install.sh`` and later features see it.
2. ``buildah copy`` puts the feature's folder in the container.
3. ``buildah run`` runs ``install.sh`` as root with the options and built-in user
   variables as environment variables, then deletes the folder, so the final layer
   holds only what the install changed.

Last, the ``devcontainer.metadata`` label is written (appended to the base image's) and
the container is committed. The working container is removed even when a step fails.
"""

import logging
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from oshiya.build.buildah import Buildah, BuildError
from oshiya.parse import DevContainerConfig
from oshiya.resolve import (
    LABEL_NAME,
    MetadataLabelError,
    Resolution,
    ResolvedFeature,
    build_label,
    config_entry,
    parse_label,
)
from oshiya.resolve.options import builtin_env, install_env

logger = logging.getLogger(__name__)

INSTALL_SCRIPT = "install.sh"
# A path inside the container being built (not a host temp file), removed after each install.
FEATURE_DIR = "/tmp/oshiya-feature"  # noqa: S108
# $1 is the folder, removed whatever the install did. Like the devcontainer CLI, the
# users' home directories are looked up in the container once the base image is known.
_INSTALL_COMMAND = """\
(
home() { if [ "$1" = root ]; then echo /root; else getent passwd "$1" | cut -d: -f6; fi; }
_REMOTE_USER_HOME=$(home "$_REMOTE_USER")
_CONTAINER_USER_HOME=$(home "$_CONTAINER_USER")
[ -n "$_REMOTE_USER_HOME" ] || { echo "oshiya: no user $_REMOTE_USER" >&2; exit 1; }
[ -n "$_CONTAINER_USER_HOME" ] || { echo "oshiya: no user $_CONTAINER_USER" >&2; exit 1; }
export _REMOTE_USER_HOME _CONTAINER_USER_HOME
cd "$1" && chmod +x install.sh && ./install.sh
); status=$?; rm -rf "$1"; exit $status
"""
ROOT = "root"
_USER_KEYS = ("remoteUser", "containerUser")

_VARIABLE = re.compile(r"\$\{(\w+)\}|\$(\w+)")


def expand_env(value: str, env: Mapping[str, str]) -> str:
    """Replace ``$VAR`` and ``${VAR}`` with their value in ``env`` (empty when unset)."""
    return _VARIABLE.sub(lambda m: env.get(m.group(1) or m.group(2), ""), value)


def check_installable(resolution: Resolution) -> None:
    """Fail before any container exists if a feature has no ``install.sh``."""
    for feature in resolution.order:
        if not (feature.fetched.path / INSTALL_SCRIPT).is_file():
            raise BuildError(
                f"feature {feature.fetched.ref.raw!r}: "
                f"no {INSTALL_SCRIPT} in {feature.fetched.path}"
            )


def build_image(
    config: DevContainerConfig,
    resolution: Resolution,
    buildah: Buildah,
    tag: str,
    authfile: Path | None = None,
) -> None:
    """Install every feature in ``resolution`` onto ``config.image`` and commit it as ``tag``."""
    check_installable(resolution)
    container = buildah.from_image(config.image, authfile)
    logger.info("Created working container %s from %s", container, config.image)
    try:
        _install_all(buildah, container, config, resolution, tag)
    finally:
        try:
            buildah.remove(container)
        except BuildError as error:
            logger.warning("could not remove working container %s: %s", container, error)


def resolve_users(config: DevContainerConfig, base: Mapping[str, Any]) -> tuple[str, str]:
    """``(remote user, container user)``, as the devcontainer CLI picks them.

    The container user is ``containerUser`` from the config, else from the base image's
    metadata label, else the image's ``USER``, else root. The remote user is
    ``remoteUser`` from the config, else from the label, else the container user.
    """
    entries = parse_label((base.get("Labels") or {}).get(LABEL_NAME))
    from_label = {}
    for entry in entries:  # later entries win
        if isinstance(entry, dict):
            from_label.update({k: v for k, v in entry.items() if k in _USER_KEYS and v})
    image_user = str(base.get("User") or "").split(":")[0]  # drop any ":group"
    container_user = config.container_user or from_label.get("containerUser") or image_user or ROOT
    remote_user = config.remote_user or from_label.get("remoteUser") or container_user
    return remote_user, container_user


def _install_all(
    buildah: Buildah,
    container: str,
    config: DevContainerConfig,
    resolution: Resolution,
    tag: str,
) -> None:
    base = buildah.image_config(container)
    image_env = dict(entry.split("=", 1) for entry in base.get("Env") or [] if "=" in entry)
    try:
        remote_user, container_user = resolve_users(config, base)
    except MetadataLabelError as error:
        raise BuildError(f"base image: {error}") from error
    logger.info("Installing for remote user %s, container user %s", remote_user, container_user)
    builtins = builtin_env(remote_user, container_user)
    total = len(resolution.order)
    for position, feature in enumerate(resolution.order, start=1):
        logger.info("Installing %s (%d/%d)", feature.fetched.ref.raw, position, total)
        _apply_container_env(buildah, container, feature, image_env)
        _install(buildah, container, feature, position, builtins)

    try:
        label = build_label(
            resolution.order, (base.get("Labels") or {}).get(LABEL_NAME), config_entry(config)
        )
    except MetadataLabelError as error:
        raise BuildError(f"base image: {error}") from error
    if label:
        buildah.set_label(container, LABEL_NAME, label)
    if config.container_user:
        buildah.config(container, ["--user", config.container_user])
    buildah.commit(container, tag)
    logger.info("Built %s", tag)


def _apply_container_env(
    buildah: Buildah, container: str, feature: ResolvedFeature, image_env: dict[str, str]
) -> None:
    updates = {}
    for key, value in feature.metadata.container_env.items():
        updates[key] = expand_env(value, image_env)
        image_env[key] = updates[key]
    buildah.set_env(container, updates)


def _install(
    buildah: Buildah,
    container: str,
    feature: ResolvedFeature,
    position: int,
    builtins: Mapping[str, str],
) -> None:
    destination = f"{FEATURE_DIR}-{position}"
    buildah.copy(container, feature.fetched.path, destination)
    try:
        buildah.run(
            container,
            ["/bin/sh", "-c", _INSTALL_COMMAND, "sh", destination],
            install_env(feature, builtins),
            user=ROOT,  # installs always run as root, whatever the image's USER
        )
    except BuildError as error:
        raise BuildError(f"feature {feature.fetched.ref.raw!r}: install failed: {error}") from error
