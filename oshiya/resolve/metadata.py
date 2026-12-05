"""Read ``devcontainer-feature.json``.

The file is JSONC. We use ``options``, ``containerEnv``, ``dependsOn`` and
``installsAfter``, plus ``currentId`` and ``legacyIds`` (other names the feature is
known by, used to match ``installsAfter`` entries) and ``deprecated`` (the graph
builder warns when a deprecated feature is installed). The runtime keys in ``LABEL_KEYS``
(``mounts``, ``privileged``, ...) are kept as ``label_properties``, to go into the image's
``devcontainer.metadata`` label. Keys that only describe the feature (``name``,
``description``, ...) are accepted quietly. Any other key is logged as a warning and
ignored, because the image may then differ from what the devcontainer CLI builds.
"""

import json
import logging
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from oshiya.parse.jsonc import loads_jsonc
from oshiya.parse.models import FeatureOptions

METADATA_FILE = "devcontainer-feature.json"

# The keys the devcontainer CLI copies from a feature into its metadata label entry
# (``pickFeatureProperties``). containerEnv is not one of them: it is set on the image.
LABEL_KEYS = (
    "onCreateCommand",
    "updateContentCommand",
    "postCreateCommand",
    "postStartCommand",
    "postAttachCommand",
    "init",
    "privileged",
    "capAdd",
    "securityOpt",
    "entrypoint",
    "mounts",
    "customizations",
)
_USED_KEYS = frozenset(
    {
        "id",
        "version",
        "options",
        "containerEnv",
        "dependsOn",
        "installsAfter",
        "currentId",
        "legacyIds",
        "deprecated",
    }
)
_INFORMATIONAL_KEYS = frozenset(
    {"name", "description", "documentationURL", "licenseURL", "keywords", "$schema"}
)

logger = logging.getLogger(__name__)


class FeatureMetadataError(Exception):
    """A feature's metadata is unreadable or invalid; the message names the feature."""


class FeatureOption(BaseModel):
    """One entry of ``options``. ``enum`` and ``proposals`` are not enforced."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    type: Literal["string", "boolean"]
    default: str | bool | None = None


class FeatureMetadata(BaseModel):
    """The parts of ``devcontainer-feature.json`` that oshiya uses."""

    model_config = ConfigDict(extra="ignore", frozen=True, populate_by_name=True)

    id: str | None = None
    version: str | None = None
    options: dict[str, FeatureOption] = Field(default_factory=dict)
    container_env: dict[str, str] = Field(default_factory=dict, alias="containerEnv")
    depends_on: dict[str, FeatureOptions] = Field(default_factory=dict, alias="dependsOn")
    installs_after: list[str] = Field(default_factory=list, alias="installsAfter")
    current_id: str | None = Field(default=None, alias="currentId")
    legacy_ids: list[str] = Field(default_factory=list, alias="legacyIds")
    deprecated: bool = False
    # Raw values of the LABEL_KEYS present in the file, for the metadata label.
    label_properties: dict[str, Any] = Field(default_factory=dict)


def feature_aliases(metadata: FeatureMetadata) -> list[str]:
    """The ids the feature answers to: ``currentId`` (else ``id``), then ``legacyIds``."""
    current = metadata.current_id or metadata.id
    return [*([current] if current else []), *metadata.legacy_ids]


def read_metadata(feature_dir: Path, name: str) -> FeatureMetadata:
    """Read and validate the metadata file in ``feature_dir``.

    ``name`` is the feature ref as the user wrote it, used in error messages.
    """
    path = feature_dir / METADATA_FILE
    try:
        raw = loads_jsonc(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise FeatureMetadataError(
            f"feature {name!r}: cannot read {METADATA_FILE}: {error}"
        ) from error
    if not isinstance(raw, dict):
        raise FeatureMetadataError(f"feature {name!r}: {METADATA_FILE} is not a JSON object")

    for key in sorted(raw.keys() - _USED_KEYS - _INFORMATIONAL_KEYS - set(LABEL_KEYS)):
        logger.warning(
            "feature %r: %r in %s is not supported and is ignored; "
            "the image may differ from the devcontainer CLI's",
            name,
            key,
            METADATA_FILE,
        )
    try:
        metadata = FeatureMetadata.model_validate(raw)
    except ValidationError as error:
        raise FeatureMetadataError(f"feature {name!r}: invalid {METADATA_FILE}: {error}") from error
    return metadata.model_copy(
        update={"label_properties": {k: raw[k] for k in LABEL_KEYS if k in raw}}
    )
