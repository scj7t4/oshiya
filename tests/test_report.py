from pathlib import Path

from oshiya.report import format_report
from oshiya.resolve import (
    FetchedFeature,
    OrderNode,
    Resolution,
    ResolvedFeature,
    compute_install_order,
    parse_feature_ref,
)
from oshiya.resolve.metadata import FeatureMetadata


def feature(name: str, options=None, depends_on=(), installs_after=()) -> ResolvedFeature:
    ref = parse_feature_ref(f"ghcr.io/o/r/{name}:1", Path("/config"))
    node = OrderNode(
        resource=ref.resource,
        version="1",
        options=options or {},
        depends_on=tuple(depends_on),
        installs_after=tuple(installs_after),
    )
    return ResolvedFeature(FetchedFeature(ref, Path("/x")), FeatureMetadata(), node)


def resolve(features: list[ResolvedFeature], roots: list[ResolvedFeature]) -> Resolution:
    by_id = {f.node.node_id: f for f in features}
    ordered = compute_install_order([f.node for f in features])
    return Resolution(
        features=by_id,
        roots=tuple(f.node.node_id for f in roots),
        order=tuple(by_id[n.node_id] for n in ordered),
    )


def test_format_report_prints_nested_dependencies_and_install_order() -> None:
    """
    Preconditions:
    - "app" (with options) depends on "lib", which depends on "base"; only "app" is listed.
    Steps:
    1. Format the report.
    Post Conditions:
    - A "Resolved features" block lists all three alphabetically, from the
      registry.
    - The tree nests each dependency under its dependent, marked dependsOn.
    - The options are shown on the feature that has them.
    - The install order is numbered, dependencies first.
    """
    # Arrange
    base = feature("base")
    lib = feature("lib", depends_on=[base.node.node_id])
    app = feature("app", options={"fast": True, "flavor": "x"}, depends_on=[lib.node.node_id])
    resolution = resolve([app, lib, base], roots=[app])

    # Act
    report = format_report(resolution)

    # Assert
    assert report == (
        "Resolved features:\n"
        "  ghcr.io/o/r/app:1: (from registry)\n"
        "  ghcr.io/o/r/base:1: (from registry)\n"
        "  ghcr.io/o/r/lib:1: (from registry)\n"
        "\n"
        "Dependency tree:\n"
        "ghcr.io/o/r/app:1 (fast=true, flavor=x)\n"
        "    └── dependsOn: ghcr.io/o/r/lib:1\n"
        "        └── dependsOn: ghcr.io/o/r/base:1\n"
        "\n"
        "Install order:\n"
        "  1. ghcr.io/o/r/base:1\n"
        "  2. ghcr.io/o/r/lib:1\n"
        "  3. ghcr.io/o/r/app:1 (fast=true, flavor=x)\n"
    )


def test_format_report_shows_installs_after_only_for_installed_targets() -> None:
    """
    Preconditions:
    - "a" installs after "z" (installed) and after "missing" (not in the graph).
    - Both "a" and "z" are listed by the user.
    Steps:
    1. Format the report.
    Post Conditions:
    - "z" is shown under "a" as installsAfter, and "z" at the top level is marked as
      shown above; "missing" does not appear anywhere.
    """
    # Arrange
    z = feature("z")
    a = feature(
        "a", installs_after=[frozenset({z.node.resource}), frozenset({"ghcr.io/o/r/missing"})]
    )
    resolution = resolve([a, z], roots=[a, z])

    # Act
    report = format_report(resolution)

    # Assert
    tree = report.split("\n\nInstall order:")[0].split("\n\n", 1)[1]
    assert tree == (
        "Dependency tree:\n"
        "ghcr.io/o/r/a:1\n"
        "    └── installsAfter: ghcr.io/o/r/z:1\n"
        "ghcr.io/o/r/z:1 (shown above)"
    )
    assert "missing" not in report


def test_format_report_expands_a_shared_dependency_once() -> None:
    """
    Preconditions:
    - "a" and "b" both depend on "common"; both are listed.
    Steps:
    1. Format the report.
    Post Conditions:
    - "common" is expanded under "a" and only marked "shown above" under "b".
    - It appears once in the install order.
    """
    # Arrange
    common = feature("common")
    a = feature("a", depends_on=[common.node.node_id])
    b = feature("b", depends_on=[common.node.node_id])
    resolution = resolve([a, b, common], roots=[a, b])

    # Act
    report = format_report(resolution)

    # Assert
    assert "    └── dependsOn: ghcr.io/o/r/common:1\n" in report
    assert "    └── dependsOn: ghcr.io/o/r/common:1 (shown above)\n" in report
    after_block = report.split("\n\n", 1)[1]
    assert after_block.count("common:1") == 3  # two in the tree, one in the order
