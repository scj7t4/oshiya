"""Resolve stage: fetch feature artifacts and compute options, env and install order."""

from oshiya.resolve.fetch import FeatureFetchError, FetchedFeature, collect_features, fetch_feature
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
    "FeatureFetchError",
    "FeatureOrderError",
    "FeatureRef",
    "FeatureRefError",
    "FetchedFeature",
    "LocalFeatureRef",
    "OciFeatureRef",
    "OrderNode",
    "RegistryClient",
    "RegistryError",
    "collect_features",
    "compute_install_order",
    "fetch_feature",
    "normalize_resource",
    "parse_feature_ref",
]
