import logging

import pytest

from oshiya.resolve.order import FeatureOrderError, OrderNode, compute_install_order


def node(name: str, version: str = "1", **kwargs) -> OrderNode:
    return OrderNode(resource=f"ghcr.io/o/{name}", version=version, **kwargs)


def names(order: list[OrderNode]) -> list[str]:
    return [n.resource.rsplit("/", 1)[-1] for n in order]


def test_independent_features_are_sorted_by_resource() -> None:
    """
    Preconditions:
    - Three features with no edges, given out of alphabetical order.
    Steps:
    1. Compute the install order.
    Post Conditions:
    - The features are ordered by resource, whatever order they were listed in.
    """
    # Arrange
    nodes = [node("c"), node("a"), node("b")]

    # Act
    order = compute_install_order(nodes)

    # Assert
    assert names(order) == ["a", "b", "c"]


def test_depends_on_installs_dependency_first() -> None:
    """
    Preconditions:
    - Feature "a" depends on feature "z", which sorts later alphabetically.
    Steps:
    1. Compute the install order.
    Post Conditions:
    - "z" is installed before "a".
    """
    # Arrange
    z = node("z")
    a = node("a", depends_on=(z.node_id,))

    # Act
    order = compute_install_order([a, z])

    # Assert
    assert names(order) == ["z", "a"]


def test_installs_after_orders_only_when_target_is_present() -> None:
    """
    Preconditions:
    - "a" installs after "z" (present) and after "missing" (not in the graph).
    Steps:
    1. Compute the install order.
    Post Conditions:
    - "z" comes before "a", and the missing target does not cause an error.
    """
    # Arrange
    z = node("z")
    a = node("a", installs_after=(frozenset({z.resource}), frozenset({"ghcr.io/o/missing"})))

    # Act
    order = compute_install_order([a, z])

    # Assert
    assert names(order) == ["z", "a"]


def test_installs_after_ignores_version_of_target() -> None:
    """
    Preconditions:
    - "a" installs after the resource of "z", which is listed with tag "2".
    Steps:
    1. Compute the install order.
    Post Conditions:
    - "z" still comes first: installsAfter matches on resource, not tag.
    """
    # Arrange
    z = node("z", version="2")
    a = node("a", installs_after=(frozenset({z.resource}),))

    # Act
    order = compute_install_order([a, z])

    # Assert
    assert names(order) == ["z", "a"]


def test_installs_after_is_satisfied_by_any_resource_in_the_set() -> None:
    """
    Preconditions:
    - "a" installs after a target known under two resources (its old and new name).
    - Only the feature under the new name is in the graph.
    Steps:
    1. Compute the install order.
    Post Conditions:
    - The feature under the new name is installed before "a", though "a" is
      alphabetically first.
    """
    # Arrange
    new = node("new")
    a = node("a", installs_after=(frozenset({"ghcr.io/o/old", new.resource}),))

    # Act
    order = compute_install_order([a, new])

    # Assert
    assert names(order) == ["new", "a"]


def test_override_gives_earlier_entries_priority() -> None:
    """
    Preconditions:
    - Features a, b, c with no edges; override lists c then b.
    Steps:
    1. Compute the install order with the override.
    Post Conditions:
    - c, b, a: overridden features first in override order, then the rest.
    """
    # Arrange
    nodes = [node("a"), node("b"), node("c")]
    override = [nodes[2].resource, nodes[1].resource]

    # Act
    order = compute_install_order(nodes, override)

    # Assert
    assert names(order) == ["c", "b", "a"]


def test_override_cannot_jump_ahead_of_dependency() -> None:
    """
    Preconditions:
    - "a" depends on "b"; the override puts "a" first.
    Steps:
    1. Compute the install order with the override.
    Post Conditions:
    - "b" is still installed before "a".
    """
    # Arrange
    b = node("b")
    a = node("a", depends_on=(b.node_id,))

    # Act
    order = compute_install_order([a, b], [a.resource])

    # Assert
    assert names(order) == ["b", "a"]


def test_override_entry_not_in_graph_warns(caplog: pytest.LogCaptureFixture) -> None:
    """
    Preconditions:
    - One feature; the override names a resource that is not installed.
    Steps:
    1. Compute the install order.
    Post Conditions:
    - The order is unchanged and a warning names the unknown entry.
    """
    # Arrange
    nodes = [node("a")]

    # Act
    with caplog.at_level(logging.WARNING):
        order = compute_install_order(nodes, ["ghcr.io/o/typo"])

    # Assert
    assert names(order) == ["a"]
    assert "ghcr.io/o/typo" in caplog.text


def test_same_feature_with_different_options_installs_twice() -> None:
    """
    Preconditions:
    - Two nodes with the same resource and tag but different options.
    Steps:
    1. Compute the install order.
    Post Conditions:
    - Both are kept, the one with fewer options first.
    """
    # Arrange
    plain = node("a")
    tuned = node("a", options={"x": "1"})

    # Act
    order = compute_install_order([tuned, plain])

    # Assert
    assert order == [plain, tuned]


def test_duplicate_nodes_install_once() -> None:
    """
    Preconditions:
    - The same feature appears twice (as a user feature and as a dependency).
    Steps:
    1. Compute the install order.
    Post Conditions:
    - It appears once.
    """
    # Arrange
    nodes = [node("a"), node("a")]

    # Act
    order = compute_install_order(nodes)

    # Assert
    assert names(order) == ["a"]


def test_cycle_raises_naming_the_features() -> None:
    """
    Preconditions:
    - "a" and "b" depend on each other.
    Steps:
    1. Compute the install order.
    Post Conditions:
    - FeatureOrderError is raised and names both features.
    """
    # Arrange
    a_id, b_id = node("a").node_id, node("b").node_id  # ids ignore edges
    a = node("a", depends_on=(b_id,))
    b = node("b", depends_on=(a_id,))

    # Act / Assert
    with pytest.raises(FeatureOrderError, match=r"o/a:1.*o/b:1"):
        compute_install_order([a, b])


def test_installs_after_cycle_raises() -> None:
    """
    Preconditions:
    - "a" and "b" each list the other in installsAfter.
    Steps:
    1. Compute the install order.
    Post Conditions:
    - FeatureOrderError is raised.
    """
    # Arrange
    a = node("a", installs_after=(frozenset({"ghcr.io/o/b"}),))
    b = node("b", installs_after=(frozenset({"ghcr.io/o/a"}),))

    # Act / Assert
    with pytest.raises(FeatureOrderError, match="circular"):
        compute_install_order([a, b])


def test_missing_hard_dependency_raises() -> None:
    """
    Preconditions:
    - "a" depends on a node that is not in the graph.
    Steps:
    1. Compute the install order.
    Post Conditions:
    - FeatureOrderError names the missing dependency.
    """
    # Arrange
    a = node("a", depends_on=(node("gone").node_id,))

    # Act / Assert
    with pytest.raises(FeatureOrderError, match=r"ghcr\.io/o/gone"):
        compute_install_order([a])


@pytest.mark.parametrize("target", [{"ghcr.io/o/a"}, {"ghcr.io/o/a", "ghcr.io/o/old"}])
def test_installs_after_only_itself_raises(target: set[str]) -> None:
    """
    Preconditions:
    - "a" has an installsAfter entry that only "a" itself can satisfy: its own
      resource alone, or its own resource plus an old name that is not installed.
    Steps:
    1. Compute the install order.
    Post Conditions:
    - FeatureOrderError says the feature lists itself in installsAfter.
    """
    # Arrange
    a = node("a", installs_after=(frozenset(target),))

    # Act / Assert
    with pytest.raises(FeatureOrderError, match=r"o/a:1.*lists itself in installsAfter"):
        compute_install_order([a, node("b")])


def test_installs_after_set_naming_itself_and_another_feature_is_satisfied_by_the_other() -> None:
    """
    Preconditions:
    - "b" has an installsAfter entry holding its own resource and "c"'s; "c" is installed.
    Steps:
    1. Compute the install order.
    Post Conditions:
    - No error: "b" is installed after "c", though "b" sorts first.
    """
    # Arrange
    b = node("b", installs_after=(frozenset({"ghcr.io/o/b", "ghcr.io/o/c"}),))
    c = node("c")

    # Act
    order = compute_install_order([b, c])

    # Assert
    assert names(order) == ["c", "b"]


def test_installs_after_own_resource_is_satisfied_by_another_install_of_it() -> None:
    """
    Preconditions:
    - "a" is listed twice with different options; the tuned one installs after "a".
    Steps:
    1. Compute the install order.
    Post Conditions:
    - No error: the tuned install waits for the plain one, which is a different install.
    """
    # Arrange
    plain = node("a")
    tuned = node("a", options={"x": "1"}, installs_after=(frozenset({"ghcr.io/o/a"}),))

    # Act
    order = compute_install_order([tuned, plain])

    # Assert
    assert order == [plain, tuned]


def test_installs_after_target_installed_twice_waits_for_both() -> None:
    """
    Preconditions:
    - "a" is listed twice with different options; "b" installs after "a".
    Steps:
    1. Compute the install order.
    Post Conditions:
    - "b" is installed after both "a" nodes and nothing is reported as circular.
    """
    # Arrange
    plain, tuned = node("a"), node("a", options={"x": "1"})
    b = node("b", installs_after=(frozenset({plain.resource}),))

    # Act
    order = compute_install_order([b, tuned, plain])

    # Assert
    assert order == [plain, tuned, b]


def test_depends_on_itself_raises() -> None:
    """
    Preconditions:
    - "a" lists its own node id in dependsOn.
    Steps:
    1. Compute the install order.
    Post Conditions:
    - FeatureOrderError says the feature depends on itself, not just "circular".
    """
    # Arrange
    a = node("a")
    a = node("a", depends_on=(a.node_id,))

    # Act / Assert
    with pytest.raises(FeatureOrderError, match=r"o/a:1.*depends on itself"):
        compute_install_order([a])


def test_repeated_override_entry_keeps_its_first_priority() -> None:
    """
    Preconditions:
    - Features a, b, c; the override lists c, b, then c again.
    Steps:
    1. Compute the install order with the override.
    Post Conditions:
    - c is still ahead of b: the repeat does not change the first entry's priority.
    """
    # Arrange
    nodes = [node("a"), node("b"), node("c")]
    override = [nodes[2].resource, nodes[1].resource, nodes[2].resource]

    # Act
    order = compute_install_order(nodes, override)

    # Assert
    assert names(order) == ["c", "b", "a"]


def test_same_artifact_with_different_digests_is_not_a_duplicate() -> None:
    """
    Preconditions:
    - Two nodes with the same resource, tag and options but different digests.
    Steps:
    1. Compute the install order.
    Post Conditions:
    - Both are kept, ordered by digest.
    """
    # Arrange
    first = node("a", digest="sha256:" + "1" * 64)
    second = node("a", digest="sha256:" + "2" * 64)

    # Act
    order = compute_install_order([second, first])

    # Assert
    assert order == [first, second]
