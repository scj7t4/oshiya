"""Check registry credentials before saving them, the way ``docker login`` does.

1. GET ``/v2/`` without credentials. 200 means the registry needs no login.
2. A ``Bearer`` challenge: request a token from its realm with the credentials.
3. A ``Basic`` challenge: GET ``/v2/`` again with the credentials.
"""

import re
from typing import Any

import requests

from oshiya.auth.store import Credentials

_TIMEOUT_SECONDS = 30
_CHALLENGE_PARAM_RE = re.compile(r'(\w+)="([^"]*)"')
_LOCALHOSTS = ("localhost", "127.0.0.1")


class LoginError(Exception):
    """The registry rejected the credentials or could not be reached."""


def registry_scheme(registry: str) -> str:
    """Plain HTTP only for a registry on localhost (e.g. a test registry)."""
    return "http" if registry.split(":", 1)[0] in _LOCALHOSTS else "https"


def verify_credentials(registry: str, credentials: Credentials, session: Any | None = None) -> bool:
    """Raise ``LoginError`` unless ``registry`` accepts ``credentials``.

    Returns False when the registry allows anonymous access, so the credentials
    could not be checked; True when they were checked and accepted.
    """
    http: Any = session if session is not None else requests.Session()
    url = f"{registry_scheme(registry)}://{registry}/v2/"
    auth = (credentials.username, credentials.password)
    try:
        response = http.get(url, timeout=_TIMEOUT_SECONDS)
        if response.status_code == 200:
            return False
        if response.status_code != 401:
            raise LoginError(f"{registry}: GET {url} returned HTTP {response.status_code}")

        challenge = response.headers.get("WWW-Authenticate", "")
        scheme = challenge.split(" ", 1)[0].lower()
        if scheme == "bearer":
            params = dict(_CHALLENGE_PARAM_RE.findall(challenge))
            realm = params.pop("realm", None)
            if not realm:
                raise LoginError(f"{registry}: auth challenge has no realm: {challenge}")
            params.pop("scope", None)
            checked = http.get(realm, params=params, auth=auth, timeout=_TIMEOUT_SECONDS)
        elif scheme == "basic":
            checked = http.get(url, auth=auth, timeout=_TIMEOUT_SECONDS)
        else:
            raise LoginError(f"{registry}: unsupported auth challenge {challenge!r}")
    except requests.RequestException as error:
        raise LoginError(f"{registry}: cannot reach registry: {error}") from error

    if checked.status_code in (401, 403):
        raise LoginError(f"{registry}: invalid username or password")
    if checked.status_code != 200:
        raise LoginError(f"{registry}: login check returned HTTP {checked.status_code}")
    return True
