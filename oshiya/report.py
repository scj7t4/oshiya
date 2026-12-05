"""Plain-text report of a resolved feature graph, for ``oshiya inspect``.

The report has two parts: the dependency tree, rooted at the features the user
listed, and the install order that was decided. In the tree, ``dependsOn`` children
are the hard dependencies; ``installsAfter`` children appear only when their target
is in the graph (the same rule the ordering uses). A feature that was already printed
is not expanded again.
"""

from collections.abc import Iterator

from oshiya.resolve import NodeId, Resolution, ResolvedFeature

_BRANCH, _LAST, _PIPE, _GAP = "├── ", "└── ", "│   ", "    "


def format_report(resolution: Resolution) -> str:
    """The dependency tree and install order, as text ending in a newline."""
    lines = ["Dependency tree:"]
    seen: set[NodeId] = set()
    for root in resolution.roots:
        lines.extend(_tree(resolution, resolution.features[root], "", "", None, seen))
    lines += ["", "Install order:"]
    width = len(str(len(resolution.order)))
    for position, feature in enumerate(resolution.order, start=1):
        lines.append(f"  {position:>{width}}. {describe(feature)}")
    return "\n".join(lines) + "\n"


def describe(feature: ResolvedFeature) -> str:
    """The feature as the user wrote it, with the options it was given."""
    options = ", ".join(
        f"{key}={str(value).lower() if isinstance(value, bool) else value}"
        for key, value in sorted(feature.options.items())
    )
    return f"{feature.fetched.ref.raw} ({options})" if options else feature.fetched.ref.raw


def _tree(
    resolution: Resolution,
    feature: ResolvedFeature,
    indent: str,
    connector: str,
    kind: str | None,
    seen: set[NodeId],
) -> Iterator[str]:
    node_id = feature.node.node_id
    prefix = f"{kind}: " if kind else ""
    if node_id in seen:
        yield f"{indent}{connector}{prefix}{describe(feature)} (shown above)"
        return
    seen.add(node_id)
    yield f"{indent}{connector}{prefix}{describe(feature)}"

    children = list(_children(resolution, feature))
    child_indent = indent + (_GAP if connector in ("", _LAST) else _PIPE)
    for index, (child_kind, child) in enumerate(children):
        last = index == len(children) - 1
        yield from _tree(
            resolution, child, child_indent, _LAST if last else _BRANCH, child_kind, seen
        )


def _children(
    resolution: Resolution, feature: ResolvedFeature
) -> Iterator[tuple[str, ResolvedFeature]]:
    node = feature.node
    for dependency in node.depends_on:
        yield "dependsOn", resolution.features[dependency]
    reported: set[NodeId] = set()
    for soft in node.installs_after:
        for other in resolution.features.values():
            other_id = other.node.node_id
            if (
                other_id != node.node_id
                and other.node.resource in soft
                and other_id not in reported
            ):
                reported.add(other_id)
                yield "installsAfter", other
