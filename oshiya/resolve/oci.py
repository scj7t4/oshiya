"""Pull feature artifacts from OCI registries, through the oras library.

oras handles the registry protocol: anonymous Bearer tokens, credentials from
``~/.docker/config.json`` (including credential helpers) and redirects. This module
only adapts it to ``OciFeatureRef`` and turns its errors into ``RegistryError``s that
name the feature. oras does not verify blob digests; the caller must.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import oras.auth
import oras.provider
import requests

from oshiya.resolve.refs import OciFeatureRef

OCI_MANIFEST_MEDIA_TYPE = "application/vnd.oci.image.manifest.v1+json"

_LOCALHOSTS = ("localhost", "127.0.0.1")
# The errors oras raises for registry and network failures.
_ORAS_ERRORS = (ValueError, requests.RequestException, oras.auth.AuthenticationException)


class RegistryError(Exception):
    """A registry request failed; the message names the feature ref."""


class RegistryClient:
    """Fetch manifests and blobs for OCI feature refs.

    ``registry_factory`` builds an ``oras.provider.Registry`` from its ``insecure``
    flag; tests pass a fake. One registry object is kept per flag, so tokens are reused.
    """

    def __init__(self, registry_factory: Callable[..., Any] = oras.provider.Registry) -> None:
        self._registry_factory = registry_factory
        self._registries: dict[bool, Any] = {}

    def fetch_manifest(self, ref: OciFeatureRef) -> dict[str, Any]:
        try:
            manifest = self._registry(ref).get_manifest(
                _target(ref), allowed_media_type=[OCI_MANIFEST_MEDIA_TYPE]
            )
        except _ORAS_ERRORS as error:
            raise RegistryError(f"feature {ref.raw!r}: cannot fetch manifest: {error}") from error
        if not isinstance(manifest, dict):
            raise RegistryError(f"feature {ref.raw!r}: manifest is not a JSON object")
        return manifest

    def download_blob(self, ref: OciFeatureRef, digest: str, outfile: Path) -> None:
        try:
            self._registry(ref).download_blob(_target(ref), digest, str(outfile))
        except _ORAS_ERRORS as error:
            raise RegistryError(
                f"feature {ref.raw!r}: cannot download blob {digest}: {error}"
            ) from error

    def _registry(self, ref: OciFeatureRef) -> Any:
        # Plain HTTP only for a registry on localhost (e.g. a test registry).
        insecure = ref.registry.split(":", 1)[0] in _LOCALHOSTS
        if insecure not in self._registries:
            self._registries[insecure] = self._registry_factory(insecure=insecure)
        return self._registries[insecure]


def _target(ref: OciFeatureRef) -> str:
    separator = "@" if ref.reference.startswith("sha256:") else ":"
    return f"{ref.registry}/{ref.repository}{separator}{ref.reference}"
