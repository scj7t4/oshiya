import json
from pathlib import Path

import pytest

from oshiya.resolve import (
    FetchedFeature,
    MetadataLabelError,
    OrderNode,
    ResolvedFeature,
    build_label,
    parse_feature_ref,
)
from oshiya.resolve.metadata import FeatureMetadata


def feature(raw: str, **label_properties) -> ResolvedFeature:
    ref = parse_feature_ref(raw, Path("/config"))
    return ResolvedFeature(
        fetched=FetchedFeature(ref=ref, path=Path("/x")),
        metadata=FeatureMetadata(label_properties=label_properties),
        options={},
        node=OrderNode(resource=ref.resource, version="1"),
    )


def test_build_label_has_one_entry_per_feature_in_given_order() -> None:
    """
    Preconditions:
    - Two features, the first with runtime properties and the second with none.
    - The base image has no label.
    Steps:
    1. Build the label.
    Post Conditions:
    - The value is a JSON array with an entry per feature, in order, each led by
      the ref as the user wrote it, followed by its runtime properties.
    """
    # Arrange
    features = [
        feature("ghcr.io/o/r/a:1", privileged=True, mounts=[{"target": "/t"}]),
        feature("ghcr.io/o/r/b:2"),
    ]

    # Act
    value = build_label(features)

    # Assert
    assert json.loads(value) == [
        {"id": "ghcr.io/o/r/a:1", "privileged": True, "mounts": [{"target": "/t"}]},
        {"id": "ghcr.io/o/r/b:2"},
    ]


@pytest.mark.parametrize(
    "base",
    [
        '[{"remoteUser": "dev"}]',
        '{"remoteUser": "dev"}',
    ],
)
def test_build_label_keeps_base_image_entries_first(base: str) -> None:
    """
    Preconditions:
    - The base image label is an array or a single object with a remoteUser entry.
    - One feature to add.
    Steps:
    1. Build the label with the base label.
    Post Conditions:
    - The base entry comes first and the feature entry follows it.
    """
    # Arrange
    features = [feature("ghcr.io/o/r/a:1", init=True)]

    # Act
    value = build_label(features, base)

    # Assert
    assert json.loads(value) == [
        {"remoteUser": "dev"},
        {"id": "ghcr.io/o/r/a:1", "init": True},
    ]


def test_build_label_is_none_when_there_is_nothing_to_record() -> None:
    """
    Preconditions:
    - No features and no base label (and an empty base label).
    Steps:
    1. Build the label.
    Post Conditions:
    - The result is None, so no label is set.
    """
    # Arrange: nothing to set up

    # Act
    results = [build_label([]), build_label([], ""), build_label([], "[]")]

    # Assert
    assert results == [None, None, None]


@pytest.mark.parametrize("base", ["{not json", "3", '"text"'])
def test_build_label_rejects_unreadable_base_label(base: str) -> None:
    """
    Preconditions:
    - A base image label that is invalid JSON or neither an array nor an object.
    Steps:
    1. Build the label with that base label.
    Post Conditions:
    - MetadataLabelError is raised, naming the label.
    """
    # Arrange
    features = [feature("ghcr.io/o/r/a:1")]

    # Act / Assert
    with pytest.raises(MetadataLabelError, match=r"devcontainer\.metadata"):
        build_label(features, base)
