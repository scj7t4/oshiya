"""The environment a feature's ``install.sh`` runs with.

Follows the devcontainer CLI: each option becomes a variable named after it, the
user's values over the feature's defaults, plus the built-in user variables.

- The name is upper-cased, characters other than ASCII letters, digits and ``_`` become
  ``_``, and leading digits and underscores collapse to one ``_``.
- Booleans are written ``true`` / ``false``.
- An option with no value and no default is not set.

``_REMOTE_USER`` and ``_CONTAINER_USER`` come from ``builtin_env``; their home
directories are added at install time.
"""

import logging
import re
from collections.abc import Mapping

from oshiya.parse.models import FeatureOptions
from oshiya.resolve.graph import ResolvedFeature
from oshiya.resolve.metadata import FeatureMetadata

logger = logging.getLogger(__name__)


def option_env_name(option: str) -> str:
    """The environment variable name for an option name."""
    return re.sub(r"^[\d_]+", "_", re.sub(r"[^A-Za-z0-9_]", "_", option)).upper()


def _text(value: str | bool) -> str:
    return str(value).lower() if isinstance(value, bool) else value


def option_env(metadata: FeatureMetadata, options: FeatureOptions, name: str) -> dict[str, str]:
    """Variables for ``options`` merged over the defaults in ``metadata``.

    ``name`` is the feature as written, for the warning about options it does not declare
    (they are passed on anyway, as the CLI does).
    """
    values: dict[str, str | bool] = {
        key: option.default
        for key, option in metadata.options.items()
        if option.default is not None
    }
    for key in sorted(options.keys() - metadata.options.keys()):
        logger.warning("feature %r: option %r is not declared by the feature", name, key)
    values.update(options)
    return {option_env_name(key): _text(value) for key, value in values.items()}


def builtin_env(remote_user: str, container_user: str) -> dict[str, str]:
    """``_REMOTE_USER`` and ``_CONTAINER_USER``.

    The matching ``_..._HOME`` variables are not set here: like the CLI, the build looks
    each home up in the container (``getent passwd``), because only the image knows it.
    """
    return {"_REMOTE_USER": remote_user, "_CONTAINER_USER": container_user}


def install_env(feature: ResolvedFeature, builtins: Mapping[str, str]) -> dict[str, str]:
    """The full environment for one feature's install: built-ins, then its options."""
    name = feature.fetched.ref.raw
    env = option_env(feature.metadata, feature.options, name)
    for key in sorted(env.keys() & builtins.keys()):
        logger.warning(
            "feature %r: an option's variable %s collides with a built-in and is ignored",
            name,
            key,
        )
    return {**env, **builtins}
