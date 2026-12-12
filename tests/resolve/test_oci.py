import hashlib
import json
import re
from pathlib import Path

import oras.auth
import oras.container
import pytest
import requests

from oshiya.auth import Credentials, store_credentials
from oshiya.resolve import RegistryClient, RegistryError, parse_feature_ref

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
    assert manifest.content == {"layers": []}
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
    registry.manifests["localhost:5000/owner/feat:1"] = {}
    digest = registry.pin("localhost:5000/owner/feat:1")
    ref = parse_feature_ref(f"localhost:5000/owner/feat@{digest}", Path("/config"))

    # Act
    client.fetch_manifest(ref)

    # Assert
    assert registry.calls == [
        ("get_manifest", f"localhost:5000/owner/feat@{digest}", MANIFEST_TYPE)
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


def _docker_config(home: Path, registry: str, credentials: Credentials) -> None:
    config = home / ".docker" / "config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"auths": {registry: {"auth": credentials.encode()}}}))


def test_registry_client_prefers_stored_credentials_over_docker_config(
    registry, client, auth_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Preconditions:
    - oshiya's auth file holds credentials for ghcr.io.
    - HOME points at a directory whose ~/.docker/config.json holds different
      credentials for ghcr.io.
    Steps:
    1. Fetch a manifest so the client sets up ghcr.io's oras auth.
    2. Have that auth look up credentials the way oras does before a request.
    Post Conditions:
    - The oras auth uses the stored credentials, not the docker config's.
    """
    # Arrange
    stored = Credentials("oshiya-user", "oshiya-pw")
    store_credentials("ghcr.io", stored, auth_file)
    monkeypatch.setenv("HOME", str(tmp_path))
    _docker_config(tmp_path, "ghcr.io", Credentials("docker-user", "docker-pw"))
    registry.manifests["ghcr.io/owner/repo/feat:1"] = {}

    # Act
    client.fetch_manifest(REF)
    registry.auth.load_configs(oras.container.Container("ghcr.io/owner/repo/feat:1"))

    # Assert
    assert registry.auth._basic_auth == stored.encode()


def test_registry_client_falls_back_to_docker_config(
    registry, client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Preconditions:
    - oshiya's auth file does not exist.
    - HOME points at a directory whose ~/.docker/config.json holds credentials
      for ghcr.io.
    Steps:
    1. Fetch a manifest so the client sets up ghcr.io's oras auth.
    2. Have that auth look up credentials the way oras does before a request.
    Post Conditions:
    - The oras auth uses the docker config's credentials.
    """
    # Arrange
    docker = Credentials("docker-user", "docker-pw")
    monkeypatch.setenv("HOME", str(tmp_path))
    _docker_config(tmp_path, "ghcr.io", docker)
    registry.manifests["ghcr.io/owner/repo/feat:1"] = {}

    # Act
    client.fetch_manifest(REF)
    registry.auth.load_configs(oras.container.Container("ghcr.io/owner/repo/feat:1"))

    # Assert
    assert registry.auth._basic_auth == docker.encode()


def test_registry_client_uses_one_oras_registry_per_repository(
    registry_type, auth_file: Path
) -> None:
    """
    Preconditions:
    - A registry factory that builds a new fake registry on every call.
    - oshiya's auth file holds credentials for ghcr.io only.
    - Both fakes serve a manifest for their own host's ref.
    Steps:
    1. Fetch manifests for two refs in different ghcr.io repositories and one on quay.io.
    Post Conditions:
    - Three registries were built, one per repository, so no bearer token is shared.
    - Both ghcr.io registries carry the stored credentials; the quay.io one does not.
    """
    # Arrange
    built: list = []

    def factory(insecure: bool):
        built.append(registry_type(insecure=insecure))
        built[-1].manifests = {
            "ghcr.io/owner/repo/feat:1": {},
            "ghcr.io/owner/repo/other:1": {},
            "quay.io/owner/feat:1": {},
        }
        return built[-1]

    store_credentials("ghcr.io", Credentials("u", "p"), auth_file)
    client = RegistryClient(registry_factory=factory, auth_file=auth_file)
    refs = [
        parse_feature_ref(raw, Path("/config"))
        for raw in (
            "ghcr.io/owner/repo/feat:1",
            "ghcr.io/owner/repo/other:1",
            "quay.io/owner/feat:1",
        )
    ]

    # Act
    for ref in refs:
        client.fetch_manifest(ref)

    # Assert
    assert [len(r.calls) for r in built] == [1, 1, 1]
    assert built[0].auth._basic_auth == Credentials("u", "p").encode()
    assert built[1].auth._basic_auth == Credentials("u", "p").encode()
    assert getattr(built[2].auth, "_basic_auth", None) is None


def test_registry_client_names_feature_when_auth_file_is_malformed(client, auth_file: Path) -> None:
    """
    Preconditions:
    - oshiya's auth file is not valid JSON.
    Steps:
    1. Fetch a manifest with RegistryClient.fetch_manifest.
    Post Conditions:
    - RegistryError is raised, naming the feature ref and the auth file.
    """
    # Arrange
    auth_file.write_text("not json")

    # Act / Assert
    with pytest.raises(RegistryError, match="cannot read auth file") as excinfo:
        client.fetch_manifest(REF)
    assert repr(REF.raw) in str(excinfo.value)


def _http_error(status: int) -> requests.HTTPError:
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(f"{status} Client Error", response=response)


AUTH_FAILURES = [
    ValueError("Cannot respond to request for authentication."),
    ValueError("Issue with https://ghcr.io/v2/owner/repo/feat/manifests/1: Unauthorized"),
    ValueError("Issue with https://ghcr.io/v2/owner/repo/feat/manifests/1: Forbidden"),
    _http_error(401),
    _http_error(403),
    oras.auth.AuthenticationException("denied"),
]


@pytest.mark.parametrize("error", AUTH_FAILURES)
def test_auth_failure_without_saved_login_suggests_login(
    registry, client, tmp_path: Path, error: Exception
) -> None:
    """
    Preconditions:
    - oshiya's auth file has no credentials for ghcr.io.
    - The fake registry fails every call with an error oras uses for an auth
      failure (its wording for a missing token or a final 401/403, an HTTP
      401/403 error, or an AuthenticationException).
    Steps:
    1. Fetch the manifest with RegistryClient.fetch_manifest.
    2. Download a blob with RegistryClient.download_blob.
    Post Conditions:
    - Both raise RegistryError suggesting 'oshiya login ghcr.io' for a private feature.
    """
    # Arrange
    registry.error = error

    # Act / Assert
    for call in (
        lambda: client.fetch_manifest(REF),
        lambda: client.download_blob(REF, DIGEST, tmp_path / "blob"),
    ):
        with pytest.raises(
            RegistryError, match=re.escape("if this feature is private, run 'oshiya login ghcr.io'")
        ):
            call()


@pytest.mark.parametrize("error", AUTH_FAILURES)
def test_auth_failure_with_saved_login_suggests_login_or_logout(
    registry, client, auth_file: Path, error: Exception
) -> None:
    """
    Preconditions:
    - oshiya's auth file holds credentials for ghcr.io.
    - The fake registry fails every call with an error oras uses for an auth failure.
    Steps:
    1. Fetch the manifest with RegistryClient.fetch_manifest.
    Post Conditions:
    - RegistryError is raised, saying the saved login for ghcr.io was rejected
      and naming both 'oshiya login ghcr.io' and 'oshiya logout ghcr.io'.
    """
    # Arrange
    store_credentials("ghcr.io", Credentials("u", "p"), auth_file)
    registry.error = error

    # Act / Assert
    with pytest.raises(
        RegistryError, match=re.escape("saved login for ghcr.io was rejected")
    ) as excinfo:
        client.fetch_manifest(REF)
    assert "'oshiya login ghcr.io'" in str(excinfo.value)
    assert "'oshiya logout ghcr.io'" in str(excinfo.value)


@pytest.mark.parametrize(
    "error",
    [
        ValueError("Issue with https://ghcr.io/v2/owner/repo/feat/manifests/1: Not Found"),
        requests.ConnectionError("connection refused"),
        _http_error(500),
        requests.HTTPError("no response attached"),
    ],
)
def test_other_registry_failures_have_no_login_hint(registry, client, error: Exception) -> None:
    """
    Preconditions:
    - The fake registry fails every call with an error that is not an auth
      failure (not found, connection refused, server error, or an HTTP error with
      no response).
    Steps:
    1. Fetch the manifest with RegistryClient.fetch_manifest.
    Post Conditions:
    - RegistryError is raised with the oras error and no 'oshiya login' hint.
    """
    # Arrange
    registry.error = error

    # Act / Assert
    with pytest.raises(RegistryError) as excinfo:
        client.fetch_manifest(REF)
    assert str(error) in str(excinfo.value)
    assert "oshiya login" not in str(excinfo.value)


def test_fetch_manifest_returns_the_digest_of_the_bytes_served(registry, client) -> None:
    """
    Preconditions:
    - The fake registry serves a manifest for the ref's tag.
    Steps:
    1. Fetch the manifest with RegistryClient.fetch_manifest.
    Post Conditions:
    - The digest is the sha256 of the served bytes, from a single request.
    """
    # Arrange
    manifest = {"layers": []}
    registry.manifests["ghcr.io/owner/repo/feat:1"] = manifest
    body = json.dumps(manifest, sort_keys=True).encode()

    # Act
    fetched = client.fetch_manifest(REF)

    # Assert
    assert fetched.digest == f"sha256:{hashlib.sha256(body).hexdigest()}"
    assert len(registry.calls) == 1


def test_fetch_manifest_rejects_bytes_that_do_not_match_the_pinned_digest(registry, client) -> None:
    """
    Preconditions:
    - A ref is pinned to a digest, but the registry serves other bytes for it.
    Steps:
    1. Fetch the manifest.
    Post Conditions:
    - RegistryError is raised, naming the feature ref and both digests.
    """
    # Arrange
    ref = parse_feature_ref(f"ghcr.io/owner/repo/feat@{DIGEST}", Path("/config"))
    registry.manifests[f"ghcr.io/owner/repo/feat@{DIGEST}"] = {"layers": []}

    # Act / Assert
    with pytest.raises(RegistryError, match=re.escape(DIGEST)):
        client.fetch_manifest(ref)


def test_fetch_manifest_of_a_missing_manifest_names_the_feature(registry, client) -> None:
    """
    Preconditions:
    - The fake registry has no manifest for the ref.
    Steps:
    1. Fetch the manifest.
    Post Conditions:
    - RegistryError is raised, naming the feature ref.
    """
    # Arrange: the registry is empty.

    # Act / Assert
    with pytest.raises(RegistryError, match=re.escape("ghcr.io/owner/repo/feat:1")):
        client.fetch_manifest(REF)
