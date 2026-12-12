FROM python:3.13-slim-trixie AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1
WORKDIR /src
RUN pip install poetry
COPY pyproject.toml poetry.lock README.md ./
COPY oshiya ./oshiya
RUN poetry build --format wheel


FROM python:3.13-slim-trixie

# buildah does the image builds; fuse-overlayfs is not needed with the vfs driver.
RUN apt-get update \
    && apt-get install -y --no-install-recommends buildah netavark aardvark-dns passt uidmap crun ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /src/dist/*.whl /tmp/
RUN pip install --no-cache-dir /tmp/*.whl && rm /tmp/*.whl

# Run as a non-root user, with subuid/subgid ranges so rootless buildah can map users.
RUN useradd --create-home --uid 1000 --shell /bin/bash oshiya \
    && echo "oshiya:100000:65536" > /etc/subuid \
    && echo "oshiya:100000:65536" > /etc/subgid

# Inside a container buildah usually cannot use overlay, so storage uses vfs.
USER oshiya
RUN mkdir -p /home/oshiya/.config/containers \
    && printf '[storage]\ndriver = "vfs"\n' > /home/oshiya/.config/containers/storage.conf

# Inside a container buildah usually cannot use user namespaces for isolation.
ENV BUILDAH_ISOLATION=chroot

WORKDIR /workspace
ENTRYPOINT ["oshiya"]
CMD ["--help"]
