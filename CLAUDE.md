# CLAUDE.md

Guidance for Claude Code when working in this repository.

## What oshiya is

oshiya reads a `devcontainer.json`, takes the base image and the Dev Container
Features it lists, and uses **buildah** to build them into one ready-to-use OCI
image. The goal is to do the feature install work once at build time, so a
container started from the result does not have to.

It supports only **part** of the [Dev Container spec](https://containers.dev/implementors/json_reference/).
Unsupported keys should fail loudly or be warned about explicitly, never
silently ignored, so users know their image may not match what the
devcontainer CLI would produce.

## Scope

### In scope (target)
- `image`: the base image
- `features`: OCI-referenced features (`ghcr.io/owner/repo/feature:version`)
  with their option values
- Feature metadata from `devcontainer-feature.json`: `options` (defaults and
  types), `containerEnv`, `dependsOn`, `installsAfter`
- `overrideFeatureInstallOrder`
- `remoteUser` / `containerUser`, as far as they affect feature install
  (`_REMOTE_USER`, `_CONTAINER_USER` and related env vars)

### Out of scope (for now)
- `dockerComposeFile`, `build.dockerfile` (image-only to start)
- Lifecycle hooks (`postCreateCommand` etc.), because they run at container
  start, not at build time
- `customizations`, `forwardPorts`, mounts, `runArgs`
- Local-path features (`./my-feature`) and tarball-URL features, until OCI
  features work

Update these lists as the supported subset changes.

## How a feature is installed (spec behavior to match)

1. Resolve the OCI ref, pull the feature artifact, and extract its tarball.
2. Read `devcontainer-feature.json`. Merge the user's options over the
   defaults.
3. Pass options to `install.sh` as environment variables: the option name in
   upper case, with characters that are not alphanumeric replaced by `_`.
4. Run `install.sh` as root inside the working container, with the built-in
   `_REMOTE_USER`, `_REMOTE_USER_HOME`, `_CONTAINER_USER` and
   `_CONTAINER_USER_HOME` variables set.
5. Apply the feature's `containerEnv` to the image config (`buildah config --env`).
6. Order installs from `dependsOn` (hard) and `installsAfter` (soft), with
   `overrideFeatureInstallOrder` taking precedence.

Use the official devcontainer CLI's behavior as the reference when the spec
is unclear.

## Stack and tooling

- Python **3.13+** (`requires-python = ">=3.13"`)
- **Poetry** for dependencies and packaging; the virtualenv is in the project
  (`.venv/`) through `poetry.toml`
- **buildah**, called through its CLI with `subprocess`. Do not add a Python
  binding unless there is a clear reason.
- **ruff** for linting and formatting (the devcontainer installs the VS Code
  extension). It runs as a pre-commit hook (`.pre-commit-config.yaml`). When
  you bump ruff in `poetry.lock`, bump the hook's `rev` to the same version.

## Commands

```bash
poetry install                       # set up .venv with dependencies
poetry run pre-commit install        # once per clone: enable the git hook
poetry run pytest                    # run tests
poetry run ruff check .              # lint (config in pyproject.toml)
poetry run ruff format .             # format
poetry run pre-commit run --all-files  # run every hook by hand
poetry run oshiya ...     # run the CLI (once an entry point exists)
```

## Conventions

- Flat layout: the package lives at `oshiya/` in the repo root, not under `src/`.

- Keep the three stages separate and testable on their own:
  1. **parse**: `devcontainer.json` (JSONC: comments and trailing commas are
     allowed) to a typed config model
  2. **resolve**: fetch feature metadata and compute options, env vars and
     install order
  3. **build**: drive buildah (`from`, `copy`, `run`, `config`, `commit`)
- parse and resolve must not need buildah or the network in unit tests. Put
  fixtures under `tests/`.
- Wrap buildah calls in one small module so tests can mock it. Always pass
  argument lists, never `shell=True`.
- Use type hints throughout. Prefer dataclasses or a similar typed model over
  raw dicts after the parse stage.
- Error messages should name the offending key or feature ref.

## Environment notes

- The dev environment is the devcontainer in `.devcontainer/` (Debian trixie,
  Python 3.13, buildah from apt). It runs as `vscode` with passwordless sudo.
- buildah inside a container may need `--storage-driver vfs` and/or
  `--isolation chroot` (or `BUILDAH_ISOLATION=chroot`). Integration tests that
  call real buildah should be marked so they can be skipped where buildah
  cannot run.
