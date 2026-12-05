"""Build the feature graph and put it in install order.

Starting from the features in devcontainer.json, each feature is fetched and its
metadata read. Every ``dependsOn`` entry is fetched too, recursively, with the options
the dependent gave it. ``installsAfter`` entries are not added to the graph, but an
OCI target is fetched to read its ids, so renamed targets still match; the entry only
has an effect when a matching feature is in the graph. The result goes to
``compute_install_order``.

``dependsOn`` and ``installsAfter`` keys are read like ``features`` keys, so local
paths are relative to the folder holding devcontainer.json.

With a lockfile, an OCI feature whose key is in it is pulled by the locked manifest
digest instead of by the tag in the key. A feature that is not in the lockfile is
resolved from its tag, with a warning, and a lockfile entry that no feature in the graph
uses is warned about as stale.
"""

import logging
from dataclasses import dataclass, field
from pathlib import Path

from oshiya.parse import DevContainerConfig
from oshiya.parse.models import FeatureOptions
from oshiya.resolve.fetch import FeatureFetchError, FetchedFeature, fetch_feature
from oshiya.resolve.lockfile import LockedFeature, Lockfile, LockfileError
from oshiya.resolve.metadata import FeatureMetadata, FeatureMetadataError, read_metadata
from oshiya.resolve.oci import RegistryClient, RegistryError
from oshiya.resolve.order import (
    NodeId,
    OptionsKey,
    OrderNode,
    SoftDep,
    compute_install_order,
    options_key,
)
from oshiya.resolve.refs import (
    FeatureRef,
    FeatureRefError,
    OciFeatureRef,
    normalize_resource,
    parse_feature_ref,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResolvedFeature:
    """A fetched feature with its metadata and its graph node."""

    fetched: FetchedFeature
    metadata: FeatureMetadata
    node: OrderNode
    locked: LockedFeature | None = None  # the lockfile entry it was pulled by, if any

    @property
    def options(self) -> FeatureOptions:
        """The options as given by the user or the dependent, before defaults."""
        return self.node.options


@dataclass(frozen=True)
class ResolvedKey:
    """One OCI feature key as written (config key or dependsOn entry) and what it resolved to."""

    fetched: FetchedFeature
    metadata: FeatureMetadata
    locked: LockedFeature | None = None  # the lockfile entry it was pulled by, if any


@dataclass(frozen=True)
class Resolution:
    """The resolved feature graph and the install order decided for it."""

    features: dict[NodeId, ResolvedFeature]  # every feature in the graph
    roots: tuple[NodeId, ...]  # the features the user listed, in listed order
    order: tuple[ResolvedFeature, ...]  # install order
    lockfile: Lockfile | None = None  # the lockfile resolved against, if any
    # Every OCI key reached (config keys and dependsOn keys), lower-cased. Two spellings of
    # one artifact are two entries here but one in ``features``.
    keys: dict[str, ResolvedKey] = field(default_factory=dict)


def resolve_features(
    config: DevContainerConfig,
    config_dir: Path,
    work_dir: Path,
    client: RegistryClient | None = None,
    lockfile: Lockfile | None = None,
) -> Resolution:
    """Fetch every feature (and everything they depend on) and decide the install order.

    Raises ``FeatureRefError``, ``FeatureFetchError``, ``RegistryError``,
    ``FeatureMetadataError``, ``FeatureOrderError`` or ``LockfileError``; each message
    names the feature (or the lockfile).
    """
    walker = _Walker(config_dir, work_dir, client or RegistryClient(), lockfile)
    roots = tuple(walker.add(raw, options) for raw, options in config.features.items())
    features = walker.features
    walker.warn_about_stale_lock_entries()

    override = [
        normalize_resource(raw, config_dir) for raw in config.override_feature_install_order or []
    ]
    ordered = compute_install_order([f.node for f in features.values()], override)
    return Resolution(
        features, roots, tuple(features[node.node_id] for node in ordered), lockfile, walker.keys
    )


def resolve_install_order(
    config: DevContainerConfig,
    config_dir: Path,
    work_dir: Path,
    client: RegistryClient | None = None,
) -> list[ResolvedFeature]:
    """The features in install order; see ``resolve_features`` for the full result."""
    return list(resolve_features(config, config_dir, work_dir, client).order)


class _Walker:
    """Walks ``dependsOn`` edges depth-first, collecting each distinct feature once."""

    def __init__(
        self,
        config_dir: Path,
        work_dir: Path,
        client: RegistryClient,
        lockfile: Lockfile | None = None,
    ) -> None:
        self._lockfile = lockfile
        self._lock_used: set[str] = set()  # lockfile keys that a feature in the graph matched
        self._config_dir = config_dir
        self._work_dir = work_dir
        self._client = client
        self._fetched: dict[FeatureRef, FetchedFeature] = {}
        # (key as written, options) -> node id, so a repeated key is not fetched again.
        self._ids: dict[tuple[str, OptionsKey], NodeId] = {}
        self._started: set[NodeId] = set()  # nodes added or being added (cycle guard)
        self._features: dict[NodeId, ResolvedFeature] = {}
        self._keys: dict[str, ResolvedKey] = {}
        self._metadata: dict[Path, FeatureMetadata] = {}  # read once per fetched folder

    @property
    def features(self) -> dict[NodeId, ResolvedFeature]:
        """Every feature added so far, with its dependencies, keyed by node id."""
        return self._features

    @property
    def keys(self) -> dict[str, ResolvedKey]:
        """Every OCI key added so far, lower-cased, with what it resolved to."""
        return self._keys

    def _read_metadata(self, fetched: FetchedFeature, raw: str) -> FeatureMetadata:
        if fetched.path not in self._metadata:
            self._metadata[fetched.path] = read_metadata(fetched.path, raw)
        return self._metadata[fetched.path]

    def add(self, raw: str, options: FeatureOptions) -> NodeId:
        """Fetch ``raw`` and its dependencies; return its node id."""
        memo_key = (raw, options_key(options))
        if memo_key in self._ids:
            return self._ids[memo_key]

        ref = parse_feature_ref(raw, self._config_dir)
        pinned, locked = self._locked(ref)
        fetched = self._fetch(pinned)
        metadata = self._read_metadata(fetched, raw)
        if isinstance(ref, OciFeatureRef):
            self._keys.setdefault(raw.lower(), ResolvedKey(fetched, metadata, locked))
        version = ref.reference if isinstance(ref, OciFeatureRef) else "local"
        node_id = NodeId.of(ref.resource, version, fetched.digest, options)
        self._ids[memo_key] = node_id
        if node_id in self._started:  # a cycle, or the same artifact under another spelling
            return node_id
        self._started.add(node_id)

        depends_on = tuple(
            self.add(dep_raw, dep_options) for dep_raw, dep_options in metadata.depends_on.items()
        )
        installs_after = tuple(self._soft_dep(entry, raw) for entry in metadata.installs_after)
        node = OrderNode(
            resource=ref.resource,
            version=version,
            options=options,
            digest=fetched.digest,
            depends_on=depends_on,
            installs_after=installs_after,
        )
        self._features[node_id] = ResolvedFeature(fetched, metadata, node, locked)
        if metadata.deprecated:
            logger.warning(
                "feature %r is deprecated and will no longer receive updates or support", raw
            )
        return node_id

    def warn_about_stale_lock_entries(self) -> None:
        """Warn about lockfile entries that no feature in the graph uses."""
        if self._lockfile is None:
            return
        for key in self._lockfile.features.keys() - self._lock_used:
            logger.warning(
                "lockfile %s has an entry for %r, which is no longer used by the config "
                "or by any feature's dependsOn; run 'oshiya lock' to refresh it",
                self._lockfile.path,
                key,
            )

    def _locked(self, ref: FeatureRef) -> tuple[FeatureRef, LockedFeature | None]:
        """``ref`` pinned to its locked manifest digest, with the entry; unchanged without one."""
        if self._lockfile is None or not isinstance(ref, OciFeatureRef):
            return ref, None
        key = ref.raw.lower()
        locked = self._lockfile.features.get(key)
        if locked is None:
            logger.warning(
                "feature %r is not in lockfile %s; resolving %r from the registry",
                ref.raw,
                self._lockfile.path,
                ref.reference,
            )
            return ref, None
        if locked.resource != ref.resource:
            raise LockfileError(
                f"lockfile {self._lockfile.path}: entry {key!r} resolves to {locked.resource}, "
                f"but the feature is {ref.resource}; run 'oshiya lock' to refresh it"
            )
        self._lock_used.add(key)
        logger.info(
            "feature %r is locked to %s%s by %s",
            ref.raw,
            locked.digest,
            f" (version {locked.version})" if locked.version else "",
            self._lockfile.path,
        )
        return OciFeatureRef(ref.raw, ref.registry, ref.repository, locked.digest), locked

    def _fetch(self, ref: FeatureRef) -> FetchedFeature:
        if ref not in self._fetched:
            self._fetched[ref] = fetch_feature(ref, self._work_dir, self._client)
        return self._fetched[ref]

    def _soft_dep(self, entry: str, owner: str) -> SoftDep:
        """The resources that satisfy one installsAfter entry.

        Like the CLI, an OCI target is fetched to read its ids, so a target that was
        renamed still matches the new (or an older) name in the same namespace.
        Overrides do not do this: they match the exact resource only.
        """
        try:
            ref = parse_feature_ref(entry, self._config_dir)
        except FeatureRefError as error:
            raise FeatureMetadataError(
                f"feature {owner!r}: bad installsAfter entry: {error}"
            ) from error
        if not isinstance(ref, OciFeatureRef):
            return frozenset({ref.resource})
        try:
            fetched = self._fetch(ref)
        except (FeatureFetchError, RegistryError) as error:
            raise FeatureFetchError(
                f"feature {owner!r}: installsAfter {entry!r} could not be fetched: {error}"
            ) from error
        prefix = ref.resource.rsplit("/", 1)[0]
        aliases = self._read_metadata(fetched, entry).aliases
        return frozenset({ref.resource, *(f"{prefix}/{alias.lower()}" for alias in aliases)})
