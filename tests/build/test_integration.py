import json
import logging
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from oshiya.build import Buildah, BuildError, build_image
from oshiya.build.image import VERSION_LABEL, oshiya_version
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


def test_each_feature_adds_one_layer_and_nothing_is_left_behind(
    tmp_path: Path, built_image: str
) -> None:
    """
    Preconditions:
    - A real buildah and the alpine base image are available.
    - Local feature "second" depends on local feature "first"; each install.sh creates a file.
    - The images and containers present before the build are recorded.
    Steps:
    1. Build the image with the real buildah.
    2. Inspect the image's layers and list images and containers again.
    Post Conditions:
    - The image has two more layers than the base image, and both files exist in it.
    - The oshiya.version label holds the installed oshiya version.
    - The devcontainer.metadata label exists once and holds one entry per feature, in
      install order.
    - No container and no image besides the tag was added to buildah's storage.
    """
    # Arrange
    runtime = {"first": {"privileged": True}, "second": {"capAdd": ["SYS_PTRACE"]}}
    for name, needs in (("first", {}), ("second", {"./first": {}})):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "devcontainer-feature.json").write_text(
            json.dumps({"id": name, "dependsOn": needs, **runtime[name]})
        )
        (folder / "install.sh").write_text(f"#!/bin/sh\ntouch /{name}.txt\n")
    config = DevContainerConfig.model_validate({"image": BASE_IMAGE, "features": {"./second": {}}})
    resolution = resolve_features(config, tmp_path, tmp_path / "work")
    base_layers = _layer_count(BASE_IMAGE)
    images_before = _buildah("images", "--quiet", "--all").split()
    containers_before = _buildah("containers", "--quiet").split()

    # Act
    build_image(config, resolution, Buildah(), TAG)
    layers = _layer_count(TAG)
    images_after = _buildah("images", "--quiet", "--all").split()
    containers_after = _buildah("containers", "--quiet").split()
    output = _run_in_image(TAG, "ls /first.txt /second.txt")
    labels = json.loads(_buildah("inspect", "--type", "image", TAG))["OCIv1"]["config"]["Labels"]

    # Assert
    assert layers == base_layers + 2
    assert "/first.txt" in output
    assert "/second.txt" in output
    assert labels[VERSION_LABEL] == oshiya_version()
    assert json.loads(labels[LABEL_NAME]) == [
        {"id": "./first", "privileged": True},
        {"id": "./second", "capAdd": ["SYS_PTRACE"]},
    ]
    assert containers_after == containers_before
    assert len(set(images_after) - set(images_before)) == 1


def test_keep_on_failure_leaves_a_container_to_debug_in(
    tmp_path: Path, built_image: str, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - A real buildah and the alpine base image are available.
    - Local feature "bad" depends on "good"; good's install.sh creates a file, bad's creates
      another and then exits 1.
    - The containers and images present before the build are recorded.
    Steps:
    1. Build with keep_on_failure set; it raises BuildError.
    2. Run commands in the kept container, then remove it and the kept images as the log says.
    Post Conditions:
    - The kept container has both files and the failed feature's folder with install.sh.
    - One container and one image were left behind, and nothing is left after removing them.
    """
    # Arrange
    for name, needs, script in (
        ("good", {}, "touch /good.txt"),
        ("bad", {"./good": {}}, "touch /bad.txt; exit 1"),
    ):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "devcontainer-feature.json").write_text(
            json.dumps({"id": name, "dependsOn": needs})
        )
        (folder / "install.sh").write_text(f"#!/bin/sh\n{script}\n")
    config = DevContainerConfig.model_validate({"image": BASE_IMAGE, "features": {"./bad": {}}})
    resolution = resolve_features(config, tmp_path, tmp_path / "work")
    images_before = set(_buildah("images", "--quiet", "--all").split())
    containers_before = set(_buildah("containers", "--quiet").split())

    # Act
    with caplog.at_level(logging.ERROR), pytest.raises(BuildError):
        build_image(config, resolution, Buildah(), TAG, keep_on_failure=True)
    kept_containers = set(_buildah("containers", "--quiet").split()) - containers_before
    kept_images = set(_buildah("images", "--quiet", "--all").split()) - images_before
    (container,) = kept_containers
    name = _buildah(
        "inspect", "--type", "container", "--format", "{{.Container}}", container
    ).strip()
    listing = _buildah(
        "run", container, "--", "/bin/sh", "-c", "ls /good.txt /bad.txt /tmp/oshiya-feature-2"
    )
    _buildah("rm", container)
    for image in kept_images:
        _buildah("rmi", image)

    # Assert
    assert f"buildah run {name} -- /bin/sh" in caplog.text
    assert "/good.txt" in listing
    assert "/bad.txt" in listing
    assert "install.sh" in listing
    assert len(kept_images) == 1
    assert set(_buildah("containers", "--quiet").split()) == containers_before
    assert set(_buildah("images", "--quiet", "--all").split()) == images_before


def _layer_count(image: str) -> int:
    return len(
        json.loads(_buildah("inspect", "--type", "image", image))["OCIv1"]["rootfs"]["diff_ids"]
    )


def _run_in_image(image: str, script: str) -> str:
    """Run ``script`` in a throwaway container made from ``image``; return its stdout."""
    container = _buildah("from", image).strip()
    try:
        return _buildah("run", container, "--", "/bin/sh", "-c", script)
    finally:
        _buildah("rm", container)


def _buildah(*args: str) -> str:
    return subprocess.run(["buildah", *args], check=True, capture_output=True, text=True).stdout  # noqa: S603, S607
