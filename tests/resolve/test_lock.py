import json
from pathlib import Path

import pytest

from oshiya import cli
from oshiya.lock import build_lockfile, write_lockfile
from oshiya.parse import DevContainerConfig
from oshiya.resolve import lockfile_path, resolve_features

NODE = "ghcr.io/owner/repo/node:1"
UTILS = "ghcr.io/owner/repo/utils:2"


def _serve(registry, make_tar, target: str, metadata: dict) -> str:
    """Serve a feature at ``target`` with the given metadata; return its layer digest."""
    blob = make_tar(
        {"devcontainer-feature.json": json.dumps(metadata).encode(), "install.sh": b"#!/bin/sh\n"}
    )
    return registry.serve_feature(target, blob)


@pytest.mark.parametrize("config_name", ["oshiya.json", ".oshiya.json"])
def test_lockfile_path_sits_next_to_the_config(config_name: str) -> None:
    """
    Preconditions:
    - A config path whose file name is given (with or without a leading dot).
    Steps:
    1. Compute the lockfile path.
    Post Conditions:
    - It is in the same folder, named oshiya-lock.json whatever the config is called.
    """
    # Arrange
    config = Path("/proj/.devcontainer") / config_name

    # Act
    path = lockfile_path(config)

    # Assert
    assert path == Path("/proj/.devcontainer/oshiya-lock.json")


def test_build_lockfile_records_version_resolved_integrity_and_dependencies(
    registry, client, make_tar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - The registry serves "node:1" (version 1.6.1, depends on "utils:2") and "utils:2".
    - A local feature is listed too.
    Steps:
    1. Resolve the config and build the lockfile.
    Post Conditions:
    - Both OCI features are locked, sorted by key, including the dependency.
    - "resolved" is the repository with the manifest's sha256; "integrity" is that same
      manifest digest (not the layer digest).
    - dependsOn lists the keys as written; the local feature is absent.
    """
    # Arrange
    node_layer = _serve(
        registry, make_tar, "ghcr.io/owner/repo/node:1",
        {"id": "node", "version": "1.6.1", "dependsOn": {UTILS: {}}},
    )  # fmt: skip
    _serve(registry, make_tar, "ghcr.io/owner/repo/utils:2", {"id": "utils"})
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "devcontainer-feature.json").write_text("{}")
    config = DevContainerConfig.model_validate(
        {"image": "debian", "features": {NODE: {}, "./local": {}}}
    )
    resolution = resolve_features(config, tmp_path, tmp_path / "work", client)

    # Act
    lockfile = build_lockfile(resolution)

    # Assert
    assert list(lockfile["features"]) == [NODE, UTILS]
    node = lockfile["features"][NODE]
    assert node["version"] == "1.6.1"
    assert node["integrity"] == node["resolved"].split("@")[1]
    assert node["integrity"] != node_layer
    assert node["resolved"].startswith("ghcr.io/owner/repo/node@sha256:")
    assert node["resolved"] != f"ghcr.io/owner/repo/node@{node_layer}"
    assert node["dependsOn"] == [UTILS]
    utils = lockfile["features"][UTILS]
    assert list(utils) == ["resolved", "integrity"]
    assert utils["integrity"] == utils["resolved"].split("@")[1]


def test_build_lockfile_lowercases_keys_and_dependencies(
    registry, client, make_tar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - The config lists "GHCR.io/Owner/Repo/Node:1", which depends on "ghcr.io/Owner/Repo/Utils:2".
    Steps:
    1. Resolve the config and build the lockfile.
    Post Conditions:
    - Both keys and the dependsOn entry are lower-case.
    """
    # Arrange
    _serve(
        registry, make_tar, "ghcr.io/owner/repo/node:1",
        {"id": "node", "dependsOn": {"ghcr.io/Owner/Repo/Utils:2": {}}},
    )  # fmt: skip
    _serve(registry, make_tar, "ghcr.io/owner/repo/utils:2", {"id": "utils"})
    config = DevContainerConfig.model_validate(
        {"image": "debian", "features": {"GHCR.io/Owner/Repo/Node:1": {}}}
    )
    resolution = resolve_features(config, tmp_path, tmp_path / "work", client)

    # Act
    lockfile = build_lockfile(resolution)

    # Assert
    assert list(lockfile["features"]) == [NODE, UTILS]
    assert lockfile["features"][NODE]["dependsOn"] == [UTILS]


def test_build_lockfile_keeps_a_digest_pinned_ref_as_is(
    registry, client, make_tar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - A feature is listed by its manifest digest.
    Steps:
    1. Resolve the config and build the lockfile.
    Post Conditions:
    - "resolved" carries that digest and no extra manifest request was made.
    """
    # Arrange
    _serve(registry, make_tar, "ghcr.io/owner/repo/node:1", {"id": "node"})
    digest = registry.pin("ghcr.io/owner/repo/node:1")
    key = f"ghcr.io/owner/repo/node@{digest}"
    config = DevContainerConfig.model_validate({"image": "debian", "features": {key: {}}})
    resolution = resolve_features(config, tmp_path, tmp_path / "work", client)
    registry.calls.clear()

    # Act
    lockfile = build_lockfile(resolution)

    # Assert
    assert lockfile["features"][key]["resolved"] == f"ghcr.io/owner/repo/node@{digest}"
    assert registry.calls == []


def test_write_lockfile_is_indented_json_with_a_trailing_newline(tmp_path: Path) -> None:
    """
    Preconditions:
    - A lockfile dict.
    Steps:
    1. Write it to a path.
    Post Conditions:
    - The file holds 2-space-indented JSON ending in a newline that parses back to the dict.
    """
    # Arrange
    path = tmp_path / "oshiya-lock.json"
    lockfile = {"features": {"a": {"resolved": "r", "integrity": "i"}}}

    # Act
    write_lockfile(path, lockfile)

    # Assert
    text = path.read_text()
    assert text.endswith("}\n")
    assert '\n  "features": {' in text
    assert json.loads(text) == lockfile


def test_lock_command_writes_the_lockfile_next_to_the_config(
    registry, client, make_tar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - A config in .devcontainer lists an OCI feature the fake registry serves.
    Steps:
    1. Run "lock <config>".
    Post Conditions:
    - The exit code is 0 and .devcontainer/oshiya-lock.json holds the locked feature.
    """
    # Arrange
    _serve(registry, make_tar, "ghcr.io/owner/repo/node:1", {"id": "node", "version": "1.0.0"})
    config = tmp_path / ".devcontainer" / "oshiya.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"image": "debian", "features": {NODE: {}}}))

    # Act
    code = cli.run(["lock", str(config)], registry_client=client)

    # Assert
    assert code == 0
    written = json.loads((config.parent / "oshiya-lock.json").read_text())
    assert list(written["features"]) == [NODE]
    assert written["features"][NODE]["version"] == "1.0.0"


def test_lock_command_writes_to_the_output_path_instead(
    registry, client, make_tar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - A config lists an OCI feature the fake registry serves.
    - The output path is in a folder that does not exist yet.
    Steps:
    1. Run "lock <config> -o <output>".
    Post Conditions:
    - The exit code is 0, the lockfile is at the output path, and none is next to the config.
    """
    # Arrange
    _serve(registry, make_tar, "ghcr.io/owner/repo/node:1", {"id": "node", "version": "1.0.0"})
    config = tmp_path / ".devcontainer" / "oshiya.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"image": "debian", "features": {NODE: {}}}))
    output = tmp_path / "locks" / "custom.json"

    # Act
    code = cli.run(["lock", str(config), "-o", str(output)], registry_client=client)

    # Assert
    assert code == 0
    assert list(json.loads(output.read_text())["features"]) == [NODE]
    assert not (config.parent / "oshiya-lock.json").exists()


def test_lock_command_reports_a_missing_config_and_writes_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - The config path does not exist.
    Steps:
    1. Run "lock <missing path>".
    Post Conditions:
    - The exit code is 1, the error names the path, and no lockfile exists.
    """
    # Arrange
    missing = tmp_path / "nope.json"

    # Act
    code = cli.run(["lock", str(missing)])

    # Assert
    assert code == 1
    assert f"config file not found: {missing}" in caplog.text
    assert not (tmp_path / "oshiya-lock.json").exists()
