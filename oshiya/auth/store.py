"""Registry credentials, stored in a containers ``auth.json`` file.

The file uses the format shared by podman, buildah, skopeo and docker::

    {"auths": {"ghcr.io": {"auth": "<base64 of username:password>"}}}

so oshiya can share it with buildah when it pulls base images. Keys other than the
entry being changed are kept as they are.
"""

import base64
import binascii
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

AUTH_FILE_ENV = "REGISTRY_AUTH_FILE"


class AuthFileError(Exception):
    """The auth file cannot be read or holds malformed data."""


@dataclass(frozen=True)
class Credentials:
    username: str
    password: str

    def __repr__(self) -> str:  # never show the password in logs or tracebacks
        return f"Credentials(username={self.username!r}, password='***')"

    def encode(self) -> str:
        return base64.b64encode(f"{self.username}:{self.password}".encode()).decode()


def default_auth_file() -> Path:
    """``$REGISTRY_AUTH_FILE`` if set, else ``~/.config/containers/auth.json``."""
    env = os.environ.get(AUTH_FILE_ENV)
    return Path(env) if env else Path.home() / ".config" / "containers" / "auth.json"


def normalize_registry(registry: str) -> str:
    """Turn user input such as ``https://GHCR.io/`` into the host key ``ghcr.io``."""
    host = registry.strip().lower().removeprefix("https://").removeprefix("http://").rstrip("/")
    if not host or "/" in host:
        raise ValueError(f"invalid registry {registry!r}; expected a host name such as ghcr.io")
    return host


def load_credentials(registry: str, auth_file: Path) -> Credentials | None:
    """Return the stored credentials for ``registry``, or None if there are none."""
    entry = _read(auth_file).get("auths", {}).get(registry)
    if not isinstance(entry, dict) or not entry.get("auth"):
        return None
    try:
        username, sep, password = (
            base64.b64decode(entry["auth"], validate=True).decode().partition(":")
        )
    except (binascii.Error, UnicodeDecodeError, TypeError) as error:
        raise AuthFileError(f"{auth_file}: auths.{registry}.auth is not valid base64") from error
    if not sep:
        raise AuthFileError(f"{auth_file}: auths.{registry}.auth is not username:password")
    return Credentials(username, password)


def store_credentials(registry: str, credentials: Credentials, auth_file: Path) -> None:
    data = _read(auth_file)
    data.setdefault("auths", {})[registry] = {"auth": credentials.encode()}
    _write(auth_file, data)


def remove_credentials(registry: str, auth_file: Path) -> bool:
    """Forget ``registry``'s credentials; return False if there were none."""
    data = _read(auth_file)
    if registry not in data.get("auths", {}):
        return False
    del data["auths"][registry]
    _write(auth_file, data)
    return True


def _read(auth_file: Path) -> dict[str, Any]:
    if not auth_file.exists():
        return {}
    try:
        data = json.loads(auth_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise AuthFileError(f"{auth_file}: cannot read auth file: {error}") from error
    if not isinstance(data, dict) or not isinstance(data.get("auths", {}), dict):
        raise AuthFileError(f"{auth_file}: expected a JSON object with an 'auths' object")
    return data


def _write(auth_file: Path, data: dict[str, Any]) -> None:
    """Replace the file atomically, readable by the owner only (it holds passwords)."""
    auth_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=auth_file.parent, prefix=f".{auth_file.name}.")  # mode 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent="\t")
            stream.write("\n")
        Path(tmp).replace(auth_file)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
