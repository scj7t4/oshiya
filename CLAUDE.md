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
- `features`: OCI-referenced features (`ghcr.io/owner/repo/feature:version`
  or `@sha256:...`) and local-path features (`./my-feature`, relative to
  devcontainer.json), with their option values
- Feature metadata from `devcontainer-feature.json`: `options` (defaults and
  types), `containerEnv`, `dependsOn`, `installsAfter`
- `overrideFeatureInstallOrder`
- Registry authentication: `oshiya login` / `oshiya logout` manage credentials
  in a containers `auth.json` (`--authfile`, else `$REGISTRY_AUTH_FILE`, else
  `~/.config/containers/auth.json`). Pulls use those first, then whatever oras
  finds in `~/.docker/config.json`
- The `devcontainer.metadata` image label (`resolve/label.py`): runtime keys from
  features (`mounts`, `privileged`, `capAdd`, `securityOpt`, `entrypoint`, `init`,
  `customizations`, lifecycle hooks) are recorded in it, appended after any label
  already on the base image, so devcontainer-aware tools apply them when they start
  a container. A plain `podman run` ignores the label. A feature's `containerEnv`
  is not put in the label; it is set on the image with `buildah config --env`
- Lockfiles: `oshiya lock` writes `oshiya-lock.json` next to the config, in the
  devcontainer lockfile format (`docs/devcontainer-lock.md`: lower-cased keys, `version`,
  `resolved` and `integrity` both from the manifest digest, `dependsOn`), for OCI
  features only (`oshiya/lock.py`). `oshiya inspect` reads it (`-l`/`--lockfile`, else the one
  next to the config) through `resolve/lockfile.py` and pulls locked features by their
  digest, logs each pin, shows each feature's version and its source (lockfile or registry) in the
  `Resolved features` block of its output, and warns about features missing from the lockfile and entries nothing uses. The
  `build` uses it the same way. `integrity` is not verified against the bytes
- `oshiya build -t TAG [PATH]`: resolves exactly as `inspect` does (lockfile included),
  then `oshiya/build/` drives buildah: `from`, then per feature in install order a
  `config --env` (its `containerEnv`, `${VAR}` expanded), a `copy` and one `run` of
  `install.sh` (options and `_REMOTE_USER` etc. as env vars, folder removed afterwards), a `config --created-by` (the history line: ref, locked digest, options as given)
  and, for all but the last feature, an untagged `commit` plus a new `from` that image, so
  each feature is one layer (the intermediate images are `rmi`'d at the end, also on failure,
  unless `--keep-on-failure`: then the container, images and failed feature folder stay and the
  log gives the commands to inspect and remove them),
  then `config --annotation org.opencontainers.image.base.name=<image>`, `config --label devcontainer.metadata=...` (appended to the base image's), `config --label
  oshiya.version=<installed version>` (replacing any from the base image) and `commit`.
  Env vars come from `resolve/options.py`. Unit tests use a fake subprocess runner
- `remoteUser` / `containerUser`, as far as they affect feature install
  (`_REMOTE_USER`, `_CONTAINER_USER` and related env vars). Both are in the config model;
  when unset they come from the base image's `devcontainer.metadata` label, then its `USER`,
  then root (`resolve_users` in `build/image.py`). Installs themselves always run as root

### Out of scope (for now)
- `dockerComposeFile`, `build.dockerfile` (image-only to start)
- Lifecycle hooks (`postCreateCommand` etc.), because they run at container
  start, not at build time
- `customizations`, `forwardPorts`, mounts, `runArgs` in devcontainer.json itself
  (the label carries them for features only, for now)
- Tarball-URL features (`https://.../feature.tgz`): rejected with an error
- Deprecated feature forms (bare ids like `node`, absolute paths, GitHub
  release shorthand): rejected with an error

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
- **oras** (the `oras` PyPI package) for pulling feature artifacts from OCI
  registries, wrapped by `oshiya/resolve/oci.py`. It handles tokens, docker
  credentials and redirects, but does **not** verify blob digests: the fetch
  code checks size and sha256 itself.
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
poetry run oshiya login ghcr.io -u USER   # save registry credentials (prompts)
poetry run oshiya logout ghcr.io          # forget them
poetry run oshiya lock [PATH] [-o FILE]  # write oshiya-lock.json next to the config (or to FILE)
poetry run oshiya inspect [PATH] [-l LOCKFILE]  # feature tree and install order (default .devcontainer/oshiya.json)
poetry run oshiya build -t TAG [PATH] [-l LOCKFILE] [--keep-on-failure]  # build the image with buildah
```

## Conventions

- Flat layout: the package lives at `oshiya/` in the repo root, not under `src/`.

- Keep the three stages separate and testable on their own:
  1. **parse**: `devcontainer.json` (JSONC: comments and trailing commas are
     allowed) to a typed config model
  2. **resolve**: fetch feature artifacts (`resolve/refs.py` classifies the
     key, `resolve/oci.py` pulls, `resolve/fetch.py` verifies and extracts),
     then read metadata (`resolve/metadata.py`), follow `dependsOn` recursively
     (`resolve/graph.py`) and compute the install order (`resolve/order.py`, a pure
     function that mirrors the devcontainer CLI); option env vars are in `resolve/options.py`
  3. **build**: `oshiya/build/` drives buildah (`from`, `copy`, `run`, `config`, `commit`)
     through `build/buildah.py`, the only module that starts buildah
- parse and resolve must not need buildah or the network in unit tests. Put
  fixtures under `tests/`.
- **Every test follows Arrange / Act / Assert (required).**
  - Mark each section with a comment: `# Arrange`, `# Act`, `# Assert`. If a
    section is empty (e.g. setup is done entirely by fixtures), keep the
    comment and say so, e.g. `# Arrange: handled by the restore_logging fixture`.
  - The test's docstring describes those three sections in plain English, in
    this format:

    ```python
    def test_log_level_accepts_lowercase_names(monkeypatch):
        """
        Preconditions:
        - Environment variable LOG_LEVEL is set to "debug".
        Steps:
        1. Reload the logging configuration module so it reads LOG_LEVEL.
        Post Conditions:
        - LOG_LEVEL is the upper-case level name "DEBUG".
        """
        # Arrange
        monkeypatch.setenv("LOG_LEVEL", "debug")

        # Act
        importlib.reload(logging_configuration)

        # Assert
        assert logging_configuration.LOG_LEVEL == "DEBUG"
    ```

    - **Preconditions**: the state the Arrange section sets up, including
      state that fixtures provide.
    - **Steps**: a numbered list of what the Act section does.
    - **Post Conditions**: what the Assert section checks.
  - For parametrized tests, describe the parameters in general terms (e.g.
    "LOG_LEVEL is set to the raw value") rather than one specific case.
- Tests that call `setup_logger()` (including through `main()`) must use the
  `restore_logging` fixture from `tests/conftest.py`. Otherwise they strip the
  handlers pytest uses to capture logs.
- The CLI (`oshiya/cli.py`) uses argparse subcommands; `cli.run(argv, ...)`
  takes its input sources (stdin, prompts) as parameters so tests can supply
  them. Never accept passwords as command-line arguments.
- Wrap buildah calls in one small module so tests can mock it. Always pass
  argument lists, never `shell=True`.
- Use type hints throughout. Prefer dataclasses or a similar typed model over
  raw dicts after the parse stage.
- Error messages should name the offending key or feature ref.

## Environment notes

- The dev environment is the devcontainer in `.devcontainer/` (Debian trixie,
  Python 3.13, buildah from apt). It runs as `vscode` with passwordless sudo.
- buildah inside a container may need `--storage-driver vfs` and/or
  `--isolation chroot` (or `BUILDAH_ISOLATION=chroot`). `tests/build/test_integration.py`
  builds a local feature on alpine with real buildah (needs network for the base image;
  it defaults to chroot isolation and the vfs driver). Mark integration tests
  that call real buildah with `@pytest.mark.buildah`, and skip them with
  `pytest -m "not buildah"`.
