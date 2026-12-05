"""Plain-text report of a resolved feature graph, for ``oshiya inspect``.

The report has two parts: the dependency tree, rooted at the features the user
listed, and the install order that was decided. In the tree, ``dependsOn`` children
are the hard dependencies; ``installsAfter`` children appear only when their target
is in the graph (the same rule the ordering uses). A feature that was already printed
is not expanded again.

A "Resolved features" block comes first. It lists every feature, alphabetically, with its
version and where that came from: the lockfile (with the locked digest), the registry (the
tag was resolved), or a local folder. When a lockfile is in use, its path is in the block's
header and entries nothing uses are listed at the end.
"""

from collections.abc import Iterator

from oshiya.resolve import NodeId, OciFeatureRef, Resolution, ResolvedFeature

_BRANCH, _LAST, _PIPE, _GAP = "├── ", "└── ", "│   ", "    "


def format_report(resolution: Resolution) -> str:
    """The resolved features, dependency tree and install order, ending in a newline."""
    lines = [*_resolved_block(resolution), "", "Dependency tree:"]
    seen: set[NodeId] = set()
    for root in resolution.roots:
        lines.extend(_tree(resolution, resolution.features[root], "", "", None, seen))
    lines += ["", "Install order:"]
    width = len(str(len(resolution.order)))
    for position, feature in enumerate(resolution.order, start=1):
        lines.append(f"  {position:>{width}}. {describe(feature)}")
    return "\n".join(lines) + "\n"


def _resolved_block(resolution: Resolution) -> list[str]:
    lockfile = resolution.lockfile
    lines = [
        f"Resolved features (lockfile: {lockfile.path}):" if lockfile else "Resolved features:"
    ]
    # The same keys the walker counted as used when it warned about stale entries.
    used = {key for key, resolved in resolution.keys.items() if resolved.locked}
    for feature in sorted(resolution.order, key=lambda f: f.fetched.ref.raw.lower()):
        ref = feature.fetched.ref
        locked = feature.locked
        version = (locked.version if locked else None) or feature.metadata.version
        text = f"{ref.raw}: {version + ' ' if version else ''}"
        if not isinstance(ref, OciFeatureRef):
            text += "(local)"
        elif locked:
            text += f"{locked.digest} (from lockfile)"
        elif lockfile:
            text += "(from registry; not in lockfile)"
        else:
            text += "(from registry)"
        lines.append(f"  {text}")
    if lockfile:
        lines.extend(
            f"  {key}: unused lockfile entry (no longer in the config)"
            for key in sorted(lockfile.features.keys() - used)
        )
    return lines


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
