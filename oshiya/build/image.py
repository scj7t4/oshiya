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

from oshiya.build.buildah import Buildah, BuildError
from oshiya.parse import DevContainerConfig
from oshiya.resolve import LABEL_NAME, MetadataLabelError, Resolution, ResolvedFeature, build_label
from oshiya.resolve.options import builtin_env, install_env

logger = logging.getLogger(__name__)

INSTALL_SCRIPT = "install.sh"
# A path inside the container being built (not a host temp file), removed after each install.
FEATURE_DIR = "/tmp/oshiya-feature"  # noqa: S108
# $1 is the folder. The folder is removed whatever the install did.
_INSTALL_COMMAND = (
    'cd "$1" && chmod +x install.sh && ./install.sh; status=$?; rm -rf "$1"; exit $status'
)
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
        _install_all(buildah, container, resolution, tag)
    finally:
        try:
            buildah.remove(container)
        except BuildError as error:
            logger.warning("could not remove working container %s: %s", container, error)


def _install_all(buildah: Buildah, container: str, resolution: Resolution, tag: str) -> None:
    base = buildah.image_config(container)
    image_env = dict(entry.split("=", 1) for entry in base.get("Env") or [] if "=" in entry)
    builtins = builtin_env()
    total = len(resolution.order)
    for position, feature in enumerate(resolution.order, start=1):
        logger.info("Installing %s (%d/%d)", feature.fetched.ref.raw, position, total)
        _apply_container_env(buildah, container, feature, image_env)
        _install(buildah, container, feature, position, builtins)

    try:
        label = build_label(resolution.order, (base.get("Labels") or {}).get(LABEL_NAME))
    except MetadataLabelError as error:
        raise BuildError(f"base image: {error}") from error
    if label:
        buildah.set_label(container, LABEL_NAME, label)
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
        )
    except BuildError as error:
        raise BuildError(f"feature {feature.fetched.ref.raw!r}: install failed: {error}") from error
