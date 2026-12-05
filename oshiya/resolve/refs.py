"""Feature references: the keys of the ``features`` object in devcontainer.json.

A key is one of:

- an OCI reference, ``registry/namespace/id[:tag|@sha256:digest]``
- a local path, ``./id`` or ``../id``, relative to the folder holding devcontainer.json
- a tarball URL (``https://.../feature.tgz``): not supported yet
- a deprecated form (bare ``id``, absolute path, GitHub release shorthand): rejected

OCI parsing follows ``getRef`` in the devcontainer CLI: the whole input is
lower-cased, the first segment is the registry, the last is the feature id, and the
tag defaults to ``latest``.
"""

import re
from dataclasses import dataclass
from pathlib import Path

_PATH_COMPONENT = r"[a-z0-9]+(?:[._-][a-z0-9]+)*"
_REPOSITORY_RE = re.compile(rf"^{_PATH_COMPONENT}(?:/{_PATH_COMPONENT})+$")
_REGISTRY_RE = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)*(?::[0-9]+)?$")
_TAG_RE = re.compile(r"^\w[\w.-]{0,127}$")
_DIGEST_RE = re.compile(r"^sha256:[a-f0-9]{64}$")


class FeatureRefError(ValueError):
    """A features key that oshiya cannot use."""

    def __init__(self, raw: str, reason: str) -> None:
        super().__init__(f"feature {raw!r}: {reason}")
        self.raw = raw


@dataclass(frozen=True)
class OciFeatureRef:
    """A feature published to an OCI registry."""

    raw: str
    registry: str
    repository: str  # namespace/id, e.g. "devcontainers/features/node"
    reference: str  # a tag ("1") or a digest ("sha256:...")

    @property
    def id(self) -> str:
        return self.repository.rsplit("/", 1)[-1]

    @property
    def resource(self) -> str:
        """The reference without tag or digest; how installsAfter and overrides match."""
        return f"{self.registry}/{self.repository}"


@dataclass(frozen=True)
class LocalFeatureRef:
    """A feature in a folder next to devcontainer.json."""

    raw: str
    path: Path  # absolute

    @property
    def id(self) -> str:
        return self.path.name

    @property
    def resource(self) -> str:
        return str(self.path)


type FeatureRef = OciFeatureRef | LocalFeatureRef


def parse_feature_ref(raw: str, config_dir: Path) -> FeatureRef:
    """Classify and parse one features key.

    ``config_dir`` is the folder holding devcontainer.json; local paths are
    resolved against it. Raises ``FeatureRefError`` for unsupported or malformed keys.
    """
    if raw.startswith(("./", "../")):
        return LocalFeatureRef(raw=raw, path=(config_dir / raw).resolve())
    if raw.startswith(("http://", "https://")):
        raise FeatureRefError(raw, "tarball URL features are not supported yet")
    if raw.startswith("/"):
        raise FeatureRefError(
            raw, "absolute paths are not allowed; use a path relative to devcontainer.json"
        )
    return _parse_oci_ref(raw)


def normalize_resource(raw: str, config_dir: Path) -> str:
    """Turn a features key, installsAfter entry or override entry into its resource.

    The resource is the reference without tag or digest (OCI), or the absolute path
    (local); it is what installsAfter and overrideFeatureInstallOrder match on.
    """
    return parse_feature_ref(raw, config_dir).resource


def _parse_oci_ref(raw: str) -> OciFeatureRef:
    text = raw.lower()

    at = text.rfind("@")
    colon = text.rfind(":")
    if at != -1:
        resource, reference = text[:at], text[at + 1 :]
        if not _DIGEST_RE.match(reference):
            raise FeatureRefError(raw, f"invalid digest {reference!r}; expected sha256:<64 hex>")
    elif colon > text.rfind("/"):
        resource, reference = text[:colon], text[colon + 1 :]
        if not _TAG_RE.match(reference):
            raise FeatureRefError(raw, f"invalid tag {reference!r}")
    else:
        resource, reference = text, "latest"

    registry, _, repository = resource.partition("/")
    if "/" not in repository:
        raise FeatureRefError(
            raw,
            "expected an OCI reference like ghcr.io/owner/repo/feature:1 "
            "or a local path starting with ./",
        )
    if not _REGISTRY_RE.match(registry):
        raise FeatureRefError(raw, f"invalid registry {registry!r}")
    if not _REPOSITORY_RE.match(repository):
        raise FeatureRefError(raw, f"invalid repository path {repository!r}")

    return OciFeatureRef(raw=raw, registry=registry, repository=repository, reference=reference)
