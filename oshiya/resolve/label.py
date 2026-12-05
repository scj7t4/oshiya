"""The ``devcontainer.metadata`` image label.

Tools that start containers from an image (the devcontainer CLI, VS Code, Codespaces)
read this label and apply what it holds: mounts, ``privileged``, ``capAdd``,
``entrypoint``, lifecycle hooks and so on. Writing it is how a pre-built image keeps
the runtime settings its features ask for. A plain ``podman run`` ignores it.

The value is a JSON array, built as the devcontainer CLI builds it:

1. the entries already on the base image (a single object is accepted as one entry),
2. one entry per feature, in install order: ``{"id": <ref as written>, ...LABEL_KEYS}``,
3. an entry for devcontainer.json itself, last. Of the keys that entry can carry,
   oshiya's config model accepts ``remoteUser`` and ``containerUser``.
"""

import json
from collections.abc import Mapping, Sequence
from typing import Any

from oshiya.parse import DevContainerConfig
from oshiya.resolve.graph import ResolvedFeature

LABEL_NAME = "devcontainer.metadata"


class MetadataLabelError(Exception):
    """The base image's existing metadata label cannot be read."""


def feature_entry(feature: ResolvedFeature) -> dict[str, Any]:
    """The label entry for one feature: its ref as written, then its runtime properties."""
    return {"id": feature.fetched.ref.raw, **feature.metadata.label_properties}


def config_entry(config: DevContainerConfig) -> dict[str, Any]:
    """The label entry for the config itself: the users it sets, if any."""
    entry = {"remoteUser": config.remote_user, "containerUser": config.container_user}
    return {key: value for key, value in entry.items() if value}


def parse_label(value: str | None) -> list[Any]:
    """Parse an existing label value into its entries; ``None`` or empty means none."""
    if not value or not value.strip():
        return []
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as error:
        raise MetadataLabelError(
            f"existing {LABEL_NAME} label is not valid JSON: {error}"
        ) from error
    if isinstance(parsed, dict):
        return [parsed]
    if isinstance(parsed, list):
        return parsed
    raise MetadataLabelError(f"existing {LABEL_NAME} label is not a JSON array or object")


def build_label(
    features: Sequence[ResolvedFeature],
    base_label: str | None = None,
    config_entry: Mapping[str, Any] | None = None,
) -> str | None:
    """The new label value, or ``None`` when there is nothing to record.

    ``features`` must already be in install order. ``base_label`` is the value of the
    label on the base image, if it has one; its entries are kept, first. ``config_entry``
    (see ``config_entry``) goes last.
    """
    entries = [*parse_label(base_label), *(feature_entry(f) for f in features)]
    if config_entry:
        entries.append(dict(config_entry))
    entries = [e for e in entries if e != {}]
    if not entries:
        return None
    return json.dumps(entries, separators=(",", ":"))
