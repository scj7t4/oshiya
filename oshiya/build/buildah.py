"""A thin wrapper over the ``buildah`` CLI, so the rest of the build can be tested with a fake.

Every call is one ``buildah`` process, started with an argument list (never a shell).
Isolation and storage driver come from buildah's own environment variables
(``BUILDAH_ISOLATION``, ``STORAGE_DRIVER``).
"""

import json
import logging
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

type Runner = Callable[..., subprocess.CompletedProcess[str]]


class BuildError(Exception):
    """The image cannot be built; the message names the feature or command."""


class BuildahError(BuildError):
    """A buildah command failed or buildah is not installed."""


class Buildah:
    def __init__(self, executable: str = "buildah", runner: Runner = subprocess.run) -> None:
        self._executable = executable
        self._runner = runner

    def _call(self, *args: str, capture: bool = False, show_stderr: bool = False) -> str:
        command = [self._executable, *args]
        logger.debug("Running %s", command)
        try:
            # Output of long-running commands (``run``) goes straight to the terminal.
            # With ``show_stderr`` only stdout is captured, so progress that buildah writes
            # to stderr (an image pull) stays visible.
            if show_stderr:
                result = self._runner(command, check=True, text=True, stdout=subprocess.PIPE)
            else:
                result = self._runner(command, check=True, text=True, capture_output=capture)
        except FileNotFoundError as error:
            raise BuildahError(f"{self._executable} not found; is buildah installed?") from error
        except subprocess.CalledProcessError as error:
            detail = f": {error.stderr.strip()}" if error.stderr else ""
            raise BuildahError(
                f"buildah {args[0]} failed with exit code {error.returncode}{detail}"
            ) from error
        return result.stdout if capture else ""

    def from_image(self, image: str, authfile: Path | None = None) -> str:
        """Create a working container from ``image``; return its name.

        buildah's pull progress is shown on stderr as it happens.
        """
        auth = ["--authfile", str(authfile)] if authfile else []
        return self._call("from", *auth, image, capture=True, show_stderr=True).strip()

    def copy(self, container: str, source: Path, destination: str) -> None:
        self._call("copy", container, str(source), destination, capture=True)

    def run(
        self, container: str, command: Sequence[str], env: Mapping[str, str], user: str
    ) -> None:
        """Run ``command`` as ``user`` with ``env`` added to the container's environment."""
        flags = [arg for key, value in env.items() for arg in ("--env", f"{key}={value}")]
        self._call("run", "--user", user, *flags, container, "--", *command)

    def set_env(self, container: str, env: Mapping[str, str]) -> None:
        if env:
            self.config(container, [arg for k, v in env.items() for arg in ("--env", f"{k}={v}")])

    def set_label(self, container: str, name: str, value: str) -> None:
        self.config(container, ["--label", f"{name}={value}"])

    def config(self, container: str, flags: Sequence[str]) -> None:
        self._call("config", *flags, container)

    def image_config(self, container: str) -> dict[str, Any]:
        """The OCI image config (``Env``, ``Labels`` ...) the container started from."""
        text = self._call("inspect", "--type", "container", container, capture=True)
        try:
            config = json.loads(text)["OCIv1"]["config"]
        except (json.JSONDecodeError, KeyError, TypeError) as error:
            raise BuildahError(f"cannot read the image config of {container}: {error}") from error
        return config if isinstance(config, dict) else {}

    def commit(self, container: str, tag: str | None = None) -> str:
        """Commit ``container`` as a new image (one new layer); return the image ID.

        Without ``tag`` the image is left untagged, so it can only be reached by its ID.
        """
        return self._call("commit", container, *([tag] if tag else []), capture=True).strip()

    def remove_image(self, image: str) -> None:
        self._call("rmi", image, capture=True)

    def remove(self, container: str) -> None:
        self._call("rm", container, capture=True)
