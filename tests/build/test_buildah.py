import subprocess

import pytest

from oshiya.build import Buildah, BuildahError


def test_missing_buildah_binary_is_reported() -> None:
    """
    Preconditions:
    - The buildah executable does not exist.
    Steps:
    1. Create a container.
    Post Conditions:
    - BuildahError says the executable was not found.
    """
    # Arrange
    buildah = Buildah(executable="/nonexistent/buildah")

    # Act
    with pytest.raises(BuildahError) as raised:
        buildah.from_image("debian:13")

    # Assert
    assert "not found" in str(raised.value)


def test_creating_a_container_leaves_stderr_uncaptured_so_pull_progress_shows() -> None:
    """
    Preconditions:
    - A runner that records the keyword arguments it is called with and answers "ctr".
    Steps:
    1. Create a container from an image.
    Post Conditions:
    - The container name is returned; stdout was captured but stderr and capture_output
      were not set, so buildah's progress reaches the terminal.
    """
    # Arrange
    seen: dict = {}

    def runner(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.update(kwargs)
        return subprocess.CompletedProcess(command, 0, stdout="ctr\n", stderr=None)

    buildah = Buildah(runner=runner)

    # Act
    name = buildah.from_image("debian:13")

    # Assert
    assert name == "ctr"
    assert seen["stdout"] == subprocess.PIPE
    assert "stderr" not in seen
    assert "capture_output" not in seen
