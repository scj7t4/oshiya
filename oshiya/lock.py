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
Local features are not locked. Oshiya only writes the file for now; nothing reads it back.
"""

import json
from pathlib import Path
from typing import Any

from oshiya.resolve import OciFeatureRef, RegistryClient, Resolution

LOCKFILE_NAME = "oshiya-lock.json"


def lockfile_path(config_path: Path) -> Path:
    """Where the lockfile for ``config_path`` goes: in the same folder."""
    return config_path.with_name(LOCKFILE_NAME)


def build_lockfile(resolution: Resolution, client: RegistryClient) -> dict[str, Any]:
    """The lockfile content for a resolution; asks the registry for each manifest digest."""
    entries: dict[str, dict[str, Any]] = {}
    for feature in resolution.features.values():
        ref = feature.fetched.ref
        if not isinstance(ref, OciFeatureRef) or ref.raw.lower() in entries:
            continue  # local features are not locked
        entry: dict[str, Any] = {}
        if feature.metadata.version:
            entry["version"] = feature.metadata.version
        manifest_digest = client.manifest_digest(ref)
        entry["resolved"] = f"{ref.resource}@{manifest_digest}"
        entry["integrity"] = manifest_digest
        if feature.metadata.depends_on:
            entry["dependsOn"] = [key.lower() for key in feature.metadata.depends_on]
        entries[ref.raw.lower()] = entry
    return {"features": dict(sorted(entries.items()))}


def write_lockfile(path: Path, lockfile: dict[str, Any]) -> None:
    path.write_text(json.dumps(lockfile, indent=2) + "\n", encoding="utf-8")
