import hashlib
import io
import json
import tarfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from oshiya.resolve import RegistryClient

LAYER_MEDIA_TYPE = "application/vnd.devcontainers.layer.v1+tar"


@dataclass
class FakeRegistry:
    """Stands in for ``oras.provider.Registry``: serves canned manifests and blobs.

    ``error`` is raised by every call when set. ``calls`` records each call.
    """

    insecure: bool = False
    session: Any = None
    auth: Any = None
    manifests: dict[str, Any] = field(default_factory=dict)  # target -> manifest
    blobs: dict[str, bytes] = field(default_factory=dict)  # digest -> content
    error: Exception | None = None
    calls: list[tuple[str, ...]] = field(default_factory=list)
    prefix: str = "https"

    def do_request(self, url: str, method: str, headers: dict[str, str] | None = None) -> Any:
        """Serve the raw manifest bytes for the manifest ``url`` (404 when unknown).

        Recorded in ``calls`` as ("get_manifest", target, accept) with the target as
        registry/repository:tag or registry/repository@digest.
        """
        assert method == "GET"
        repository_url, _, reference = url.removeprefix(f"{self.prefix}://").partition(
            "/manifests/"
        )
        registry_and_repo = repository_url.replace("/v2/", "/", 1)
        separator = "@" if reference.startswith("sha256:") else ":"
        target = f"{registry_and_repo}{separator}{reference}"
        self.calls.append(("get_manifest", target, (headers or {}).get("Accept", "")))
        if self.error:
            raise self.error
        if target in self.manifests:
            body = json.dumps(self.manifests[target], sort_keys=True).encode()
            return SimpleNamespace(status_code=200, reason="OK", content=body)
        return SimpleNamespace(status_code=404, reason="Not Found", content=b"")

    def download_blob(self, target: str, digest: str, outfile: str) -> str:
        self.calls.append(("download_blob", target, digest))
        if self.error:
            raise self.error
        Path(outfile).write_bytes(self.blobs[digest])
        return outfile

    def serve_feature(self, target: str, blob: bytes) -> str:
        """Serve a manifest for ``target`` whose feature layer is ``blob``; return its digest."""
        digest = f"sha256:{hashlib.sha256(blob).hexdigest()}"
        self.manifests[target] = {
            "schemaVersion": 2,
            "layers": [{"mediaType": LAYER_MEDIA_TYPE, "digest": digest, "size": len(blob)}],
        }
        self.blobs[digest] = blob
        return digest

    def pin(self, target: str) -> str:
        """Also serve ``target``'s manifest by digest; return the manifest digest."""
        body = json.dumps(self.manifests[target], sort_keys=True).encode()
        digest = f"sha256:{hashlib.sha256(body).hexdigest()}"
        self.manifests[f"{target.rpartition(':')[0]}@{digest}"] = self.manifests[target]
        return digest


@pytest.fixture
def registry_type() -> type[FakeRegistry]:
    """The FakeRegistry class, for tests that build their own (conftest is not importable)."""
    return FakeRegistry


@pytest.fixture
def registry() -> FakeRegistry:
    return FakeRegistry()


@pytest.fixture
def auth_file(tmp_path: Path) -> Path:
    """Path for an auth file in tmp_path (not created), so tests never read the real one."""
    return tmp_path / "auth.json"


@pytest.fixture
def client(registry: FakeRegistry, auth_file: Path) -> RegistryClient:
    """A RegistryClient backed by the fake registry for every host, using auth_file."""

    def factory(insecure: bool) -> FakeRegistry:
        registry.insecure = insecure
        return registry

    return RegistryClient(registry_factory=factory, auth_file=auth_file)


def _make_tar(files: Mapping[str, bytes]) -> bytes:
    """Build an in-memory tar archive with the given member names and contents."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


@pytest.fixture
def make_tar() -> Callable[[Mapping[str, bytes]], bytes]:
    return _make_tar


@pytest.fixture
def feature_tar() -> bytes:
    """A minimal valid feature layer."""
    return _make_tar(
        {
            "devcontainer-feature.json": json.dumps({"id": "feat"}).encode(),
            "install.sh": b"#!/bin/sh\necho hi\n",
        }
    )
