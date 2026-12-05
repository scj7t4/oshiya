"""Resolve stage: fetch feature artifacts and compute options, env and install order."""

from oshiya.resolve.fetch import FeatureFetchError, FetchedFeature, collect_features, fetch_feature
from oshiya.resolve.oci import RegistryClient, RegistryError
from oshiya.resolve.refs import (
    FeatureRef,
    FeatureRefError,
    LocalFeatureRef,
    OciFeatureRef,
    parse_feature_ref,
)

__all__ = [
    "FeatureFetchError",
    "FeatureRef",
    "FeatureRefError",
    "FetchedFeature",
    "LocalFeatureRef",
    "OciFeatureRef",
    "RegistryClient",
    "RegistryError",
    "collect_features",
    "fetch_feature",
    "parse_feature_ref",
]
