"""Resolve stage: fetch feature artifacts and compute options, env and install order."""

from oshiya.resolve.fetch import FeatureFetchError, FetchedFeature, collect_features, fetch_feature
from oshiya.resolve.graph import ResolvedFeature, resolve_install_order
from oshiya.resolve.label import LABEL_NAME, MetadataLabelError, build_label, feature_entry
from oshiya.resolve.metadata import (
    FeatureMetadata,
    FeatureMetadataError,
    feature_aliases,
    read_metadata,
)
from oshiya.resolve.oci import RegistryClient, RegistryError
from oshiya.resolve.order import (
    FeatureOrderError,
    OrderNode,
    compute_install_order,
    normalize_resource,
)
from oshiya.resolve.refs import (
    FeatureRef,
    FeatureRefError,
    LocalFeatureRef,
    OciFeatureRef,
    parse_feature_ref,
)

__all__ = [
    "LABEL_NAME",
    "FeatureFetchError",
    "FeatureMetadata",
    "FeatureMetadataError",
    "FeatureOrderError",
    "FeatureRef",
    "FeatureRefError",
    "FetchedFeature",
    "LocalFeatureRef",
    "MetadataLabelError",
    "OciFeatureRef",
    "OrderNode",
    "RegistryClient",
    "RegistryError",
    "ResolvedFeature",
    "build_label",
    "collect_features",
    "compute_install_order",
    "feature_aliases",
    "feature_entry",
    "fetch_feature",
    "normalize_resource",
    "parse_feature_ref",
    "read_metadata",
    "resolve_install_order",
]
