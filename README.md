# Oshiya

Oshiya is a tool for packing devcontainer features into a single image. This enables you
to ship a development environment built of out devcontainer features as a single pre-built
bundle, saving start up time.

oshiya reads a `oshiya.json`, which is a subset of `devcontainer.json`, takes the base image and the
[Dev Container Features](https://containers.dev/implementors/features/) it lists, and
uses [buildah](https://buildah.io) to build them into one ready-to-use OCI image. The
feature install work happens once at build time, so a container started from the
result does not have to repeat it.

## AI Disclosure

Code in this repository was largely authored by Claude Code.

## `oshiya.json`

oshiya supports only part of the [Dev Container spec](https://containers.dev/implementors/json_reference/).
Unsupported keys are rejected with an error, so your image never silently differs from
what the devcontainer CLI would produce.

In `oshiya.json`:

| Key | Notes |
| --- | --- |
| `image` | The base image. |
| `features` | OCI refs (by tag or `@sha256:` digest) and local `./path` features, with their options. |
| `overrideFeatureInstallOrder` | Takes precedence over `dependsOn` and `installsAfter`. |
| `remoteUser`, `containerUser` | Used for `_REMOTE_USER` and `_CONTAINER_USER` during feature installs. Default to the base image's setting, then root. |

In each feature's `devcontainer-feature.json`:

| Key | Notes |
| --- | --- |
| `options` | Defaults and types (string, boolean). |
| `containerEnv` | Set on the image with `buildah config --env`. |
| `dependsOn`, `installsAfter` | Determine the install order. |
| `mounts`, `privileged`, `capAdd`, `securityOpt`, `entrypoint`, `init`, `customizations`, lifecycle hooks | Recorded in the `devcontainer.metadata` image label for devcontainer-aware tools. A plain `podman run` ignores them. |

Lockfiles (`oshiya-lock.json`, in the devcontainer lockfile format) are supported for OCI features.

## Usage

Requires Python 3.13+, Poetry and buildah.

```bash
poetry install
poetry run oshiya --help
```

Every command that takes `[config]` defaults to `.devcontainer/oshiya.json`. See
`examples/` for sample configs.

Inside a container, buildah may need `BUILDAH_ISOLATION=chroot STORAGE_DRIVER=vfs`.

### Container image

Each tagged release (`vX.Y.Z`) publishes an image with oshiya and buildah installed to
the GitHub Container Registry, next to the wheel on the
[releases page](https://github.com/scj7t4/oshiya/releases):

```
ghcr.io/scj7t4/oshiya:X.Y.Z    # an exact release
ghcr.io/scj7t4/oshiya:X.Y      # the latest patch of a minor version
ghcr.io/scj7t4/oshiya:latest   # the latest release
```

The image is linux/amd64
only. It runs as the non-root user `oshiya`, with netavark installed and the vfs storage
driver set in that user's `storage.conf`. The entrypoint is `oshiya`, and it sets
`BUILDAH_ISOLATION=chroot`. For example (building inside a container may need `--privileged` or
extra capabilities, depending on the host):

```bash
podman run --rm --privileged -v "$PWD":/workspace ghcr.io/scj7t4/oshiya:latest \
  build -t my-dev-env
```

### Registry credentials

`login` and `logout` manage a containers `auth.json`. Commands that pull features
(`lock`, `inspect`, `build`) read credentials from `--authfile`, else
`$REGISTRY_AUTH_FILE`, else `~/.config/containers/auth.json`, then fall back to
whatever is in `~/.docker/config.json`. All five commands accept `--authfile`.

### `oshiya login REGISTRY`

Checks the credentials against the registry, then saves them for later pulls.

| Option | Description |
| --- | --- |
| `-u`, `--username USERNAME` | User name. Prompted for if omitted. |
| `--password-stdin` | Read the password or token from standard input instead of prompting. |

```bash
oshiya login ghcr.io -u USER
echo "$TOKEN" | oshiya login ghcr.io -u USER --password-stdin
```

### `oshiya logout REGISTRY`

Removes the registry's saved credentials.

```bash
oshiya logout ghcr.io
```

### `oshiya lock [config]`

Fetches every OCI feature in the config, and the features they depend on, and writes
a lockfile in the devcontainer lockfile format. By default it is `oshiya-lock.json` next
to the config. Local `./path` features are not locked.

| Option | Description |
| --- | --- |
| `-o`, `--output FILE` | Write the lockfile to `FILE` instead. Missing folders are created. Pass the file to `inspect` and `build` with `--lockfile`, since they only look next to the config by default. |

```bash
oshiya lock                                  # .devcontainer/oshiya.json
oshiya lock path/to/oshiya.json              # writes path/to/oshiya-lock.json
oshiya lock path/to/oshiya.json -o locks/app.json
```

### `oshiya inspect [config]`

Fetches every feature, then prints the dependency tree and the install order oshiya
would use. It shows each feature's version and whether it came from the lockfile or the
registry, and warns about features missing from the lockfile and lockfile entries
nothing uses. Nothing is built.

| Option | Description |
| --- | --- |
| `-l`, `--lockfile LOCKFILE` | Lockfile to resolve versions from. Default: `oshiya-lock.json` next to the config, if there is one. |

```bash
oshiya inspect
oshiya inspect path/to/oshiya.json -l path/to/oshiya-lock.json
```

### `oshiya build -t TAG [config]`

Resolves the features exactly as `inspect` does (lockfile included), then uses buildah to
start from the base image, install each feature in order with its own `install.sh` run,
and commit the result as `TAG`. Each feature becomes one layer on top of the base image.
The untagged images used to make the layers are removed when the build ends, whether it
succeeds or fails. The `devcontainer.metadata` label is added to the image, after any
label already on the base image.

| Option | Description |
| --- | --- |
| `-t`, `--tag TAG` | Name for the image, e.g. `myimage:1`. Required. |
| `-l`, `--lockfile LOCKFILE` | As for `inspect`. |
| `--keep-on-failure` | If a feature fails to install, keep the working container and the intermediate images, and the failed feature's folder, instead of removing them. |

```bash
oshiya build -t myimage:latest
oshiya build -t myimage:latest --keep-on-failure
```

By default a failed build removes everything it created. With `--keep-on-failure` the log
lists what was kept, and the commands to look inside and to remove it afterwards:

```text
Inspect: buildah run <container> -- /bin/sh
Remove:  buildah rm <container>; buildah rmi <images>
```

The container holds the state at the failure, with the failed feature's files in
`/tmp/oshiya-feature-N` (N is its position in the install order), so you can run its
`install.sh` by hand. The last intermediate image is the state before the failed feature.
Nothing is kept when the build succeeds.

buildah's isolation and storage driver come from `BUILDAH_ISOLATION` and `STORAGE_DRIVER`.

## Development

```bash
poetry run pytest                  # all tests
poetry run pytest -m "not buildah" # skip tests that need real buildah and network
poetry run ruff check . && poetry run ruff format .
```

See `CLAUDE.md` for the architecture and conventions.
