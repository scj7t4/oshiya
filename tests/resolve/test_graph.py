import json
import logging
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from oshiya.parse import DevContainerConfig
from oshiya.resolve import (
    FeatureFetchError,
    FeatureMetadataError,
    FeatureOrderError,
    read_lockfile,
    resolve_features,
    resolve_install_order,
)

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
    - "a" installs after "z", given without a tag (so the "latest" tag is fetched).
    - "m" has no edges; the override lists "m" first.
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - "m" comes first (override), then "z", then "a" (installsAfter).
    """
    # Arrange
    z = serve(registry, make_tar, "z", tag="latest")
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


def test_resolve_reports_depends_on_cycle(client, tmp_path: Path) -> None:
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


def test_resolve_matches_installs_after_through_renamed_target(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - "a" installs after "old". "old" is still published but says its currentId is "new".
    - The user installs "new" and "a" ("a" sorts first alphabetically).
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - "new" is installed before "a", matched through the target's currentId.
    """
    # Arrange
    serve(registry, make_tar, "old", tag="latest", currentId="new", legacyIds=["old"])
    new = serve(registry, make_tar, "new", legacyIds=["old"])
    a = serve(registry, make_tar, "a", installsAfter=[f"{PREFIX}/old"])
    config = DevContainerConfig(image="debian", features={a: {}, new: {}})

    # Act
    resolved = resolve_install_order(config, tmp_path, tmp_path / "work", client)

    # Assert
    assert ids(resolved) == ["new", "a"]


def test_resolve_does_not_use_aliases_for_override_entries(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - The override names "old", which is published with currentId "new".
    - The user installs "new" and "a"; "a" sorts first.
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - The override does not match "new" (the CLI matches overrides on the exact
      resource), so the order is the default one.
    """
    # Arrange
    serve(registry, make_tar, "old", tag="latest", currentId="new")
    new = serve(registry, make_tar, "new")
    a = serve(registry, make_tar, "a")
    config = DevContainerConfig(
        image="debian",
        features={new: {}, a: {}},
        overrideFeatureInstallOrder=[f"{PREFIX}/old"],
    )

    # Act
    resolved = resolve_install_order(config, tmp_path, tmp_path / "work", client)

    # Assert
    assert ids(resolved) == ["a", "new"]


def test_resolve_reports_unfetchable_installs_after_target(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - "a" installs after a feature the registry does not serve.
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - FeatureFetchError names both the feature and the missing target.
    """
    # Arrange
    a = serve(registry, make_tar, "a", installsAfter=[f"{PREFIX}/gone"])
    config = DevContainerConfig(image="debian", features={a: {}})

    # Act / Assert
    with pytest.raises(FeatureFetchError, match="installsAfter") as excinfo:
        resolve_install_order(config, tmp_path, tmp_path / "work", client)
    assert a in str(excinfo.value)
    assert f"{PREFIX}/gone" in str(excinfo.value)


def test_resolve_warns_about_installed_deprecated_feature_only(
    registry, client, make_tar: MakeTar, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - "old" is marked deprecated; "fine" is not.
    - The user installs "old" and "fine". "fine" also lists a deprecated feature
      in installsAfter that is not installed.
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - One warning names the installed deprecated feature.
    - The installsAfter-only target (fetched just to read its ids) is not warned about.
    """
    # Arrange
    old = serve(registry, make_tar, "old", deprecated=True)
    serve(registry, make_tar, "ghost", tag="latest", deprecated=True)
    fine = serve(registry, make_tar, "fine", installsAfter=[f"{PREFIX}/ghost"])
    config = DevContainerConfig(image="debian", features={old: {}, fine: {}})

    # Act
    with caplog.at_level(logging.WARNING):
        resolve_install_order(config, tmp_path, tmp_path / "work", client)

    # Assert
    warnings = [r.getMessage() for r in caplog.records if "deprecated" in r.getMessage()]
    assert len(warnings) == 1
    assert old in warnings[0]


def test_resolve_installs_one_artifact_once_under_two_spellings(
    registry, client, make_tar: MakeTar, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - A deprecated feature "dup", listed by the user in lower case and depended on by
      "app" with upper-case letters (the same artifact, spelled differently).
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - "dup" is returned once, before "app", and the deprecation warning is logged once.
    """
    # Arrange
    dup = serve(registry, make_tar, "dup", deprecated=True)
    spelled = dup.replace("ghcr.io/o/r", "GHCR.io/O/R")
    app = serve(registry, make_tar, "app", dependsOn={spelled: {}})
    config = DevContainerConfig(image="debian", features={dup: {}, app: {}})

    # Act
    with caplog.at_level(logging.WARNING):
        resolved = resolve_install_order(config, tmp_path, tmp_path / "work", client)

    # Assert
    assert ids(resolved) == ["dup", "app"]
    assert len([r for r in caplog.records if "deprecated" in r.getMessage()]) == 1


def test_resolve_exposes_given_options_on_each_feature(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - The user lists "a" with option x=1.
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - The resolved feature reports those options, the same ones its graph node holds.
    """
    # Arrange
    a = serve(registry, make_tar, "a")
    config = DevContainerConfig(image="debian", features={a: {"x": "1"}})

    # Act
    (feature,) = resolve_install_order(config, tmp_path, tmp_path / "work", client)

    # Assert
    assert feature.options == {"x": "1"}
    assert feature.node.options == {"x": "1"}


def test_resolve_warns_once_about_unsupported_keys_of_a_feature_used_twice(
    registry, client, make_tar: MakeTar, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - "tool" has an unsupported metadata key ("bogusKey").
    - The user lists it, and "app" depends on it with different options.
    Steps:
    1. Resolve the install order.
    Post Conditions:
    - The unsupported-key warning is logged once, not once per use.
    """
    # Arrange
    tool = serve(registry, make_tar, "tool", bogusKey=1, options={"x": {"type": "string"}})
    app = serve(registry, make_tar, "app", dependsOn={tool: {"x": "b"}})
    config = DevContainerConfig(image="debian", features={tool: {"x": "a"}, app: {}})

    # Act
    with caplog.at_level(logging.WARNING):
        resolved = resolve_install_order(config, tmp_path, tmp_path / "work", client)

    # Assert
    assert ids(resolved).count("tool") == 2
    assert len([r for r in caplog.records if "bogusKey" in r.getMessage()]) == 1


def test_resolve_extracts_a_pinned_and_an_unpinned_ref_with_the_same_key_apart(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - "base" 1.0.0 was locked; the "latest" tag now serves 2.0.0.
    - The user lists "base" without a tag (pinned by the lockfile); "other" lists the
      identical string in installsAfter (fetched from the tag).
    Steps:
    1. Resolve the features with the lockfile.
    Post Conditions:
    - The folder of the locked "base" still holds 1.0.0, matching its metadata.
    """
    # Arrange
    base = f"{PREFIX}/base"
    serve(registry, make_tar, "base", tag="latest", version="1.0.0")
    old = registry.pin(f"{base}:latest")
    serve(registry, make_tar, "base", tag="latest", version="2.0.0")
    other = serve(registry, make_tar, "other", installsAfter=[base])
    lock_path = tmp_path / "oshiya-lock.json"
    lock_path.write_text(
        json.dumps({"features": {base: {"resolved": f"{base}@{old}", "integrity": old}}})
    )
    config = DevContainerConfig(image="debian", features={base: {}, other: {}})

    # Act
    resolution = resolve_features(
        config, tmp_path, tmp_path / "work", client, read_lockfile(lock_path)
    )

    # Assert
    locked = next(f for f in resolution.order if f.fetched.ref.raw == base)
    on_disk = json.loads((locked.fetched.path / "devcontainer-feature.json").read_text())
    assert locked.metadata.version == "1.0.0"
    assert on_disk["version"] == "1.0.0"
