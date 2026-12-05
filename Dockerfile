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
    && apt-get install -y --no-install-recommends buildah ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /src/dist/*.whl /tmp/
RUN pip install --no-cache-dir /tmp/*.whl && rm /tmp/*.whl

# Inside a container buildah usually cannot use overlay or user namespaces.
ENV BUILDAH_ISOLATION=chroot \
    STORAGE_DRIVER=vfs

WORKDIR /workspace
ENTRYPOINT ["oshiya"]
CMD ["--help"]
