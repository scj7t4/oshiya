from pathlib import Path

import oras.auth
import pytest
import requests

from oshiya.resolve import RegistryError, parse_feature_ref

REF = parse_feature_ref("ghcr.io/owner/repo/feat:1", Path("/config"))
MANIFEST_TYPE = "application/vnd.oci.image.manifest.v1+json"
DIGEST = "sha256:" + "a" * 64


def test_fetch_manifest_asks_oras_for_oci_manifest(registry, client) -> None:
    """
    Preconditions:
    - The fake registry serves a manifest for the ref's tag.
    Steps:
    1. Fetch the manifest with RegistryClient.fetch_manifest.
    Post Conditions:
    - The manifest is returned.
    - oras was asked for registry/repository:tag, accepting the OCI manifest type,
      over HTTPS (insecure is False).
    """
    # Arrange
    registry.manifests["ghcr.io/owner/repo/feat:1"] = {"layers": []}

    # Act
    manifest = client.fetch_manifest(REF)

    # Assert
    assert manifest == {"layers": []}
    assert registry.calls == [("get_manifest", "ghcr.io/owner/repo/feat:1", MANIFEST_TYPE)]
    assert registry.insecure is False


def test_fetch_manifest_uses_digest_target_and_http_for_localhost(registry, client) -> None:
    """
    Preconditions:
    - A ref pins a feature by digest on a localhost registry.
    - The fake registry serves a manifest for registry/repository@digest.
    Steps:
    1. Fetch the manifest with RegistryClient.fetch_manifest.
    Post Conditions:
    - oras was asked for the @digest target, over plain HTTP (insecure is True).
    """
    # Arrange
    ref = parse_feature_ref(f"localhost:5000/owner/feat@{DIGEST}", Path("/config"))
    registry.manifests[f"localhost:5000/owner/feat@{DIGEST}"] = {}

    # Act
    client.fetch_manifest(ref)

    # Assert
    assert registry.calls == [
        ("get_manifest", f"localhost:5000/owner/feat@{DIGEST}", MANIFEST_TYPE)
    ]
    assert registry.insecure is True


def test_download_blob_writes_blob_to_outfile(registry, client, tmp_path: Path) -> None:
    """
    Preconditions:
    - The fake registry serves a blob for a digest.
    Steps:
    1. Download the blob with RegistryClient.download_blob into a file in tmp_path.
    Post Conditions:
    - The file holds the blob, and oras was asked for the ref's target and digest.
    """
    # Arrange
    registry.blobs[DIGEST] = b"blob-bytes"
    outfile = tmp_path / "blob"

    # Act
    client.download_blob(REF, DIGEST, outfile)

    # Assert
    assert outfile.read_bytes() == b"blob-bytes"
    assert registry.calls == [("download_blob", "ghcr.io/owner/repo/feat:1", DIGEST)]


@pytest.mark.parametrize(
    "error",
    [
        ValueError("Issue with url: Not Found"),
        requests.HTTPError("404 Client Error"),
        requests.ConnectionError("connection refused"),
        oras.auth.AuthenticationException("denied"),
    ],
)
def test_registry_client_wraps_oras_errors(registry, client, tmp_path: Path, error) -> None:
    """
    Preconditions:
    - The fake registry raises an error oras uses for registry, network or auth
      failures on every call.
    Steps:
    1. Fetch the manifest with RegistryClient.fetch_manifest.
    2. Download a blob with RegistryClient.download_blob.
    Post Conditions:
    - Both raise RegistryError naming the feature ref and including the oras error.
    """
    # Arrange
    registry.error = error

    # Act / Assert
    with pytest.raises(RegistryError, match="cannot fetch manifest") as manifest_error:
        client.fetch_manifest(REF)
    with pytest.raises(RegistryError, match="cannot download blob") as blob_error:
        client.download_blob(REF, DIGEST, tmp_path / "blob")
    for excinfo in (manifest_error, blob_error):
        assert repr(REF.raw) in str(excinfo.value)
        assert str(error) in str(excinfo.value)


def test_fetch_manifest_rejects_non_object_manifest(registry, client) -> None:
    """
    Preconditions:
    - The fake registry returns a JSON list as the manifest.
    Steps:
    1. Fetch the manifest with RegistryClient.fetch_manifest.
    Post Conditions:
    - RegistryError is raised, naming the feature ref.
    """
    # Arrange
    registry.manifests["ghcr.io/owner/repo/feat:1"] = []

    # Act / Assert
    with pytest.raises(RegistryError, match="not a JSON object"):
        client.fetch_manifest(REF)
