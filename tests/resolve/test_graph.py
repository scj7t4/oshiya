import json
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from oshiya.parse import DevContainerConfig
from oshiya.resolve import FeatureMetadataError, FeatureOrderError, resolve_install_order

PREFIX = "ghcr.io/o/r"

type MakeTar = Callable[[Mapping[str, bytes]], bytes]


def serve(registry, make_tar: MakeTar, name: str, tag: str = "1", **metadata) -> str:
    """Serve feature ``name`` with the given metadata; return its ref."""
    ref = f"{PREFIX}/{name}:{tag}"
    files = {
        "devcontainer-feature.json": json.dumps({"id": name, **metadata}).encode(),
        "install.sh": b"#!/bin/sh\n",
    }
    registry.serve_feature(ref, make_tar(files))
    return ref


def ids(resolved) -> list[str]:
    return [f.node.resource.rsplit("/", 1)[-1] for f in resolved]


def test_resolve_pulls_in_transitive_depends_on_first(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - The user lists only "app". "app" depends on "lib", which depends on "base".
    - The fake registry serves all three.
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - All three are returned, dependencies first, though only "app" was listed.
    """
    # Arrange
    base = serve(registry, make_tar, "base")
    lib = serve(registry, make_tar, "lib", dependsOn={base: {}})
    app = serve(registry, make_tar, "app", dependsOn={lib: {}})
    config = DevContainerConfig(image="debian", features={app: {}})

    # Act
    resolved = resolve_install_order(config, tmp_path, tmp_path / "work", client)

    # Assert
    assert ids(resolved) == ["base", "lib", "app"]


def test_resolve_installs_a_shared_dependency_once(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - "a" and "b" both depend on "common" with the same options; the user lists
      "common" as well.
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - "common" appears once, before "a" and "b".
    """
    # Arrange
    common = serve(registry, make_tar, "common")
    a = serve(registry, make_tar, "a", dependsOn={common: {}})
    b = serve(registry, make_tar, "b", dependsOn={common: {}})
    config = DevContainerConfig(image="debian", features={a: {}, b: {}, common: {}})

    # Act
    resolved = resolve_install_order(config, tmp_path, tmp_path / "work", client)

    # Assert
    assert ids(resolved) == ["common", "a", "b"]


def test_resolve_keeps_options_given_by_user_and_by_dependent(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - The user lists "common" with option x=1; "app" depends on "common" with x=2.
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - "common" is installed twice, once per option set, as the devcontainer CLI does.
    """
    # Arrange
    common = serve(registry, make_tar, "common")
    app = serve(registry, make_tar, "app", dependsOn={common: {"x": "2"}})
    config = DevContainerConfig(image="debian", features={app: {}, common: {"x": "1"}})

    # Act
    resolved = resolve_install_order(config, tmp_path, tmp_path / "work", client)

    # Assert
    assert [(ids([f])[0], f.options) for f in resolved] == [
        ("common", {"x": "1"}),
        ("common", {"x": "2"}),
        ("app", {}),
    ]


def test_resolve_honours_installs_after_and_override(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - "a" installs after "z" (a tagged ref is not needed for installsAfter).
    - "m" has no edges; the override lists "m" first.
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - "m" comes first (override), then "z", then "a" (installsAfter).
    """
    # Arrange
    z = serve(registry, make_tar, "z")
    a = serve(registry, make_tar, "a", installsAfter=[f"{PREFIX}/z"])
    m = serve(registry, make_tar, "m")
    config = DevContainerConfig(
        image="debian",
        features={a: {}, z: {}, m: {}},
        overrideFeatureInstallOrder=[f"{PREFIX}/m"],
    )

    # Act
    resolved = resolve_install_order(config, tmp_path, tmp_path / "work", client)

    # Assert
    assert ids(resolved) == ["m", "z", "a"]


def test_resolve_follows_local_feature_depends_on(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - A local feature "./mine" depends on an OCI feature "lib".
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - "lib" is installed before the local feature.
    """
    # Arrange
    lib = serve(registry, make_tar, "lib")
    mine = tmp_path / "mine"
    mine.mkdir()
    (mine / "devcontainer-feature.json").write_text(json.dumps({"dependsOn": {lib: {}}}))
    config = DevContainerConfig(image="debian", features={"./mine": {}})

    # Act
    resolved = resolve_install_order(config, tmp_path, tmp_path / "work", client)

    # Assert
    assert ids(resolved) == ["lib", "mine"]


def test_resolve_reports_depends_on_cycle(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - Two local features that depend on each other.
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - FeatureOrderError reports a circular dependency instead of looping.
    """
    # Arrange
    for name, other in (("a", "b"), ("b", "a")):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "devcontainer-feature.json").write_text(
            json.dumps({"dependsOn": {f"./{other}": {}}})
        )
    config = DevContainerConfig(image="debian", features={"./a": {}})

    # Act / Assert
    with pytest.raises(FeatureOrderError, match="circular"):
        resolve_install_order(config, tmp_path, tmp_path / "work", client)


def test_resolve_rejects_bad_installs_after_entry(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - A feature whose installsAfter holds a bare id ("node"), a deprecated form.
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - FeatureMetadataError names the feature and the bad entry.
    """
    # Arrange
    a = serve(registry, make_tar, "a", installsAfter=["node"])
    config = DevContainerConfig(image="debian", features={a: {}})

    # Act / Assert
    with pytest.raises(FeatureMetadataError, match="'node'") as excinfo:
        resolve_install_order(config, tmp_path, tmp_path / "work", client)
    assert a in str(excinfo.value)
