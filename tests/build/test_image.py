import json
from pathlib import Path

import pytest

from oshiya.build import BuildError, build_image, expand_env
from oshiya.build.buildah import Buildah
from oshiya.parse import DevContainerConfig
from oshiya.resolve import LABEL_NAME, resolve_features
from tests.build.conftest import FakeBuildah


def _feature(root: Path, name: str, metadata: dict, *, script: bool = True) -> None:
    folder = root / name
    folder.mkdir()
    (folder / "devcontainer-feature.json").write_text(json.dumps({"id": name, **metadata}))
    if script:
        (folder / "install.sh").write_text("#!/bin/sh\n")


def _resolve(tmp_path: Path, features: dict) -> tuple[DevContainerConfig, "object"]:
    config = DevContainerConfig.model_validate({"image": "debian:13", "features": features})
    return config, resolve_features(config, tmp_path, tmp_path / "work")


def test_expand_env_replaces_both_variable_forms_and_blanks_unknown_ones() -> None:
    """
    Preconditions:
    - An environment defines PATH; a value uses $PATH, ${PATH} and an unset ${NOPE}.
    Steps:
    1. Expand the value.
    Post Conditions:
    - Known variables are replaced and the unset one becomes empty.
    """
    # Arrange
    env = {"PATH": "/bin"}

    # Act
    result = expand_env("/opt/x:$PATH:${PATH}:${NOPE}", env)

    # Assert
    assert result == "/opt/x:/bin:/bin:"


def test_each_feature_gets_its_own_copy_and_run_in_install_order(
    tmp_path: Path, buildah: Buildah, fake: FakeBuildah
) -> None:
    """
    Preconditions:
    - Local feature "app" depends on local feature "lib"; "app" has a boolean option
      "enable-x" with default true, and the user sets the string option "Flavor".
    - The fake buildah reports an image with no env and no labels.
    Steps:
    1. Build the image tagged "out:1".
    Post Conditions:
    - Buildah is called to create the container, inspect it, then copy and run for lib,
      then copy and run for app, then commit as "out:1", then remove the container.
    - The run for app carries ENABLE_X=true, FLAVOR, and the built-in user variables.
    """
    # Arrange
    _feature(tmp_path, "lib", {})
    _feature(
        tmp_path,
        "app",
        {
            "dependsOn": {"./lib": {}},
            "options": {"enable-x": {"type": "boolean", "default": True}},
        },
    )
    config, resolution = _resolve(tmp_path, {"./app": {"Flavor": "tea"}})

    # Act
    build_image(config, resolution, buildah, "out:1")

    # Assert
    assert fake.subcommands() == [
        "from", "inspect", "copy", "run", "copy", "run", "commit", "rm",
    ]  # fmt: skip
    app_run = fake.calls[5]
    assert "ENABLE_X=true" in app_run
    assert "FLAVOR=tea" in app_run
    assert "_REMOTE_USER=root" in app_run
    assert "_CONTAINER_USER_HOME=/root" in app_run
    assert fake.calls[2][2:4] == ["ctr-1", str(tmp_path / "lib")]
    assert fake.calls[6] == ["buildah", "commit", "ctr-1", "out:1"]


def test_container_env_is_expanded_and_set_before_that_features_install(
    tmp_path: Path, buildah: Buildah, fake: FakeBuildah
) -> None:
    """
    Preconditions:
    - The base image has PATH=/usr/bin; a feature's containerEnv sets PATH to "/opt/x:${PATH}".
    Steps:
    1. Build the image.
    Post Conditions:
    - "buildah config --env PATH=/opt/x:/usr/bin" runs before the feature's "buildah run".
    """
    # Arrange
    fake.image_config = {"Env": ["PATH=/usr/bin"]}
    _feature(tmp_path, "app", {"containerEnv": {"PATH": "/opt/x:${PATH}"}})
    config, resolution = _resolve(tmp_path, {"./app": {}})

    # Act
    build_image(config, resolution, buildah, "out:1")

    # Assert
    assert fake.subcommands()[2:5] == ["config", "copy", "run"]
    assert fake.calls[2] == ["buildah", "config", "--env", "PATH=/opt/x:/usr/bin", "ctr-1"]


def test_metadata_label_is_appended_to_the_base_images_label(
    tmp_path: Path, buildah: Buildah, fake: FakeBuildah
) -> None:
    """
    Preconditions:
    - The base image already has a devcontainer.metadata label with one entry.
    - A feature declares "privileged": true.
    Steps:
    1. Build the image.
    Post Conditions:
    - A "buildah config --label" sets the label to the base entry then the feature's,
      before the commit.
    """
    # Arrange
    fake.image_config = {"Labels": {LABEL_NAME: '[{"remoteUser":"dev"}]'}}
    _feature(tmp_path, "app", {"privileged": True})
    config, resolution = _resolve(tmp_path, {"./app": {}})

    # Act
    build_image(config, resolution, buildah, "out:1")

    # Assert
    config_call = next(c for c in fake.calls if c[1] == "config")
    name, _, value = config_call[3].partition("=")
    assert (config_call[2], name) == ("--label", LABEL_NAME)
    assert json.loads(value) == [{"remoteUser": "dev"}, {"id": "./app", "privileged": True}]
    assert fake.subcommands().index("config") < fake.subcommands().index("commit")


def test_a_failed_install_names_the_feature_and_still_removes_the_container(
    tmp_path: Path, buildah: Buildah, fake: FakeBuildah
) -> None:
    """
    Preconditions:
    - One local feature; the fake buildah fails "run".
    Steps:
    1. Build the image.
    Post Conditions:
    - BuildError names the feature and the exit code; nothing is committed; the
      container is removed.
    """
    # Arrange
    fake.fail_on = "run"
    _feature(tmp_path, "app", {})
    config, resolution = _resolve(tmp_path, {"./app": {}})

    # Act
    with pytest.raises(BuildError) as raised:
        build_image(config, resolution, buildah, "out:1")

    # Assert
    assert "'./app'" in str(raised.value)
    assert "exit code 3" in str(raised.value)
    assert "commit" not in fake.subcommands()
    assert fake.subcommands()[-1] == "rm"


def test_a_feature_without_install_script_fails_before_buildah_starts(
    tmp_path: Path, buildah: Buildah, fake: FakeBuildah
) -> None:
    """
    Preconditions:
    - One local feature with metadata but no install.sh.
    Steps:
    1. Build the image.
    Post Conditions:
    - BuildError names the feature and buildah was never called.
    """
    # Arrange
    _feature(tmp_path, "app", {}, script=False)
    config, resolution = _resolve(tmp_path, {"./app": {}})

    # Act
    with pytest.raises(BuildError) as raised:
        build_image(config, resolution, buildah, "out:1")

    # Assert
    assert "'./app'" in str(raised.value)
    assert fake.calls == []
