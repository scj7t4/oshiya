import json
from pathlib import Path

import pytest

from oshiya.parse import DevContainerConfig
from oshiya.resolve import (
    FeatureFetchError,
    FeatureRefError,
    collect_features,
    fetch_feature,
    parse_feature_ref,
)

TARGET = "ghcr.io/owner/repo/feat:1"
REF = parse_feature_ref(TARGET, Path("/config"))


def test_fetch_feature_extracts_oci_layer(registry, client, feature_tar, tmp_path: Path) -> None:
    """
    Preconditions:
    - The fake registry serves a manifest and a valid feature layer for the ref.
    Steps:
    1. Fetch the feature with fetch_feature into a work directory.
    Post Conditions:
    - The feature directory is inside the work directory and holds the extracted
      devcontainer-feature.json and install.sh.
    - The result records the layer digest; no downloaded archive is left behind.
    """
    # Arrange
    digest = registry.serve_feature(TARGET, feature_tar)

    # Act
    fetched = fetch_feature(REF, tmp_path, client)

    # Assert
    assert fetched.path.parent == tmp_path
    assert sorted(p.name for p in fetched.path.iterdir()) == [
        "devcontainer-feature.json",
        "install.sh",
    ]
    assert fetched.digest == digest
    assert fetched.ref == REF
    assert list(tmp_path.iterdir()) == [fetched.path]


def test_fetch_feature_replaces_previous_extraction(
    registry, client, feature_tar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - The fake registry serves a valid feature layer for the ref.
    - The feature was fetched once, and a stray file was then added to its directory.
    Steps:
    1. Fetch the same feature again into the same work directory.
    Post Conditions:
    - The stray file is gone; only the layer's files remain.
    """
    # Arrange
    registry.serve_feature(TARGET, feature_tar)
    first = fetch_feature(REF, tmp_path, client)
    (first.path / "stale.txt").write_text("old")

    # Act
    second = fetch_feature(REF, tmp_path, client)

    # Assert
    assert second.path == first.path
    assert not (second.path / "stale.txt").exists()


@pytest.mark.parametrize(
    ("layer_change", "message"),
    [
        ({"mediaType": "application/vnd.oci.image.layer.v1.tar"}, "has no .* layer"),
        ({"size": 1}, "manifest says 1"),
        ({"digest": "sha256:" + "0" * 64}, "layer digest is"),
        ({"digest": "sha512:abc"}, "unsupported digest algorithm"),
        ({"size": None}, "lacks digest or size"),
    ],
)
def test_fetch_feature_rejects_bad_manifest_or_layer(
    registry, client, feature_tar, tmp_path: Path, layer_change: dict, message: str
) -> None:
    """
    Preconditions:
    - The fake registry serves a feature whose manifest layer entry has been altered:
      wrong media type, wrong size, wrong or unsupported digest, or a missing size.
    - The blob is still served under the altered digest.
    Steps:
    1. Fetch the feature with fetch_feature.
    Post Conditions:
    - FeatureFetchError is raised, naming the feature ref and the problem.
    """
    # Arrange
    registry.serve_feature(TARGET, feature_tar)
    layer = registry.manifests[TARGET]["layers"][0]
    layer.update(layer_change)
    registry.blobs[str(layer["digest"])] = feature_tar

    # Act / Assert
    with pytest.raises(FeatureFetchError, match=message) as excinfo:
        fetch_feature(REF, tmp_path, client)
    assert repr(TARGET) in str(excinfo.value)


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({"../escape.sh": b"x", "devcontainer-feature.json": b"{}"}, "cannot extract layer"),
        ({"install.sh": b"x"}, "no devcontainer-feature.json"),
    ],
)
def test_fetch_feature_rejects_unsafe_or_incomplete_layer(
    registry, client, make_tar, tmp_path: Path, files: dict[str, bytes], message: str
) -> None:
    """
    Preconditions:
    - The fake registry serves a feature layer that is unsafe to extract (a member
      escaping the target directory) or lacks
      devcontainer-feature.json.
    - The work directory is a subdirectory of tmp_path.
    Steps:
    1. Fetch the feature with fetch_feature into the work directory.
    Post Conditions:
    - FeatureFetchError is raised, naming the problem.
    - Nothing was written outside the work directory.
    """
    # Arrange
    registry.serve_feature(TARGET, make_tar(files))
    work_dir = tmp_path / "work"

    # Act / Assert
    with pytest.raises(FeatureFetchError, match=message):
        fetch_feature(REF, work_dir, client)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["work"]


def test_fetch_feature_keeps_absolute_member_inside_feature_dir(
    registry, client, make_tar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - The fake registry serves a feature layer with a member at an absolute path
      under tmp_path, outside the work directory.
    Steps:
    1. Fetch the feature with fetch_feature into a work directory.
    Post Conditions:
    - The member is extracted under the feature directory with its leading slash
      stripped, not at the absolute path.
    """
    # Arrange
    outside = tmp_path / "outside" / "evil"
    registry.serve_feature(
        TARGET, make_tar({"devcontainer-feature.json": b"{}", str(outside): b"x"})
    )

    # Act
    fetched = fetch_feature(REF, tmp_path / "work", client)

    # Assert
    assert (fetched.path / str(outside).lstrip("/")).is_file()
    assert not outside.exists()


def test_fetch_feature_uses_local_feature_in_place(client, tmp_path: Path) -> None:
    """
    Preconditions:
    - A local feature folder with devcontainer-feature.json exists next to the config.
    - A ref to it has been parsed with a ./ path.
    Steps:
    1. Fetch the feature with fetch_feature.
    Post Conditions:
    - The result points at the original folder, with no digest, and the registry
      was not used.
    """
    # Arrange
    feature_dir = tmp_path / "my-feature"
    feature_dir.mkdir()
    (feature_dir / "devcontainer-feature.json").write_text(json.dumps({"id": "my-feature"}))
    ref = parse_feature_ref("./my-feature", tmp_path)

    # Act
    fetched = fetch_feature(ref, tmp_path / "work", client)

    # Assert
    assert fetched.path == feature_dir
    assert fetched.digest is None
    assert client._registries == {}


@pytest.mark.parametrize(
    ("create", "message"),
    [
        (lambda path: None, "is not a directory"),
        (lambda path: path.mkdir(), "no devcontainer-feature.json"),
    ],
)
def test_fetch_feature_rejects_missing_or_invalid_local_feature(
    client, tmp_path: Path, create, message: str
) -> None:
    """
    Preconditions:
    - A ./ local feature path that either does not exist or is a folder without
      devcontainer-feature.json.
    Steps:
    1. Fetch the feature with fetch_feature.
    Post Conditions:
    - FeatureFetchError is raised, naming the feature ref and the problem.
    """
    # Arrange
    create(tmp_path / "my-feature")
    ref = parse_feature_ref("./my-feature", tmp_path)

    # Act / Assert
    with pytest.raises(FeatureFetchError, match=message) as excinfo:
        fetch_feature(ref, tmp_path / "work", client)
    assert "'./my-feature'" in str(excinfo.value)


def test_collect_features_fetches_every_feature_in_listed_order(
    registry, client, feature_tar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - A config lists an OCI feature, then a local feature.
    - The fake registry serves the OCI feature; the local feature folder exists
      next to the config.
    Steps:
    1. Collect the features with collect_features.
    Post Conditions:
    - One fetched feature is returned per listed key, in the listed order.
    """
    # Arrange
    config_dir = tmp_path / ".devcontainer"
    (config_dir / "local").mkdir(parents=True)
    (config_dir / "local" / "devcontainer-feature.json").write_text("{}")
    registry.serve_feature(TARGET, feature_tar)
    config = DevContainerConfig(image="debian", features={TARGET: {}, "./local": {}})

    # Act
    fetched = collect_features(config, config_dir, tmp_path / "work", client)

    # Assert
    assert [f.ref.raw for f in fetched] == [TARGET, "./local"]


def test_collect_features_rejects_bad_ref_before_fetching(registry, client, tmp_path: Path) -> None:
    """
    Preconditions:
    - A config lists a valid OCI feature followed by a tarball URL feature.
    Steps:
    1. Collect the features with collect_features.
    Post Conditions:
    - FeatureRefError is raised for the tarball URL, and nothing was fetched.
    """
    # Arrange
    config = DevContainerConfig(
        image="debian", features={TARGET: {}, "https://example.com/f.tgz": {}}
    )

    # Act / Assert
    with pytest.raises(FeatureRefError, match="tarball URL"):
        collect_features(config, tmp_path, tmp_path / "work", client)
    assert registry.calls == []
