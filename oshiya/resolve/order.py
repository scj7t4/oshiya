"""Feature install order, following the devcontainer CLI (``computeDependsOnInstallationOrder``).

The input is the complete feature graph: the features the user listed plus every
feature pulled in through ``dependsOn``, already fetched and with metadata read.
Building that graph needs the network, so it is a separate step; this module is pure.

Rules:

- ``dependsOn`` is a hard edge to a specific feature (same artifact and options).
- ``installsAfter`` is a soft edge matched on the version-free resource only. Each
  entry is a ``SoftDep``: the set of resources that satisfy it, which is the target's
  own resource plus its ids (``currentId``/``id`` and ``legacyIds``) in the same
  registry and namespace. The entry is satisfied once any resource in the set has
  been installed. It is dropped when nothing in the graph matches. A feature that
  names itself, with nothing else to satisfy the entry, is an error, as is a
  ``dependsOn`` on itself.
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
from typing import Self

from oshiya.parse.models import FeatureOptions

logger = logging.getLogger(__name__)

type OptionsKey = tuple[tuple[str, str], ...]
type SoftDep = frozenset[str]  # the resources, any one of which satisfies an installsAfter entry


class FeatureOrderError(Exception):
    """The install order cannot be computed; the message names the features involved."""


def options_key(options: FeatureOptions) -> OptionsKey:
    """Options as a sorted, hashable tuple (booleans become ``"true"``/``"false"``)."""
    return tuple(
        sorted((k, str(v).lower() if isinstance(v, bool) else v) for k, v in options.items())
    )


@dataclass(frozen=True)
class NodeId:
    """What makes two nodes the same install (the CLI's ``equals``).

    ``revision`` is the resolved digest when known, else the tag as written.
    """

    resource: str
    revision: str
    options: OptionsKey

    @classmethod
    def of(cls, resource: str, version: str, digest: str | None, options: FeatureOptions) -> Self:
        return cls(resource, digest or version, options_key(options))


@dataclass(frozen=True)
class OrderNode:
    """One feature to install, reduced to what ordering needs.

    ``resource`` is the version-free reference (``registry/repo/id`` or an absolute
    local path). ``version`` is the tag or digest as written, ``digest`` the resolved
    layer digest when known. ``depends_on`` holds the ``node_id`` of each hard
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
        return NodeId.of(self.resource, self.version, self.digest, self.options)

    @property
    def label(self) -> str:
        """``resource:version``, plus the options when there are any, for messages."""
        text = f"{self.resource}:{self.version}"
        if not self.options:
            return text
        return f"{text} ({', '.join(f'{k}={v}' for k, v in sorted(self.options.items()))})"


def _sort_key(node: OrderNode) -> tuple[Hashable, ...]:
    # Mirrors the CLI's compareTo: resource, tag, options (fewer first), digest.
    opts = options_key(node.options)
    return (node.resource, node.version, len(opts), opts, node.digest or "")


def compute_install_order(
    nodes: Sequence[OrderNode], override: Sequence[str] = ()
) -> list[OrderNode]:
    """Return ``nodes`` in install order.

    ``override`` is ``overrideFeatureInstallOrder`` as resources (see
    ``normalize_resource``). Duplicate nodes (same ``node_id``) install once.
    Raises ``FeatureOrderError`` for a missing hard dependency, a feature that depends
    on or installs after only itself, or a cycle.
    """
    unique: dict[NodeId, OrderNode] = {}
    for node in nodes:
        unique.setdefault(node.node_id, node)  # the first of any duplicates wins
    worklist = list(unique.values())
    for node in worklist:
        for dep in node.depends_on:
            if dep == node.node_id:
                raise FeatureOrderError(f"feature {node.label!r} depends on itself")
            if dep not in unique:
                raise FeatureOrderError(
                    f"feature {node.label!r} depends on {dep.resource}:{dep.revision}, "
                    "which is not in the graph"
                )

    resources = {n.resource for n in worklist}
    soft = {n.node_id: _present_soft_deps(n, worklist) for n in worklist}
    priority = _priorities(resources, override)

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
            raise FeatureOrderError(
                f"circular dependency; these features cannot be ordered: {remaining}"
            )
        top = max(priority.get(n.resource, 0) for n in ready)
        batch = sorted((n for n in ready if priority.get(n.resource, 0) == top), key=_sort_key)
        batch_ids = {n.node_id for n in batch}
        worklist = [n for n in worklist if n.node_id not in batch_ids]
        order.extend(batch)
        installed_ids |= batch_ids
        installed_resources |= {n.resource for n in batch}
    return order


def _present_soft_deps(node: OrderNode, nodes: Sequence[OrderNode]) -> tuple[SoftDep, ...]:
    """The node's soft dependencies that something in the graph can satisfy.

    Entries nothing matches are dropped. An entry that only the node itself matches
    raises ``FeatureOrderError``. Another install of the same resource (with other
    options) counts as something else.
    """
    others = {n.resource for n in nodes if n.node_id != node.node_id}
    kept = []
    for dep in node.installs_after:
        if dep & others:
            kept.append(dep)
        elif node.resource in dep:
            raise FeatureOrderError(
                f"feature {node.label!r} lists itself in installsAfter ({node.resource})"
            )
        else:
            logger.info(
                "installsAfter %s of %s is not being installed; ignoring",
                " / ".join(sorted(dep)),
                node.label,
            )
    return tuple(kept)


def _priorities(resources: set[str], override: Sequence[str]) -> dict[str, int]:
    """Priority per overridden resource: the first entry gets ``len(override)``."""
    priority: dict[str, int] = {}
    for index, resource in enumerate(override):
        if resource not in resources:
            # The CLI ignores this silently; we warn so a typo does not go unnoticed.
            logger.warning("overrideFeatureInstallOrder entry %r is not being installed", resource)
            continue
        priority.setdefault(resource, len(override) - index)  # a repeated entry keeps its first
    return priority
