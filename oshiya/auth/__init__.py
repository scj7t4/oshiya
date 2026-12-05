"""Registry authentication: stored credentials and login checks."""

from oshiya.auth.store import (
    AuthFileError,
    Credentials,
    default_auth_file,
    load_credentials,
    normalize_registry,
    remove_credentials,
    store_credentials,
)
from oshiya.auth.verify import LoginError, registry_scheme, verify_credentials

__all__ = [
    "AuthFileError",
    "Credentials",
    "LoginError",
    "default_auth_file",
    "load_credentials",
    "normalize_registry",
    "registry_scheme",
    "remove_credentials",
    "store_credentials",
    "verify_credentials",
]
