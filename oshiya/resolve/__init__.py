"""Resolve stage: fetch feature artifacts and compute options, env and install order."""

from oshiya.resolve.fetch import FeatureFetchError, FetchedFeature, collect_features, fetch_feature
from oshiya.resolve.graph import (
    Resolution,
    ResolvedFeature,
    ResolvedKey,
    resolve_features,
    resolve_install_order,
)
from oshiya.resolve.label import (
    LABEL_NAME,
    MetadataLabelError,
    build_label,
    config_entry,
    feature_entry,
    parse_label,
)
from oshiya.resolve.lockfile import (
    LOCKFILE_NAME,
    LockedFeature,
    Lockfile,
    LockfileError,
    lockfile_path,
    read_lockfile,
)
from oshiya.resolve.metadata import (
    FeatureMetadata,
    FeatureMetadataError,
    read_metadata,
)
from oshiya.resolve.oci import RegistryClient, RegistryError
from oshiya.resolve.order import (
    FeatureOrderError,
    NodeId,
    OrderNode,
    compute_install_order,
)
from oshiya.resolve.refs import (
    FeatureRef,
    FeatureRefError,
    LocalFeatureRef,
    OciFeatureRef,
    normalize_resource,
    parse_feature_ref,
)

__all__ = [
    "LABEL_NAME",
    "LOCKFILE_NAME",
    "FeatureFetchError",
    "FeatureMetadata",
    "FeatureMetadataError",
    "FeatureOrderError",
    "FeatureRef",
    "FeatureRefError",
    "FetchedFeature",
    "LocalFeatureRef",
    "LockedFeature",
    "Lockfile",
    "LockfileError",
    "MetadataLabelError",
    "NodeId",
    "OciFeatureRef",
    "OrderNode",
    "RegistryClient",
    "RegistryError",
    "Resolution",
    "ResolvedFeature",
    "ResolvedKey",
    "build_label",
    "collect_features",
    "compute_install_order",
    "config_entry",
    "feature_entry",
    "fetch_feature",
    "lockfile_path",
    "normalize_resource",
    "parse_feature_ref",
    "parse_label",
    "read_lockfile",
    "read_metadata",
    "resolve_features",
    "resolve_install_order",
]
