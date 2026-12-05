from pathlib import Path

import pytest

from oshiya.resolve import (
    FeatureRefError,
    LocalFeatureRef,
    OciFeatureRef,
    normalize_resource,
    parse_feature_ref,
)

DIGEST = "sha256:" + "a" * 64


@pytest.mark.parametrize(
    ("raw", "registry", "repository", "reference"),
    [
        ("ghcr.io/devcontainers/features/node:1", "ghcr.io", "devcontainers/features/node", "1"),
        ("ghcr.io/devcontainers/features/node", "ghcr.io", "devcontainers/features/node", "latest"),
        (f"ghcr.io/owner/repo/feat@{DIGEST}", "ghcr.io", "owner/repo/feat", DIGEST),
        ("localhost:5000/owner/feat:1.2.3", "localhost:5000", "owner/feat", "1.2.3"),
        ("localhost:5000/owner/feat", "localhost:5000", "owner/feat", "latest"),
        ("GHCR.io/Owner/Repo/Feat:V1", "ghcr.io", "owner/repo/feat", "v1"),
    ],
)
def test_parse_feature_ref_parses_oci_reference(
    raw: str, registry: str, repository: str, reference: str
) -> None:
    """
    Preconditions:
    - A features key that is an OCI reference, with a tag, a digest or neither,
      possibly with a registry port or upper-case letters.
    Steps:
    1. Parse the key with parse_feature_ref.
    Post Conditions:
    - The result is an OciFeatureRef with the lower-cased registry, repository and
      reference (tag "latest" when none is given), and keeps the raw key.
    """
    # Arrange: handled by parametrize

    # Act
    ref = parse_feature_ref(raw, Path("/config"))

    # Assert
    assert ref == OciFeatureRef(
        raw=raw, registry=registry, repository=repository, reference=reference
    )


def test_oci_feature_ref_id_is_last_path_segment() -> None:
    """
    Preconditions:
    - An OCI features key whose repository has several segments.
    Steps:
    1. Parse the key with parse_feature_ref.
    Post Conditions:
    - The ref's id is the last repository segment.
    """
    # Arrange
    raw = "ghcr.io/devcontainers/features/node:1"

    # Act
    ref = parse_feature_ref(raw, Path("/config"))

    # Assert
    assert ref.id == "node"


@pytest.mark.parametrize("raw", ["./my-feature", "../shared/my-feature"])
def test_parse_feature_ref_resolves_local_path_against_config_dir(raw: str, tmp_path: Path) -> None:
    """
    Preconditions:
    - A features key that is a relative path starting with ./ or ../.
    - A config directory inside the pytest temporary directory.
    Steps:
    1. Parse the key with parse_feature_ref.
    Post Conditions:
    - The result is a LocalFeatureRef whose path is the key resolved against the
      config directory, and whose id is the folder name.
    """
    # Arrange
    config_dir = tmp_path / ".devcontainer"

    # Act
    ref = parse_feature_ref(raw, config_dir)

    # Assert
    assert ref == LocalFeatureRef(raw=raw, path=(config_dir / raw).resolve())
    assert ref.id == "my-feature"


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("https://example.com/feature.tgz", "tarball URL features are not supported"),
        ("/abs/path/feature", "absolute paths are not allowed"),
        ("node", "expected an OCI reference"),
        ("ghcr.io/feat:1", "expected an OCI reference"),
        ("ghcr.io/owner/feat@1.0", "invalid digest"),
        ("ghcr.io/owner/feat:bad!tag", "invalid tag"),
        ("ghcr.io/owner//feat", "invalid repository path"),
        ("bad_host/owner/feat", "invalid registry"),
    ],
)
def test_parse_feature_ref_rejects_unsupported_or_malformed_key(raw: str, message: str) -> None:
    """
    Preconditions:
    - A features key that is unsupported (tarball URL, absolute path) or not a
      valid OCI reference.
    Steps:
    1. Parse the key with parse_feature_ref.
    Post Conditions:
    - FeatureRefError is raised, naming the key and the reason.
    """
    # Arrange: handled by parametrize

    # Act / Assert
    with pytest.raises(FeatureRefError, match=message) as excinfo:
        parse_feature_ref(raw, Path("/config"))
    assert repr(raw) in str(excinfo.value)


def test_normalize_resource_strips_tag_and_lowercases() -> None:
    """
    Preconditions:
    - An OCI key with a tag and upper-case letters, and a local key.
    Steps:
    1. Normalize both.
    Post Conditions:
    - The OCI one has no tag; the local one is an absolute path.
    """
    # Arrange
    config_dir = Path("/config")

    # Act
    oci = normalize_resource("GHCR.io/O/Feat:2", config_dir)
    local = normalize_resource("./feat", config_dir)

    # Assert
    assert oci == "ghcr.io/o/feat"
    assert local == "/config/feat"
