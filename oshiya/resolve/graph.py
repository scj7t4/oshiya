"""Build the feature graph and put it in install order.

Starting from the features in devcontainer.json, each feature is fetched and its
metadata read. Every ``dependsOn`` entry is fetched too, recursively, with the options
the dependent gave it. ``installsAfter`` entries are never fetched: they only matter
when the target is already in the graph. The result goes to ``compute_install_order``.

``dependsOn`` and ``installsAfter`` keys are read like ``features`` keys, so local
paths are relative to the folder holding devcontainer.json.
"""

import dataclasses
import logging
from dataclasses import dataclass
from pathlib import Path

from oshiya.parse import DevContainerConfig
from oshiya.parse.models import FeatureOptions
from oshiya.resolve.fetch import FetchedFeature, fetch_feature
from oshiya.resolve.metadata import FeatureMetadata, FeatureMetadataError, read_metadata
from oshiya.resolve.oci import RegistryClient
from oshiya.resolve.order import (
    NodeId,
    OrderNode,
    compute_install_order,
    normalize_resource,
    options_key,
)
from oshiya.resolve.refs import FeatureRef, FeatureRefError, OciFeatureRef, parse_feature_ref

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResolvedFeature:
    """A fetched feature with its metadata, the options it was given, and its graph node."""

    fetched: FetchedFeature
    metadata: FeatureMetadata
    options: FeatureOptions  # as given by the user or the dependent, before defaults
    node: OrderNode


def resolve_install_order(
    config: DevContainerConfig,
    config_dir: Path,
    work_dir: Path,
    client: RegistryClient | None = None,
) -> list[ResolvedFeature]:
    """Fetch every feature (and everything they depend on) and return them in install order.

    Raises ``FeatureRefError``, ``FeatureFetchError``, ``RegistryError``,
    ``FeatureMetadataError`` or ``FeatureOrderError``; each message names the feature.
    """
    walker = _Walker(config_dir, work_dir, client or RegistryClient())
    for raw, options in config.features.items():
        walker.add(raw, options)

    override = [
        normalize_resource(raw, config_dir) for raw in config.override_feature_install_order or []
    ]
    ordered = compute_install_order([f.node for f in walker.features.values()], override)
    return [walker.features[node.node_id] for node in ordered]


class _Walker:
    def __init__(self, config_dir: Path, work_dir: Path, client: RegistryClient) -> None:
        self._config_dir = config_dir
        self._work_dir = work_dir
        self._client = client
        self._fetched: dict[FeatureRef, FetchedFeature] = {}
        self._ids: dict[tuple[str, tuple], NodeId] = {}  # (key, options) -> node id
        self.features: dict[NodeId, ResolvedFeature] = {}

    def add(self, raw: str, options: FeatureOptions) -> NodeId:
        memo_key = (raw, options_key(options))
        if memo_key in self._ids:  # already added, or being added (a dependency cycle)
            return self._ids[memo_key]

        ref = parse_feature_ref(raw, self._config_dir)
        fetched = self._fetch(ref)
        metadata = read_metadata(fetched.path, raw)
        provisional = OrderNode(
            resource=ref.resource,
            version=ref.reference if isinstance(ref, OciFeatureRef) else "local",
            options=options,
            digest=fetched.digest,
        )
        node_id = provisional.node_id
        self._ids[memo_key] = node_id
        if node_id in self.features:  # the same artifact and options under another spelling
            return node_id

        # Registered before recursing so a cycle finds this node instead of looping.
        depends_on = tuple(
            self.add(dep_raw, dep_options) for dep_raw, dep_options in metadata.depends_on.items()
        )
        installs_after = tuple(self._soft_dep(entry, raw) for entry in metadata.installs_after)
        node = dataclasses.replace(
            provisional, depends_on=depends_on, installs_after=installs_after
        )
        self.features[node_id] = ResolvedFeature(fetched, metadata, options, node)
        return node_id

    def _fetch(self, ref: FeatureRef) -> FetchedFeature:
        if ref not in self._fetched:
            self._fetched[ref] = fetch_feature(ref, self._work_dir, self._client)
        return self._fetched[ref]

    def _soft_dep(self, entry: str, owner: str) -> str:
        try:
            return normalize_resource(entry, self._config_dir)
        except FeatureRefError as error:
            raise FeatureMetadataError(
                f"feature {owner!r}: bad installsAfter entry: {error}"
            ) from error
