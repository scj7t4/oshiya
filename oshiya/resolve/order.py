"""Feature install order, following the devcontainer CLI (``computeDependsOnInstallationOrder``).

The input is the complete feature graph: the features the user listed plus every
feature pulled in through ``dependsOn``, already fetched and with metadata read.
Building that graph needs the network, so it is a separate step; this module is pure.

Rules:

- ``dependsOn`` is a hard edge to a specific feature (same artifact and options).
- ``installsAfter`` is a soft edge matched on the version-free resource only. It is
  dropped when nothing in the graph matches. Each entry is a ``SoftDep``: the set of
  resources that satisfy it, which is the target's own resource plus its ids
  (``currentId``/``id`` and ``legacyIds``) in the same registry and namespace.
- ``overrideFeatureInstallOrder`` gives the first entry the highest priority
  (``len - index``). Entries match the exact resource only, with no ids, as in the CLI.
  Priority never lets a feature jump ahead of its dependencies.
- Installs run in rounds. Each round takes the features whose edges are all
  satisfied, keeps only those at the highest priority, and sorts them by resource,
  tag, then options so the result is stable.

Not implemented: the CLI also treats two nodes as the same feature when their ids
overlap through ``legacyIds``; here only the same artifact and options are equal.
"""

import logging
from collections.abc import Hashable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from oshiya.parse.models import FeatureOptions
from oshiya.resolve.refs import parse_feature_ref

logger = logging.getLogger(__name__)

type NodeId = tuple[str, str, tuple[tuple[str, str], ...]]
type SoftDep = frozenset[str]  # resources that satisfy one installsAfter entry


class FeatureOrderError(Exception):
    """The install order cannot be computed; the message names the features involved."""


def options_key(options: FeatureOptions) -> tuple[tuple[str, str], ...]:
    """Options as a sorted, hashable tuple (booleans become ``"true"``/``"false"``)."""
    return tuple(
        sorted((k, str(v).lower() if isinstance(v, bool) else v) for k, v in options.items())
    )


@dataclass(frozen=True)
class OrderNode:
    """One feature to install, reduced to what ordering needs.

    ``resource`` is the version-free reference (``registry/repo/id`` or an absolute
    local path). ``version`` is the tag or digest as written, ``digest`` the resolved
    manifest digest when known. ``depends_on`` holds the ``node_id`` of each hard
    dependency; ``installs_after`` holds one ``SoftDep`` per soft dependency.
    """

    resource: str
    version: str
    options: FeatureOptions = field(default_factory=dict, hash=False)
    digest: str | None = None
    depends_on: tuple[NodeId, ...] = ()
    installs_after: tuple[SoftDep, ...] = ()

    @property
    def node_id(self) -> NodeId:
        """Two nodes with the same id are the same install (the CLI's ``equals``)."""
        return (self.resource, self.digest or self.version, options_key(self.options))

    @property
    def label(self) -> str:
        return f"{self.resource}:{self.version}"

    def _sort_key(self) -> tuple[Hashable, ...]:
        # Mirrors the CLI's compareTo: resource, tag, options (fewer first), digest.
        opts = options_key(self.options)
        return (self.resource, self.version, len(opts), opts, self.digest or "")


def normalize_resource(raw: str, config_dir: Path) -> str:
    """Turn a features key, installsAfter entry or override entry into a resource."""
    return parse_feature_ref(raw, config_dir).resource


def compute_install_order(
    nodes: Sequence[OrderNode], override: Sequence[str] = ()
) -> list[OrderNode]:
    """Return ``nodes`` in install order.

    ``override`` is ``overrideFeatureInstallOrder`` as resources (see
    ``normalize_resource``). Duplicate nodes (same ``node_id``) install once.
    Raises ``FeatureOrderError`` for a missing hard dependency or a cycle.
    """
    worklist = list({n.node_id: n for n in reversed(nodes)}.values())[::-1]
    known = {n.node_id for n in worklist}
    for node in worklist:
        for dep in node.depends_on:
            if dep not in known:
                raise FeatureOrderError(
                    f"feature {node.label!r} depends on {dep[0]!r}, which is not in the graph"
                )

    resources = {n.resource for n in worklist}
    soft = {n.node_id: _present_soft_deps(n, resources) for n in worklist}
    priority = _priorities(worklist, override)

    order: list[OrderNode] = []
    installed_ids: set[NodeId] = set()
    installed_resources: set[str] = set()
    while worklist:
        ready = [
            n
            for n in worklist
            if all(d in installed_ids for d in n.depends_on)
            and all(dep & installed_resources for dep in soft[n.node_id])
        ]
        if not ready:
            remaining = ", ".join(n.label for n in worklist)
            raise FeatureOrderError(f"circular dependency among features: {remaining}")
        top = max(priority[n.node_id] for n in ready)
        batch = sorted((n for n in ready if priority[n.node_id] == top), key=OrderNode._sort_key)
        batch_ids = {n.node_id for n in batch}
        worklist = [n for n in worklist if n.node_id not in batch_ids]
        order.extend(batch)
        installed_ids |= batch_ids
        installed_resources |= {n.resource for n in batch}
    return order


def _present_soft_deps(node: OrderNode, resources: set[str]) -> tuple[SoftDep, ...]:
    kept = []
    for dep in node.installs_after:
        if dep & resources:
            kept.append(dep)
        else:
            logger.info(
                "installsAfter %s of %s is not being installed; ignoring",
                " / ".join(sorted(dep)),
                node.label,
            )
    return tuple(kept)


def _priorities(nodes: Sequence[OrderNode], override: Sequence[str]) -> dict[NodeId, int]:
    priority = {n.node_id: 0 for n in nodes}
    resources = {n.resource for n in nodes}
    total = len(override)
    for index, resource in enumerate(override):
        if resource not in resources:
            # The CLI ignores this silently; we warn so a typo does not go unnoticed.
            logger.warning("overrideFeatureInstallOrder entry %r is not being installed", resource)
            continue
        for node in nodes:
            if node.resource == resource:
                priority[node.node_id] = max(priority[node.node_id], total - index)
    return priority
