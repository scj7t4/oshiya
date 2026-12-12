"""Pull feature artifacts from OCI registries, through the oras library.

oras handles the registry protocol: Bearer tokens, credentials and redirects. This
module adapts it to ``OciFeatureRef`` and turns its errors into ``RegistryError``s
that name the feature. oras does not verify blob digests; the caller must.

Credentials come from oshiya's auth file (see ``oshiya login``) first, then from
whatever oras finds in ``~/.docker/config.json``.
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import oras.auth
import oras.container
import oras.provider
import requests

from oshiya.auth import AuthFileError, Credentials, default_auth_file, load_credentials
from oshiya.auth.verify import registry_scheme
from oshiya.resolve.refs import OciFeatureRef

OCI_MANIFEST_MEDIA_TYPE = "application/vnd.oci.image.manifest.v1+json"

# The errors oras raises for registry and network failures.
_ORAS_ERRORS = (ValueError, requests.RequestException, oras.auth.AuthenticationException)

# oras reports most auth failures as a plain ValueError, so they are recognized by
# its wording: "Cannot respond to request for authentication." when no token could
# be obtained, or "Issue with <url>: Unauthorized|Forbidden" for a final 401/403.
# If oras changes this wording the hint is just left out; the error still shows.
_AUTH_FAILURE_WORDS = ("request for authentication", ": unauthorized", ": forbidden")


class RegistryError(Exception):
    """A registry request failed; the message names the feature ref."""


@dataclass(frozen=True)
class FetchedManifest:
    content: dict[str, Any]  # the parsed manifest
    digest: str  # sha256:<hex> of the exact bytes ``content`` was parsed from


class _StoredCredentialsAuth(oras.auth.TokenAuth):
    """oras token auth that prefers oshiya's stored credentials for its registry.

    oras calls ``load_configs`` before each manifest request to look up credentials.
    With stored credentials we use them and skip the docker config, so the docker
    config cannot override what ``oshiya login`` saved.
    """

    def __init__(self, credentials: Credentials | None) -> None:
        super().__init__()
        self._stored = credentials
        if credentials:
            self.set_basic_auth(credentials.username, credentials.password)

    def load_configs(self, container: Any, configs: list[str] | None = None) -> None:
        if self._stored is None:
            super().load_configs(container, configs)


class RegistryClient:
    """Fetch manifests and blobs for OCI feature refs.

    Each repository (host plus path) gets its own ``oras.provider.Registry``, so a
    bearer token is never reused for another repository: registries such as GitLab
    scope tokens per repository, and oras caches a single token per auth backend.
    Stored credentials are still looked up per host. ``registry_factory`` builds one
    from its ``insecure`` flag; tests pass a fake.
    """

    def __init__(
        self,
        registry_factory: Callable[..., Any] = oras.provider.Registry,
        auth_file: Path | None = None,
    ) -> None:
        self._registry_factory = registry_factory
        self._auth_file = auth_file or default_auth_file()
        self._registries: dict[str, Any] = {}
        self._logged_in: set[str] = set()  # hosts with credentials in the auth file

    def fetch_manifest(self, ref: OciFeatureRef) -> FetchedManifest:
        """The feature's manifest and the sha256 digest of its exact bytes.

        The raw bytes are requested once and hashed, so the digest always belongs to the
        manifest whose layer is pulled, even if a tag moves meanwhile. A ref pinned by
        digest must match the bytes served.
        """
        registry = self._registry(ref)
        try:
            container = oras.container.Container(_target(ref))
            registry.auth.load_configs(container)
            url = f"{registry.prefix}://{container.manifest_url()}"
            response = registry.do_request(url, "GET", headers={"Accept": OCI_MANIFEST_MEDIA_TYPE})
            if response.status_code != 200:
                raise ValueError(f"Issue with {url}: {response.reason}")
            manifest = json.loads(response.content)
        except _ORAS_ERRORS as error:  # json.JSONDecodeError is a ValueError
            raise RegistryError(
                f"feature {ref.raw!r}: cannot fetch manifest: {error}{self._hint(ref, error)}"
            ) from error
        if not isinstance(manifest, dict):
            raise RegistryError(f"feature {ref.raw!r}: manifest is not a JSON object")
        digest = f"sha256:{hashlib.sha256(response.content).hexdigest()}"
        if ref.reference.startswith("sha256:") and ref.reference != digest:
            raise RegistryError(
                f"feature {ref.raw!r}: manifest digest is {digest}, expected {ref.reference}"
            )
        return FetchedManifest(manifest, digest)

    def download_blob(self, ref: OciFeatureRef, digest: str, outfile: Path) -> None:
        try:
            self._registry(ref).download_blob(_target(ref), digest, str(outfile))
        except _ORAS_ERRORS as error:
            raise RegistryError(
                f"feature {ref.raw!r}: cannot download blob {digest}: {error}"
                f"{self._hint(ref, error)}"
            ) from error

    def _hint(self, ref: OciFeatureRef, error: Exception) -> str:
        """A next step for the user when ``error`` looks like an auth failure, else ""."""
        if not _is_auth_failure(error):
            return ""
        if ref.registry in self._logged_in:
            return (
                f" (the saved login for {ref.registry} was rejected: run "
                f"'oshiya login {ref.registry}' to update it, or "
                f"'oshiya logout {ref.registry}' to pull anonymously)"
            )
        return f" (if this feature is private, run 'oshiya login {ref.registry}')"

    def _registry(self, ref: OciFeatureRef) -> Any:
        key = f"{ref.registry}/{ref.repository}"
        if key not in self._registries:
            insecure = registry_scheme(ref.registry) == "http"
            try:
                credentials = load_credentials(ref.registry, self._auth_file)
            except AuthFileError as error:
                raise RegistryError(f"feature {ref.raw!r}: {error}") from error
            if credentials:
                self._logged_in.add(ref.registry)
            registry = self._registry_factory(insecure=insecure)
            auth = _StoredCredentialsAuth(credentials)
            # Wire the backend up the way oras.auth.get_auth_backend does.
            auth.session = registry.session
            auth.prefix = "http" if insecure else "https"
            auth._tls_verify = True
            registry.auth = auth
            self._registries[key] = registry
        return self._registries[key]


def _is_auth_failure(error: Exception) -> bool:
    if isinstance(error, oras.auth.AuthenticationException):
        return True
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return error.response.status_code in (401, 403)
    return isinstance(error, ValueError) and any(
        word in str(error).lower() for word in _AUTH_FAILURE_WORDS
    )


def _target(ref: OciFeatureRef) -> str:
    separator = "@" if ref.reference.startswith("sha256:") else ":"
    return f"{ref.registry}/{ref.repository}{separator}{ref.reference}"
