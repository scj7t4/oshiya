"""Lockfiles: ``oshiya-lock.json``, in the format of the devcontainer CLI's lockfile.

The file records, for each OCI feature (including the ones pulled in by
``dependsOn``), what the key resolved to when it was generated::

    {
      "features": {
        "ghcr.io/devcontainers/features/node:1": {
          "version": "1.6.1",
          "resolved": "ghcr.io/devcontainers/features/node@sha256:<manifest digest>",
          "integrity": "sha256:<manifest digest>",
          "dependsOn": ["ghcr.io/devcontainers/features/common-utils:2"]
        }
      }
    }

Keys and ``dependsOn`` entries are the feature ids as written, lower-cased.
``version`` and ``dependsOn`` are left out when the feature has none.
Local features are not locked. Reading is in
``oshiya.resolve.lockfile``.
"""

import json
from pathlib import Path
from typing import Any

from oshiya.resolve import OciFeatureRef, Resolution


def build_lockfile(resolution: Resolution) -> dict[str, Any]:
    """The lockfile content for a resolution: one entry for every OCI key it reached.

    The manifest digest is the one of the manifest whose layer was pulled, so version,
    dependsOn and digest always describe the same artifact.
    """
    entries: dict[str, dict[str, Any]] = {}
    for key, resolved in resolution.keys.items():
        ref = resolved.fetched.ref
        manifest_digest = resolved.fetched.manifest_digest
        if not isinstance(ref, OciFeatureRef) or manifest_digest is None:
            continue  # local features are not locked
        entry: dict[str, Any] = {}
        if resolved.metadata.version:
            entry["version"] = resolved.metadata.version
        entry["resolved"] = f"{ref.resource}@{manifest_digest}"
        entry["integrity"] = manifest_digest
        if resolved.metadata.depends_on:
            entry["dependsOn"] = [dep.lower() for dep in resolved.metadata.depends_on]
        entries[key] = entry
    return {"features": dict(sorted(entries.items()))}


def write_lockfile(path: Path, lockfile: dict[str, Any]) -> None:
    path.write_text(json.dumps(lockfile, indent=2) + "\n", encoding="utf-8")
