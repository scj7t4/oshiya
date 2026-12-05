import io
import json
import logging
from pathlib import Path

import pytest

from oshiya import cli
from oshiya.lock import build_lockfile, write_lockfile
from oshiya.parse import DevContainerConfig
from oshiya.resolve import LockfileError, read_lockfile, resolve_features

from .test_graph import PREFIX, MakeTar, serve

DIGEST = "sha256:" + "a" * 64


def _write(path: Path, features: dict) -> Path:
    path.write_text(json.dumps({"features": features}))
    return path


def _entry(resource: str, digest: str = DIGEST, **extra) -> dict:
    return {"resolved": f"{resource}@{digest}", "integrity": digest, **extra}


def test_read_lockfile_lowercases_keys_and_reads_each_field(tmp_path: Path) -> None:
    """
    Preconditions:
    - A lockfile has an entry with a mixed-case key, a version and a dependsOn list.
    Steps:
    1. Read the lockfile.
    Post Conditions:
    - The key and dependsOn entries are lower-case; resource, digest and version are split out.
    """
    # Arrange
    path = _write(
        tmp_path / "oshiya-lock.json",
        {
            "GHCR.io/O/R/App:1": _entry(
                "ghcr.io/o/r/app", version="1.2.3", dependsOn=["GHCR.io/O/R/Lib:2"]
            )
        },
    )

    # Act
    lockfile = read_lockfile(path)

    # Assert
    entry = lockfile.features["ghcr.io/o/r/app:1"]
    assert (entry.resource, entry.digest, entry.version) == ("ghcr.io/o/r/app", DIGEST, "1.2.3")
    assert entry.depends_on == ("ghcr.io/o/r/lib:2",)


@pytest.mark.parametrize(
    "content",
    ["{not json", "[]", '{"features": []}', '{"features": {"a:1": {}}}',
     '{"features": {"a:1": {"resolved": "ghcr.io/o/r/a:1"}}}',
     '{"features": {"a:1": {"resolved": "ghcr.io/o/r/a@sha256:ab", "dependsOn": "x"}}}'],
)  # fmt: skip
def test_read_lockfile_rejects_malformed_content(content: str, tmp_path: Path) -> None:
    """
    Preconditions:
    - A lockfile whose content is invalid JSON, the wrong shape, or has a bad entry.
    Steps:
    1. Read the lockfile.
    Post Conditions:
    - LockfileError is raised and its message names the file.
    """
    # Arrange
    path = tmp_path / "oshiya-lock.json"
    path.write_text(content)

    # Act / Assert
    with pytest.raises(LockfileError, match=r"oshiya-lock\.json"):
        read_lockfile(path)


def test_read_lockfile_warns_when_integrity_differs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - An entry's integrity differs from the digest in resolved.
    Steps:
    1. Read the lockfile.
    Post Conditions:
    - It is read, and a warning names the entry.
    """
    # Arrange
    entry = _entry("ghcr.io/o/r/a")
    entry["integrity"] = "sha256:" + "b" * 64
    path = _write(tmp_path / "oshiya-lock.json", {"ghcr.io/o/r/a:1": entry})

    # Act
    with caplog.at_level(logging.WARNING):
        lockfile = read_lockfile(path)

    # Assert
    assert "ghcr.io/o/r/a:1" in lockfile.features
    assert "'ghcr.io/o/r/a:1'" in caplog.text
    assert "differs" in caplog.text


def test_resolve_pulls_a_locked_feature_by_its_digest(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - "app:1" currently has a newer manifest than the one the lockfile pins; the old one
      is still served by digest.
    Steps:
    1. Resolve with the lockfile.
    Post Conditions:
    - The old manifest was pulled by digest, and the tag was never requested.
    - The feature keeps the tag as its version.
    """
    # Arrange
    app = serve(registry, make_tar, "app", description="old")
    old = registry.pin(app)
    serve(registry, make_tar, "app", description="new")
    lock = read_lockfile(_write(tmp_path / "oshiya-lock.json", {app: _entry(f"{PREFIX}/app", old)}))
    config = DevContainerConfig(image="debian", features={app: {}})
    registry.calls.clear()

    # Act
    resolution = resolve_features(config, tmp_path, tmp_path / "work", client, lock)

    # Assert
    manifest_calls = [call[1] for call in registry.calls if call[0] == "get_manifest"]
    assert manifest_calls == [f"{PREFIX}/app@{old}"]
    assert [f.node.version for f in resolution.order] == ["1"]


def test_resolve_locks_dependencies_by_the_key_in_depends_on(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - "app" depends on "lib:2"; the lockfile has entries for both.
    Steps:
    1. Resolve with the lockfile.
    Post Conditions:
    - Both were pulled by their locked digests.
    """
    # Arrange
    lib = serve(registry, make_tar, "lib", tag="2")
    lib_digest = registry.pin(lib)
    app = serve(registry, make_tar, "app", dependsOn={lib: {}})
    app_digest = registry.pin(app)
    lock = read_lockfile(
        _write(
            tmp_path / "oshiya-lock.json",
            {app: _entry(f"{PREFIX}/app", app_digest), lib: _entry(f"{PREFIX}/lib", lib_digest)},
        )
    )
    config = DevContainerConfig(image="debian", features={app: {}})
    registry.calls.clear()

    # Act
    resolve_features(config, tmp_path, tmp_path / "work", client, lock)

    # Assert
    pulled = {call[1] for call in registry.calls if call[0] == "get_manifest"}
    assert pulled == {f"{PREFIX}/app@{app_digest}", f"{PREFIX}/lib@{lib_digest}"}


def test_resolve_warns_about_lock_entries_nothing_uses(
    registry, client, make_tar: MakeTar, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - The lockfile has entries for "app:1" (listed) and "gone:1" (no longer listed).
    Steps:
    1. Resolve with the lockfile.
    Post Conditions:
    - One warning names "gone:1" and the lockfile; none names "app:1".
    """
    # Arrange
    app = serve(registry, make_tar, "app")
    digest = registry.pin(app)
    gone = f"{PREFIX}/gone:1"
    lock = read_lockfile(
        _write(
            tmp_path / "oshiya-lock.json",
            {app: _entry(f"{PREFIX}/app", digest), gone: _entry(f"{PREFIX}/gone")},
        )
    )
    config = DevContainerConfig(image="debian", features={app: {}})

    # Act
    with caplog.at_level(logging.WARNING):
        resolve_features(config, tmp_path, tmp_path / "work", client, lock)

    # Assert
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert repr(gone) in warnings[0]
    assert "oshiya-lock.json" in warnings[0]


def test_resolve_warns_and_uses_the_tag_for_a_feature_missing_from_the_lock(
    registry, client, make_tar: MakeTar, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - The lockfile is empty; the config lists "app:1".
    Steps:
    1. Resolve with the lockfile.
    Post Conditions:
    - The feature is pulled by its tag, and a warning names it.
    """
    # Arrange
    app = serve(registry, make_tar, "app")
    lock = read_lockfile(_write(tmp_path / "oshiya-lock.json", {}))
    config = DevContainerConfig(image="debian", features={app: {}})
    registry.calls.clear()

    # Act
    with caplog.at_level(logging.WARNING):
        resolve_features(config, tmp_path, tmp_path / "work", client, lock)

    # Assert
    assert [call[1] for call in registry.calls if call[0] == "get_manifest"] == [app]
    assert repr(app) in caplog.text


def test_resolve_rejects_a_lock_entry_for_a_different_repository(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - The lockfile entry for "app:1" resolves to another repository.
    Steps:
    1. Resolve with the lockfile.
    Post Conditions:
    - LockfileError is raised naming the entry.
    """
    # Arrange
    app = serve(registry, make_tar, "app")
    lock = read_lockfile(_write(tmp_path / "oshiya-lock.json", {app: _entry("ghcr.io/o/r/other")}))
    config = DevContainerConfig(image="debian", features={app: {}})

    # Act / Assert
    with pytest.raises(LockfileError, match=r"ghcr\.io/o/r/other"):
        resolve_features(config, tmp_path, tmp_path / "work", client, lock)


def _config_with_feature(root: Path, key: str) -> Path:
    config = root / ".devcontainer" / "oshiya.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"image": "debian", "features": {key: {}}}))
    return config


def test_inspect_uses_the_lockfile_next_to_the_config(
    registry, client, make_tar: MakeTar, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - oshiya-lock.json sits next to the config and pins "app:1" to an older manifest.
    Steps:
    1. Run "inspect <config>".
    Post Conditions:
    - The exit code is 0 and the pinned digest was pulled, not the tag.
    """
    # Arrange
    app = serve(registry, make_tar, "app")
    old = registry.pin(app)
    serve(registry, make_tar, "app", description="new")
    config = _config_with_feature(tmp_path, app)
    _write(config.parent / "oshiya-lock.json", {app: _entry(f"{PREFIX}/app", old)})
    registry.calls.clear()

    # Act
    with caplog.at_level(logging.INFO):
        code = cli.run(["inspect", str(config)], registry_client=client)

    # Assert
    assert code == 0
    assert [c[1] for c in registry.calls if c[0] == "get_manifest"] == [f"{PREFIX}/app@{old}"]
    assert "Using lockfile" in caplog.text


def test_inspect_lockfile_flag_overrides_the_default_location(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - The config has no lockfile beside it; another file pins "app:1" to an older manifest.
    Steps:
    1. Run "inspect <config> -l <other file>".
    Post Conditions:
    - The exit code is 0 and the pinned digest was pulled.
    """
    # Arrange
    app = serve(registry, make_tar, "app")
    old = registry.pin(app)
    config = _config_with_feature(tmp_path, app)
    other = _write(tmp_path / "other-lock.json", {app: _entry(f"{PREFIX}/app", old)})
    registry.calls.clear()

    # Act
    code = cli.run(["inspect", str(config), "-l", str(other)], registry_client=client)

    # Assert
    assert code == 0
    assert [c[1] for c in registry.calls if c[0] == "get_manifest"] == [f"{PREFIX}/app@{old}"]


def test_inspect_reports_a_missing_lockfile_flag_target(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - --lockfile names a file that does not exist.
    Steps:
    1. Run "inspect <config> --lockfile <missing>".
    Post Conditions:
    - The exit code is 1 and the error names the missing path.
    """
    # Arrange
    config = _config_with_feature(tmp_path, "./app")
    missing = tmp_path / "nope-lock.json"

    # Act
    code = cli.run(["inspect", str(config), "--lockfile", str(missing)])

    # Assert
    assert code == 1
    assert f"lockfile not found: {missing}" in caplog.text


def test_lock_command_ignores_an_existing_lockfile(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - A lockfile pins "app:1" to an older manifest; the tag now serves a newer one.
    Steps:
    1. Run "lock <config>".
    Post Conditions:
    - The rewritten lockfile points at the newer manifest (the tag was resolved afresh).
    """
    # Arrange
    app = serve(registry, make_tar, "app")
    old = registry.pin(app)
    serve(registry, make_tar, "app", description="new")
    config = _config_with_feature(tmp_path, app)
    lock_path = _write(config.parent / "oshiya-lock.json", {app: _entry(f"{PREFIX}/app", old)})

    # Act
    code = cli.run(["lock", str(config)], registry_client=client)

    # Assert
    assert code == 0
    resolved = json.loads(lock_path.read_text())["features"][app]["resolved"]
    assert resolved != f"{PREFIX}/app@{old}"


def test_inspect_prints_a_lockfile_block_when_a_lockfile_is_used(
    registry, client, make_tar: MakeTar, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - The config lists "app:1" (locked, version 1.2.3) and "new:1" (not in the lockfile).
    - The lockfile also has an entry "gone:1" that the config no longer uses.
    Steps:
    1. Run "inspect <config>" and capture the output and the logs.
    Post Conditions:
    - The "Resolved features" block names the lockfile in its header, shows app's locked
      version and digest as from the lockfile, says new is from the registry and not in the
      lockfile, and lists gone as an unused entry.
    - An info log says app is locked.
    """
    # Arrange
    app = serve(registry, make_tar, "app")
    digest = registry.pin(app)
    new = serve(registry, make_tar, "new")
    gone = f"{PREFIX}/gone:1"
    config = tmp_path / ".devcontainer" / "oshiya.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"image": "debian", "features": {app: {}, new: {}}}))
    lock = _write(
        config.parent / "oshiya-lock.json",
        {app: _entry(f"{PREFIX}/app", digest, version="1.2.3"), gone: _entry(f"{PREFIX}/gone")},
    )
    out = io.StringIO()

    # Act
    with caplog.at_level(logging.INFO):
        code = cli.run(["inspect", str(config)], stdout=out, registry_client=client)

    # Assert
    assert code == 0
    report = out.getvalue()
    assert report.split("\n\nDependency tree:")[0] == (
        f"Resolved features (lockfile: {lock}):\n"
        f"  {app}: 1.2.3 {digest} (from lockfile)\n"
        f"  {new}: (from registry; not in lockfile)\n"
        f"  {gone}: unused lockfile entry (no longer in the config)"
    )
    assert f"feature {app!r} is locked to {digest} (version 1.2.3)" in caplog.text


def test_inspect_resolved_features_block_shows_versions_without_a_lockfile(
    registry, client, make_tar: MakeTar, tmp_path: Path
) -> None:
    """
    Preconditions:
    - The config lists one OCI feature whose metadata says version 2.0.0; no lockfile exists.
    Steps:
    1. Run "inspect <config>".
    Post Conditions:
    - The "Resolved features" block is there, without a lockfile path, and shows the
      version as coming from the registry.
    """
    # Arrange
    app = serve(registry, make_tar, "app", version="2.0.0")
    config = _config_with_feature(tmp_path, app)
    out = io.StringIO()

    # Act
    code = cli.run(["inspect", str(config)], stdout=out, registry_client=client)

    # Assert
    assert code == 0
    assert out.getvalue().startswith(f"Resolved features:\n  {app}: 2.0.0 (from registry)\n\n")
    assert "lockfile" not in out.getvalue()


def test_read_lockfile_rejects_keys_that_differ_only_in_case(tmp_path: Path) -> None:
    """
    Preconditions:
    - A lockfile has two entries whose keys differ only in letter case.
    Steps:
    1. Read the lockfile.
    Post Conditions:
    - LockfileError is raised, naming both keys.
    """
    # Arrange
    path = _write(
        tmp_path / "oshiya-lock.json",
        {
            "ghcr.io/o/r/app:1": _entry("ghcr.io/o/r/app"),
            "GHCR.io/o/r/App:1": _entry("ghcr.io/o/r/app"),
        },
    )

    # Act / Assert
    with pytest.raises(LockfileError) as excinfo:
        read_lockfile(path)
    assert "ghcr.io/o/r/app:1" in str(excinfo.value)
    assert "GHCR.io/o/r/App:1" in str(excinfo.value)


def test_two_spellings_of_one_artifact_are_both_locked_and_pinned(
    registry, client, make_tar: MakeTar, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - "utils:2.1" and "utils:2" are tags of the same artifact. The config lists the first;
      "app" depends on the second.
    Steps:
    1. Resolve, build the lockfile, write it, read it back and resolve again with it.
    Post Conditions:
    - The lockfile has entries for both spellings (and app), with the same digest.
    - Resolving with it logs no warning about a missing or unused entry.
    """
    # Arrange
    utils21 = serve(registry, make_tar, "utils", tag="2.1")
    registry.manifests[f"{PREFIX}/utils:2"] = registry.manifests[utils21]
    utils2 = f"{PREFIX}/utils:2"
    app = serve(registry, make_tar, "app", dependsOn={utils2: {}})
    config = DevContainerConfig(image="debian", features={app: {}, utils21: {}})
    registry.pin(utils21)
    registry.pin(app)
    first = resolve_features(config, tmp_path, tmp_path / "work", client)

    # Act
    content = build_lockfile(first)
    path = tmp_path / "oshiya-lock.json"
    write_lockfile(path, content)
    with caplog.at_level(logging.WARNING):
        second = resolve_features(config, tmp_path, tmp_path / "work2", client, read_lockfile(path))

    # Assert
    assert list(content["features"]) == [app, utils2, utils21]
    assert content["features"][utils2]["resolved"] == content["features"][utils21]["resolved"]
    assert content["features"][app]["dependsOn"] == [utils2]
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    assert second.keys[utils2].locked is not None
    assert second.keys[utils21].locked is not None
