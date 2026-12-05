"""Read a lockfile (``oshiya-lock.json``); see ``oshiya.lock`` for how it is written.

Resolving with a lockfile pulls each locked feature by the manifest digest recorded
in ``resolved`` instead of by the tag in the key, so the result no longer moves when
a tag is republished. Keys and ``dependsOn`` entries are lower-cased on reading, like
the feature refs they are matched against.

``integrity`` is not checked against the downloaded bytes: the feature is pulled by
the digest in ``resolved``, and a disagreement between the two is only warned about.
"""

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

LOCKFILE_NAME = "oshiya-lock.json"

_RESOLVED_RE = re.compile(r"^(?P<resource>[^@\s]+)@(?P<digest>sha256:[a-f0-9]{64})$")

logger = logging.getLogger(__name__)


class LockfileError(ValueError):
    """A lockfile that cannot be read or does not fit the config; the message names it."""


@dataclass(frozen=True)
class LockedFeature:
    resource: str  # registry/repository, without tag or digest
    digest: str  # the manifest digest, sha256:<hex>
    version: str | None = None
    depends_on: tuple[str, ...] = ()


@dataclass(frozen=True)
class Lockfile:
    path: Path
    features: dict[str, LockedFeature]  # keyed by the lower-cased feature id


def lockfile_path(config_path: Path) -> Path:
    """Where the lockfile for ``config_path`` goes: in the same folder."""
    return config_path.with_name(LOCKFILE_NAME)


def read_lockfile(path: Path) -> Lockfile:
    """Parse the lockfile at ``path``. Raises ``LockfileError`` naming the file and entry."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise LockfileError(f"lockfile {path}: cannot read: {error}") from error
    entries = raw.get("features") if isinstance(raw, dict) else None
    if not isinstance(entries, dict):
        raise LockfileError(f"lockfile {path}: expected an object with a 'features' object")

    features: dict[str, LockedFeature] = {}
    for key, entry in entries.items():
        where = f"lockfile {path}: entry {key!r}"
        if not isinstance(entry, dict) or not isinstance(entry.get("resolved"), str):
            raise LockfileError(f"{where}: expected an object with a 'resolved' string")
        match = _RESOLVED_RE.match(entry["resolved"].lower())
        if not match:
            raise LockfileError(
                f"{where}: 'resolved' must look like registry/repo@sha256:<64 hex>, "
                f"got {entry['resolved']!r}"
            )
        integrity = entry.get("integrity")
        if integrity is not None and integrity != match["digest"]:
            logger.warning(
                "%s: 'integrity' (%s) differs from the digest in 'resolved'; "
                "the feature is pulled by 'resolved' and 'integrity' is not checked",
                where,
                integrity,
            )
        depends_on = entry.get("dependsOn", [])
        if not isinstance(depends_on, list) or not all(isinstance(d, str) for d in depends_on):
            raise LockfileError(f"{where}: 'dependsOn' must be a list of strings")
        version = entry.get("version")
        if key.lower() in features:
            other = next(k for k in entries if k != key and k.lower() == key.lower())
            raise LockfileError(
                f"lockfile {path}: entries {other!r} and {key!r} differ only in case; "
                "keys are matched case-insensitively, so keep one"
            )
        features[key.lower()] = LockedFeature(
            resource=match["resource"],
            digest=match["digest"],
            version=version if isinstance(version, str) else None,
            depends_on=tuple(d.lower() for d in depends_on),
        )
    return Lockfile(path, features)
