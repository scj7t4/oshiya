"""The environment a feature's ``install.sh`` runs with.

Follows the devcontainer CLI: each option becomes a variable named after it, the
user's values over the feature's defaults, plus the built-in user variables.

- The name is upper-cased, characters other than letters, digits and ``_`` become
  ``_``, and leading digits and underscores collapse to one ``_``.
- Booleans are written ``true`` / ``false``.
- An option with no value and no default is not set.

oshiya's config has no ``remoteUser`` / ``containerUser`` yet, so ``builtin_env``
defaults both to root.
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
    return re.sub(r"^[\d_]+", "_", re.sub(r"[^\w]", "_", option)).upper()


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


def home_of(user: str) -> str:
    return "/root" if user == "root" else f"/home/{user}"


def builtin_env(remote_user: str = "root", container_user: str = "root") -> dict[str, str]:
    """``_REMOTE_USER``, ``_CONTAINER_USER`` and their home directories."""
    return {
        "_REMOTE_USER": remote_user,
        "_REMOTE_USER_HOME": home_of(remote_user),
        "_CONTAINER_USER": container_user,
        "_CONTAINER_USER_HOME": home_of(container_user),
    }


def install_env(feature: ResolvedFeature, builtins: Mapping[str, str]) -> dict[str, str]:
    """The full environment for one feature's install: built-ins, then its options."""
    return {
        **builtins,
        **option_env(feature.metadata, feature.options, feature.fetched.ref.raw),
    }
