"""Collect feature artifacts into local directories.

Each feature ends up as a directory holding ``devcontainer-feature.json`` and
``install.sh``, ready for metadata reading and for the build stage to copy in:

- OCI features are pulled from their registry and extracted under ``work_dir``.
- Local features are used where they are, after checking they look like a feature.
"""

import hashlib
import logging
import shutil
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from oshiya.parse import DevContainerConfig
from oshiya.resolve.metadata import METADATA_FILE
from oshiya.resolve.oci import RegistryClient
from oshiya.resolve.refs import FeatureRef, LocalFeatureRef, OciFeatureRef, parse_feature_ref

FEATURE_LAYER_MEDIA_TYPE = "application/vnd.devcontainers.layer.v1+tar"

logger = logging.getLogger(__name__)


class FeatureFetchError(Exception):
    """A feature could not be collected; the message names the feature ref."""


@dataclass(frozen=True)
class FetchedFeature:
    ref: FeatureRef
    path: Path  # directory containing devcontainer-feature.json
    digest: str | None = None  # the layer digest, for OCI features
    manifest_digest: str | None = None  # digest of the manifest the layer came from


def collect_features(
    config: DevContainerConfig,
    config_dir: Path,
    work_dir: Path,
    client: RegistryClient | None = None,
) -> list[FetchedFeature]:
    """Fetch every feature listed in ``config``, in the order they are listed.

    ``config_dir`` is the folder holding devcontainer.json (local paths are relative
    to it); OCI features are extracted into subdirectories of ``work_dir``.
    """
    client = client or RegistryClient()
    refs = [parse_feature_ref(raw, config_dir) for raw in config.features]
    return [fetch_feature(ref, work_dir, client) for ref in refs]


def fetch_feature(ref: FeatureRef, work_dir: Path, client: RegistryClient) -> FetchedFeature:
    match ref:
        case LocalFeatureRef():
            return _use_local(ref)
        case OciFeatureRef():
            return _pull_oci(ref, work_dir, client)


def _use_local(ref: LocalFeatureRef) -> FetchedFeature:
    if not ref.path.is_dir():
        raise FeatureFetchError(f"feature {ref.raw!r}: {ref.path} is not a directory")
    _require_metadata(ref, ref.path)
    logger.debug("Using local feature %s at %s", ref.raw, ref.path)
    return FetchedFeature(ref=ref, path=ref.path)


def _pull_oci(ref: OciFeatureRef, work_dir: Path, client: RegistryClient) -> FetchedFeature:
    logger.info("Fetching feature %s", ref.raw)
    manifest = client.fetch_manifest(ref)
    layer = _feature_layer(ref, manifest.content)
    digest: str = layer["digest"]

    # Keyed on what is pulled (repository and manifest digest), not on the key as written:
    # a pinned and an unpinned ref with the same key must not share a folder.
    identity = f"{ref.registry}/{ref.repository}@{manifest.digest}"
    dest = work_dir / f"{ref.id}-{hashlib.sha256(identity.encode()).hexdigest()[:12]}"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    archive = dest.with_name(f"{dest.name}.tar")
    try:
        client.download_blob(ref, digest, archive)
        _verify_blob(ref, archive, digest, layer["size"])
        try:
            with tarfile.open(archive, mode="r:*") as tar:
                tar.extractall(dest, filter="data")
        except tarfile.TarError as error:
            raise FeatureFetchError(
                f"feature {ref.raw!r}: cannot extract layer: {error}"
            ) from error
    finally:
        archive.unlink(missing_ok=True)

    _require_metadata(ref, dest)
    logger.debug("Extracted feature %s (%s) to %s", ref.raw, digest, dest)
    return FetchedFeature(ref=ref, path=dest, digest=digest, manifest_digest=manifest.digest)


def _verify_blob(ref: OciFeatureRef, archive: Path, digest: str, size: int) -> None:
    actual_size = archive.stat().st_size
    if actual_size != size:
        raise FeatureFetchError(
            f"feature {ref.raw!r}: layer is {actual_size} bytes, manifest says {size}"
        )
    with archive.open("rb") as stream:
        actual = f"sha256:{hashlib.file_digest(stream, 'sha256').hexdigest()}"
    if actual != digest:
        raise FeatureFetchError(f"feature {ref.raw!r}: layer digest is {actual}, expected {digest}")


def _feature_layer(ref: OciFeatureRef, manifest: dict[str, Any]) -> dict[str, Any]:
    layers = manifest.get("layers")
    if not isinstance(layers, list):
        raise FeatureFetchError(f"feature {ref.raw!r}: manifest has no layers")
    for layer in layers:
        if isinstance(layer, dict) and layer.get("mediaType") == FEATURE_LAYER_MEDIA_TYPE:
            if not isinstance(layer.get("digest"), str) or not isinstance(layer.get("size"), int):
                raise FeatureFetchError(f"feature {ref.raw!r}: feature layer lacks digest or size")
            if not layer["digest"].startswith("sha256:"):
                raise FeatureFetchError(
                    f"feature {ref.raw!r}: unsupported digest algorithm in {layer['digest']!r}"
                )
            return layer
    raise FeatureFetchError(
        f"feature {ref.raw!r}: manifest has no {FEATURE_LAYER_MEDIA_TYPE} layer; "
        "is this a Dev Container Feature?"
    )


def _require_metadata(ref: FeatureRef, path: Path) -> None:
    if not (path / METADATA_FILE).is_file():
        raise FeatureFetchError(f"feature {ref.raw!r}: no {METADATA_FILE} in {path}")
