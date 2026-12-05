import json
import stat
from pathlib import Path

import pytest

from oshiya.auth import (
    AuthFileError,
    Credentials,
    default_auth_file,
    load_credentials,
    normalize_registry,
    remove_credentials,
    store_credentials,
)

CREDS = Credentials("octocat", "s3cret:with:colons")


def test_store_credentials_round_trips_through_private_file(tmp_path: Path) -> None:
    """
    Preconditions:
    - An auth file path whose parent directory does not exist yet.
    Steps:
    1. Store credentials whose password contains colons for ghcr.io.
    2. Load the credentials for ghcr.io back.
    Post Conditions:
    - The loaded credentials equal the stored ones.
    - The file holds a base64 "auth" entry under auths.ghcr.io, readable and
      writable by the owner only.
    """
    # Arrange
    auth_file = tmp_path / "containers" / "auth.json"

    # Act
    store_credentials("ghcr.io", CREDS, auth_file)
    loaded = load_credentials("ghcr.io", auth_file)

    # Assert
    assert loaded == CREDS
    assert json.loads(auth_file.read_text()) == {"auths": {"ghcr.io": {"auth": CREDS.encode()}}}
    assert stat.S_IMODE(auth_file.stat().st_mode) == 0o600


def test_store_credentials_keeps_other_entries_and_keys(tmp_path: Path) -> None:
    """
    Preconditions:
    - An auth file with an entry for another registry, an old entry for ghcr.io,
      and a non-auths key (credHelpers), as other tools may write.
    Steps:
    1. Store new credentials for ghcr.io.
    Post Conditions:
    - The ghcr.io entry is replaced; the other registry and credHelpers are unchanged.
    - No temporary files are left next to the auth file.
    """
    # Arrange
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(
        json.dumps(
            {
                "auths": {"quay.io": {"auth": "eDp5"}, "ghcr.io": {"auth": "b2xkOm9sZA=="}},
                "credHelpers": {"gcr.io": "gcloud"},
            }
        )
    )

    # Act
    store_credentials("ghcr.io", CREDS, auth_file)

    # Assert
    assert json.loads(auth_file.read_text()) == {
        "auths": {"quay.io": {"auth": "eDp5"}, "ghcr.io": {"auth": CREDS.encode()}},
        "credHelpers": {"gcr.io": "gcloud"},
    }
    assert [p.name for p in tmp_path.iterdir()] == ["auth.json"]


def test_remove_credentials_deletes_only_that_registry(tmp_path: Path) -> None:
    """
    Preconditions:
    - An auth file with credentials for ghcr.io and quay.io.
    Steps:
    1. Remove the credentials for ghcr.io.
    Post Conditions:
    - remove_credentials returns True.
    - ghcr.io has no credentials; quay.io's are kept.
    """
    # Arrange
    auth_file = tmp_path / "auth.json"
    store_credentials("ghcr.io", CREDS, auth_file)
    store_credentials("quay.io", CREDS, auth_file)

    # Act
    removed = remove_credentials("ghcr.io", auth_file)

    # Assert
    assert removed is True
    assert load_credentials("ghcr.io", auth_file) is None
    assert load_credentials("quay.io", auth_file) == CREDS


def test_remove_credentials_reports_missing_entry_without_creating_file(tmp_path: Path) -> None:
    """
    Preconditions:
    - The auth file does not exist.
    Steps:
    1. Remove the credentials for ghcr.io.
    Post Conditions:
    - remove_credentials returns False, and the auth file is still absent.
    """
    # Arrange
    auth_file = tmp_path / "auth.json"

    # Act
    removed = remove_credentials("ghcr.io", auth_file)

    # Assert
    assert removed is False
    assert not auth_file.exists()


@pytest.mark.parametrize(
    "content",
    [None, '{"auths": {}}', '{"auths": {"ghcr.io": {}}}', '{"auths": {"ghcr.io": {"auth": ""}}}'],
)
def test_load_credentials_returns_none_without_entry(tmp_path: Path, content: str | None) -> None:
    """
    Preconditions:
    - The auth file is missing, has no ghcr.io entry, or has a ghcr.io entry with
      no or empty "auth" value.
    Steps:
    1. Load the credentials for ghcr.io.
    Post Conditions:
    - None is returned.
    """
    # Arrange
    auth_file = tmp_path / "auth.json"
    if content is not None:
        auth_file.write_text(content)

    # Act
    loaded = load_credentials("ghcr.io", auth_file)

    # Assert
    assert loaded is None


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not json", "cannot read auth file"),
        ("[]", "expected a JSON object"),
        ('{"auths": []}', "expected a JSON object"),
        ('{"auths": {"ghcr.io": {"auth": "!!notbase64"}}}', "not valid base64"),
        ('{"auths": {"ghcr.io": {"auth": "bm9jb2xvbg=="}}}', "not username:password"),
    ],
)
def test_load_credentials_rejects_malformed_file(
    tmp_path: Path, content: str, message: str
) -> None:
    """
    Preconditions:
    - An auth file that is not JSON, has the wrong shape, or holds an "auth" value
      that is not base64 of username:password.
    Steps:
    1. Load the credentials for ghcr.io.
    Post Conditions:
    - AuthFileError is raised, naming the file and the problem.
    """
    # Arrange
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(content)

    # Act / Assert
    with pytest.raises(AuthFileError, match=message) as excinfo:
        load_credentials("ghcr.io", auth_file)
    assert str(auth_file) in str(excinfo.value)


def test_default_auth_file_honors_registry_auth_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    Preconditions:
    - REGISTRY_AUTH_FILE is set to a path.
    Steps:
    1. Get the default auth file.
    Post Conditions:
    - The path from REGISTRY_AUTH_FILE is returned.
    """
    # Arrange
    monkeypatch.setenv("REGISTRY_AUTH_FILE", str(tmp_path / "custom.json"))

    # Act
    path = default_auth_file()

    # Assert
    assert path == tmp_path / "custom.json"


def test_default_auth_file_falls_back_to_containers_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    Preconditions:
    - REGISTRY_AUTH_FILE is unset and HOME points at a temporary directory.
    Steps:
    1. Get the default auth file.
    Post Conditions:
    - ~/.config/containers/auth.json under that home is returned.
    """
    # Arrange
    monkeypatch.delenv("REGISTRY_AUTH_FILE", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))

    # Act
    path = default_auth_file()

    # Assert
    assert path == tmp_path / ".config" / "containers" / "auth.json"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ghcr.io", "ghcr.io"),
        ("  GHCR.io ", "ghcr.io"),
        ("https://ghcr.io/", "ghcr.io"),
        ("http://localhost:5000", "localhost:5000"),
    ],
)
def test_normalize_registry_returns_lower_case_host(raw: str, expected: str) -> None:
    """
    Preconditions:
    - A registry as a user might type it: mixed case, padded, or with a scheme
      and trailing slash.
    Steps:
    1. Normalize it with normalize_registry.
    Post Conditions:
    - The bare lower-case host (with any port) is returned.
    """
    # Arrange: handled by parametrize

    # Act
    host = normalize_registry(raw)

    # Assert
    assert host == expected


@pytest.mark.parametrize("raw", ["", "https://", "ghcr.io/owner/repo"])
def test_normalize_registry_rejects_non_host(raw: str) -> None:
    """
    Preconditions:
    - A registry value that is empty or includes a repository path.
    Steps:
    1. Normalize it with normalize_registry.
    Post Conditions:
    - ValueError is raised, naming the value.
    """
    # Arrange: handled by parametrize

    # Act / Assert
    with pytest.raises(ValueError, match="invalid registry"):
        normalize_registry(raw)


def test_credentials_repr_hides_password() -> None:
    """
    Preconditions:
    - Credentials with a known password.
    Steps:
    1. Take the repr of the credentials.
    Post Conditions:
    - The repr shows the username but not the password.
    """
    # Arrange
    credentials = Credentials("octocat", "hunter2")

    # Act
    text = repr(credentials)

    # Assert
    assert "octocat" in text
    assert "hunter2" not in text
