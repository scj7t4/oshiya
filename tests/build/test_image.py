import json
import logging
from importlib import metadata
from pathlib import Path

import pytest

from oshiya.build import BuildError, build_image, expand_env
from oshiya.build.buildah import Buildah
from oshiya.build.image import BASE_NAME_ANNOTATION, VERSION_LABEL, oshiya_version, resolve_users
from oshiya.parse import DevContainerConfig
from oshiya.resolve import LABEL_NAME, resolve_features
from tests.build.conftest import FakeBuildah


def _feature(root: Path, name: str, metadata: dict, *, script: bool = True) -> None:
    folder = root / name
    folder.mkdir()
    (folder / "devcontainer-feature.json").write_text(json.dumps({"id": name, **metadata}))
    if script:
        (folder / "install.sh").write_text("#!/bin/sh\n")


def _resolve(
    tmp_path: Path, features: dict, **settings: str
) -> tuple[DevContainerConfig, "object"]:
    config = DevContainerConfig.model_validate(
        {"image": "debian:13", "features": features, **settings}
    )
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


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("${FOO:-def}:$PATH", "def:/bin"),
        ("${SET:-def}", "val"),
        ("${EMPTY:-def}", "def"),
        ("${SET:+alt}", "alt"),
        ("${EMPTY:+alt}", ""),
        ("${NOPE:+alt}", ""),
        ("${NOPE:-$PATH/x}", "/bin/x"),
        ("${NOPE:-${SET:-z}}", "val"),
        ("${SET:+${PATH}:y}", "/bin:y"),
        ("\\$PATH", "$PATH"),
        ("\\${PATH}", "${PATH}"),
        ("a\\\\b", "a\\b"),
        ('say \\"hi\\"', 'say "hi"'),
        ("C:\\x\\n", "C:\\x\\n"),
        ("end\\", "end\\"),
        ("$1/x", "/x"),
        ("cost $ 5 $", "cost $ 5 $"),
    ],
)
def test_expand_env_follows_dockerfile_substitution_rules(value: str, expected: str) -> None:
    """
    Preconditions:
    - An environment defines PATH and SET, and EMPTY is set to the empty string.
    - The value uses a default or alternative modifier, nesting, a positional name, a
      backslash (escaping or literal) or a bare "$".
    Steps:
    1. Expand the value.
    Post Conditions:
    - The result is what a Dockerfile ENV line would produce.
    """
    # Arrange
    env = {"PATH": "/bin", "SET": "val", "EMPTY": ""}

    # Act
    result = expand_env(value, env)

    # Assert
    assert result == expected


@pytest.mark.parametrize("value", ["${X?err}", "${#X}", "${X", "${X:-open", "${}", "${X:=d}"])
def test_expand_env_rejects_other_brace_forms(value: str) -> None:
    """
    Preconditions:
    - A value uses an unsupported or malformed ${...} form.
    Steps:
    1. Expand the value.
    Post Conditions:
    - BuildError is raised instead of passing the text through.
    """
    # Arrange: nothing beyond the parametrized value.

    # Act / Assert
    with pytest.raises(BuildError):
        expand_env(value, {})


def test_each_feature_becomes_its_own_layer_in_install_order(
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
    - "lib" is copied and run in the first container, which is committed untagged and
      replaced by a container from that image; "app" is then copied and run there.
    - The label is set and the final commit is tagged "out:1" on the second container.
    - The second container, then the intermediate image, are removed.
    - The run for app is as root and carries ENABLE_X=true, FLAVOR, and the user variables.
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
        "from", "inspect", "copy", "run", "config", "commit", "rm", "from",
        "copy", "run", "config", "config", "config", "config", "commit", "rm", "rmi",
    ]  # fmt: skip
    assert fake.calls[2][2:4] == ["ctr-1", str(tmp_path / "lib")]
    assert fake.calls[5] == ["buildah", "commit", "ctr-1"]
    assert fake.calls[6] == ["buildah", "rm", "ctr-1"]
    assert fake.calls[7] == ["buildah", "from", "img-1"]
    assert fake.calls[8][2:4] == ["ctr-2", str(tmp_path / "app")]
    app_run = fake.calls[9]
    assert "ENABLE_X=true" in app_run
    assert "FLAVOR=tea" in app_run
    assert "_REMOTE_USER=root" in app_run
    assert "_CONTAINER_USER=root" in app_run
    assert app_run[2:4] == ["--user", "root"]
    assert fake.calls[14] == ["buildah", "commit", "ctr-2", "out:1"]
    assert fake.calls[15] == ["buildah", "rm", "ctr-2"]
    assert fake.calls[16] == ["buildah", "rmi", "img-1"]


def test_a_single_feature_makes_no_intermediate_image(
    tmp_path: Path, buildah: Buildah, fake: FakeBuildah
) -> None:
    """
    Preconditions:
    - One local feature.
    Steps:
    1. Build the image tagged "out:1".
    Post Conditions:
    - There is exactly one commit, tagged, and no image is removed.
    """
    # Arrange
    _feature(tmp_path, "app", {})
    config, resolution = _resolve(tmp_path, {"./app": {}})

    # Act
    build_image(config, resolution, buildah, "out:1")

    # Assert
    assert fake.subcommands() == [
        "from", "inspect", "copy", "run", "config", "config", "config", "config", "commit", "rm",
    ]  # fmt: skip
    assert fake.calls[8] == ["buildah", "commit", "ctr-1", "out:1"]


def test_a_failure_in_a_later_feature_removes_the_container_and_earlier_layers(
    tmp_path: Path, buildah: Buildah, fake: FakeBuildah
) -> None:
    """
    Preconditions:
    - Local feature "app" depends on "lib"; the fake buildah fails the second "run".
    Steps:
    1. Build the image.
    Post Conditions:
    - BuildError names "app"; no tagged commit happened; the second container and the
      intermediate image from "lib" are removed.
    """
    # Arrange
    _feature(tmp_path, "lib", {})
    _feature(tmp_path, "app", {"dependsOn": {"./lib": {}}})
    config, resolution = _resolve(tmp_path, {"./app": {}})
    fake.fail_on_nth = ("run", 2)

    # Act
    with pytest.raises(BuildError) as raised:
        build_image(config, resolution, buildah, "out:1")

    # Assert
    assert "'./app'" in str(raised.value)
    assert ["buildah", "commit", "ctr-2", "out:1"] not in fake.calls
    assert fake.calls[-2:] == [["buildah", "rm", "ctr-2"], ["buildah", "rmi", "img-1"]]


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


def test_unsupported_container_env_expansion_fails_naming_feature_and_key(
    tmp_path: Path, buildah: Buildah, fake: FakeBuildah
) -> None:
    """
    Preconditions:
    - A feature's containerEnv value for "MYVAR" uses the unsupported form "${X?err}".
    Steps:
    1. Build the image.
    Post Conditions:
    - BuildError is raised and its message names the feature ref and "MYVAR".
    """
    # Arrange
    _feature(tmp_path, "app", {"containerEnv": {"MYVAR": "${X?err}"}})
    config, resolution = _resolve(tmp_path, {"./app": {}})

    # Act
    with pytest.raises(BuildError) as raised:
        build_image(config, resolution, buildah, "out:1")

    # Assert
    assert "'./app'" in str(raised.value)
    assert "'MYVAR'" in str(raised.value)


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
    config_call = next(c for c in fake.calls if c[1:3] == ["config", "--label"])
    name, _, value = config_call[3].partition("=")
    assert (config_call[2], name) == ("--label", LABEL_NAME)
    assert json.loads(value) == [{"remoteUser": "dev"}, {"id": "./app", "privileged": True}]
    assert fake.subcommands().index("config") < fake.subcommands().index("commit")


def test_the_image_is_labelled_with_the_oshiya_version_replacing_the_base_images(
    tmp_path: Path, buildah: Buildah, fake: FakeBuildah, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Preconditions:
    - The installed oshiya version is "9.9.9"; the base image already carries an
      oshiya.version label "0.0.1" from an earlier build.
    Steps:
    1. Build an image with one feature and two features.
    Post Conditions:
    - Exactly one "--label oshiya.version=9.9.9" is set, on the last container, before the
      tagged commit; the intermediate commit does not carry it.
    """
    # Arrange
    monkeypatch.setattr("oshiya.build.image.oshiya_version", lambda: "9.9.9")
    fake.image_config = {"Labels": {VERSION_LABEL: "0.0.1"}}
    _feature(tmp_path, "lib", {})
    _feature(tmp_path, "app", {"dependsOn": {"./lib": {}}})
    config, resolution = _resolve(tmp_path, {"./app": {}})

    # Act
    build_image(config, resolution, buildah, "out:1")

    # Assert
    labelled = [i for i, c in enumerate(fake.calls) if f"{VERSION_LABEL}=9.9.9" in c]
    assert len(labelled) == 1
    assert fake.calls[labelled[0]] == [
        "buildah", "config", "--label", f"{VERSION_LABEL}=9.9.9", "ctr-2",
    ]  # fmt: skip
    assert labelled[0] < fake.calls.index(["buildah", "commit", "ctr-2", "out:1"])
    assert labelled[0] > fake.calls.index(["buildah", "commit", "ctr-1"])


def test_oshiya_version_is_the_installed_package_version() -> None:
    """
    Preconditions:
    - oshiya is installed (as it is in the test environment).
    Steps:
    1. Ask for the version.
    Post Conditions:
    - It equals the version importlib.metadata reports.
    """
    # Arrange: handled by the installed package

    # Act
    version = oshiya_version()

    # Assert
    assert version == metadata.version("oshiya")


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


def test_keep_on_failure_leaves_the_container_and_layers_and_says_how_to_remove_them(
    tmp_path: Path, buildah: Buildah, fake: FakeBuildah, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - Local feature "app" depends on "lib"; the fake buildah fails the second "run".
    Steps:
    1. Build the image with keep_on_failure set.
    Post Conditions:
    - BuildError names "app"; neither the container nor the intermediate image is removed.
    - The log names ctr-2 and img-1 and the buildah commands to inspect and remove them.
    - Both installs were told to keep a failed feature's folder.
    """
    # Arrange
    _feature(tmp_path, "lib", {})
    _feature(tmp_path, "app", {"dependsOn": {"./lib": {}}})
    config, resolution = _resolve(tmp_path, {"./app": {}})
    fake.fail_on_nth = ("run", 2)

    # Act
    with caplog.at_level(logging.ERROR), pytest.raises(BuildError) as raised:
        build_image(config, resolution, buildah, "out:1", keep_on_failure=True)

    # Assert
    assert "'./app'" in str(raised.value)
    assert "rm" not in fake.subcommands()[-3:]
    assert fake.subcommands().count("rmi") == 0
    assert fake.subcommands().count("rm") == 1  # only the checkpoint's, for ctr-1
    assert "buildah run ctr-2 -- /bin/sh" in caplog.text
    assert "buildah rm ctr-2; buildah rmi img-1" in caplog.text
    runs = [c for c in fake.calls if c[1] == "run"]
    assert all(call[-1] == "keep" for call in runs)


def test_keep_on_failure_still_cleans_up_after_a_successful_build(
    tmp_path: Path, buildah: Buildah, fake: FakeBuildah
) -> None:
    """
    Preconditions:
    - Local feature "app" depends on "lib"; every buildah call succeeds.
    Steps:
    1. Build the image with keep_on_failure set.
    Post Conditions:
    - The final container and the intermediate image are removed as usual.
    """
    # Arrange
    _feature(tmp_path, "lib", {})
    _feature(tmp_path, "app", {"dependsOn": {"./lib": {}}})
    config, resolution = _resolve(tmp_path, {"./app": {}})

    # Act
    build_image(config, resolution, buildah, "out:1", keep_on_failure=True)

    # Assert
    assert fake.calls[-2:] == [["buildah", "rm", "ctr-2"], ["buildah", "rmi", "img-1"]]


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


@pytest.mark.parametrize(
    ("settings", "base", "expected"),
    [
        ({}, {}, ("root", "root")),
        ({}, {"User": "app:staff"}, ("app", "app")),
        ({}, {"User": "app", "Labels": {LABEL_NAME: '[{"remoteUser":"dev"}]'}}, ("dev", "app")),
        (
            {"remoteUser": "me", "containerUser": "svc"},
            {"User": "app", "Labels": {LABEL_NAME: '[{"remoteUser":"dev","containerUser":"x"}]'}},
            ("me", "svc"),
        ),
        ({"remoteUser": "me"}, {"User": "app"}, ("me", "app")),
    ],
)
def test_users_come_from_the_config_then_the_base_label_then_the_image(
    settings: dict, base: dict, expected: tuple[str, str]
) -> None:
    """
    Preconditions:
    - A config that may set remoteUser and containerUser, and a base image config that
      may have a USER and a devcontainer.metadata label naming users.
    Steps:
    1. Resolve the users.
    Post Conditions:
    - The container user is the config's, else the label's, else the image USER (without
      ":group"), else root; the remote user is the config's, else the label's, else the
      container user.
    """
    # Arrange
    config = DevContainerConfig.model_validate({"image": "debian:13", **settings})

    # Act
    users = resolve_users(config, base)

    # Assert
    assert users == expected


def test_configured_users_drive_the_install_and_are_recorded_on_the_image(
    tmp_path: Path, buildah: Buildah, fake: FakeBuildah
) -> None:
    """
    Preconditions:
    - The config sets remoteUser "dev" and containerUser "svc"; the base image has no USER.
    Steps:
    1. Build the image.
    Post Conditions:
    - The install runs as root with _REMOTE_USER=dev and _CONTAINER_USER=svc.
    - The image's user is set to svc, and the label ends with an entry naming both users.
    """
    # Arrange
    _feature(tmp_path, "app", {})
    config, resolution = _resolve(tmp_path, {"./app": {}}, remoteUser="dev", containerUser="svc")

    # Act
    build_image(config, resolution, buildah, "out:1")

    # Assert
    run = next(c for c in fake.calls if c[1] == "run")
    assert run[2:4] == ["--user", "root"]
    assert "_REMOTE_USER=dev" in run
    assert "_CONTAINER_USER=svc" in run
    assert ["buildah", "config", "--user", "svc", "ctr-1"] in fake.calls
    label = next(c[3] for c in fake.calls if c[1] == "config" and c[2] == "--label")
    assert json.loads(label.partition("=")[2])[-1] == {"remoteUser": "dev", "containerUser": "svc"}


def test_each_feature_layer_records_its_ref_and_options_in_the_history(
    tmp_path: Path, buildah: Buildah, fake: FakeBuildah
) -> None:
    """
    Preconditions:
    - Local feature "app" depends on local feature "lib"; the user gives "app" the
      option Flavor=tea and "lib" none.
    Steps:
    1. Build the image tagged "out:1".
    Post Conditions:
    - Each feature's container gets one "--created-by" line before its commit: "lib"'s
      names only the ref, "app"'s also the JSON of the options as given.
    """
    # Arrange
    _feature(tmp_path, "lib", {})
    _feature(tmp_path, "app", {"dependsOn": {"./lib": {}}})
    config, resolution = _resolve(tmp_path, {"./app": {"Flavor": "tea"}})

    # Act
    build_image(config, resolution, buildah, "out:1")

    # Assert
    created_by = [c for c in fake.calls if "--created-by" in c]
    assert created_by == [
        ["buildah", "config", "--created-by", "oshiya: install ./lib", "ctr-1"],
        [
            "buildah", "config", "--created-by",
            'oshiya: install ./app {"Flavor": "tea"}', "ctr-2",
        ],
    ]  # fmt: skip
    assert fake.calls.index(created_by[0]) < fake.calls.index(["buildah", "commit", "ctr-1"])
    assert fake.calls.index(created_by[1]) < fake.calls.index(
        ["buildah", "commit", "ctr-2", "out:1"]
    )


def test_the_base_image_name_is_recorded_as_an_annotation(
    tmp_path: Path, buildah: Buildah, fake: FakeBuildah
) -> None:
    """
    Preconditions:
    - One local feature; the config's base image is "debian:13".
    Steps:
    1. Build the image tagged "out:1".
    Post Conditions:
    - The container is configured with the base.name annotation "debian:13" before the
      tagged commit.
    """
    # Arrange
    _feature(tmp_path, "app", {})
    config, resolution = _resolve(tmp_path, {"./app": {}})

    # Act
    build_image(config, resolution, buildah, "out:1")

    # Assert
    annotate = ["buildah", "config", "--annotation", f"{BASE_NAME_ANNOTATION}=debian:13", "ctr-1"]
    assert annotate in fake.calls
    assert fake.calls.index(annotate) < fake.calls.index(["buildah", "commit", "ctr-1", "out:1"])
