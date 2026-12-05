import json
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from oshiya.build import Buildah, build_image
from oshiya.parse import DevContainerConfig
from oshiya.resolve import LABEL_NAME, resolve_features

pytestmark = pytest.mark.buildah

BASE_IMAGE = "docker.io/library/alpine:3"
TAG = "localhost/oshiya-it:latest"

INSTALL_SH = """#!/bin/sh
set -e
echo "$GREETING from $_REMOTE_USER ($_REMOTE_USER_HOME) with $TOOL_HOME" > /installed.txt
"""


@pytest.fixture(autouse=True)
def buildah_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run buildah the way it works inside the devcontainer, unless the caller chose otherwise."""
    monkeypatch.setenv("BUILDAH_ISOLATION", os.environ.get("BUILDAH_ISOLATION", "chroot"))
    monkeypatch.setenv("STORAGE_DRIVER", os.environ.get("STORAGE_DRIVER", "vfs"))


@pytest.fixture
def built_image() -> Iterator[str]:
    yield TAG
    subprocess.run(["buildah", "rmi", "--force", TAG], check=False, capture_output=True)  # noqa: S603, S607


def test_local_feature_is_installed_into_a_committed_image(
    tmp_path: Path, built_image: str
) -> None:
    """
    Preconditions:
    - A real buildah and the alpine base image are available.
    - A local feature whose install.sh writes its option, user and containerEnv into a file,
      and which declares containerEnv and privileged.
    Steps:
    1. Resolve the feature and build the image with the real buildah.
    2. Inspect the image and run `cat /installed.txt` and `ls /tmp` in a container from it.
    Post Conditions:
    - install.sh ran as root with the option and built-in user variables.
    - containerEnv is set on the image and the feature folder was removed.
    - The devcontainer.metadata label holds the feature's privileged entry.
    """
    # Arrange
    feature = tmp_path / "greeter"
    feature.mkdir()
    (feature / "devcontainer-feature.json").write_text(
        json.dumps(
            {
                "id": "greeter",
                "options": {"greeting": {"type": "string", "default": "hello"}},
                "containerEnv": {"TOOL_HOME": "/opt/greeter"},
                "privileged": True,
            }
        )
    )
    (feature / "install.sh").write_text(INSTALL_SH)
    config = DevContainerConfig.model_validate(
        {"image": BASE_IMAGE, "features": {"./greeter": {"greeting": "hi"}}}
    )
    resolution = resolve_features(config, tmp_path, tmp_path / "work")

    # Act
    build_image(config, resolution, Buildah(), TAG)
    inspected = json.loads(_buildah("inspect", "--type", "image", TAG))
    image_config = inspected["OCIv1"]["config"]
    output = _run_in_image(TAG, "cat /installed.txt; ls /tmp")

    # Assert
    assert "hi from root (/root) with /opt/greeter" in output
    assert "oshiya-feature" not in output
    assert "TOOL_HOME=/opt/greeter" in image_config["Env"]
    assert json.loads(image_config["Labels"][LABEL_NAME]) == [
        {"id": "./greeter", "privileged": True}
    ]


def _run_in_image(image: str, script: str) -> str:
    """Run ``script`` in a throwaway container made from ``image``; return its stdout."""
    container = _buildah("from", image).strip()
    try:
        return _buildah("run", container, "--", "/bin/sh", "-c", script)
    finally:
        _buildah("rm", container)


def _buildah(*args: str) -> str:
    return subprocess.run(["buildah", *args], check=True, capture_output=True, text=True).stdout  # noqa: S603, S607
