# Shared base image: Python deps (CPU-only torch) and pinned model weights.
# Build from the repository root:
#   docker build -f docker/base.Dockerfile -t ska-base:latest .
# Revisions are build arguments. "main" is a floating default; pass commit
# hashes (e.g. --build-arg EMBEDDING_REVISION=<sha>) for reproducible builds.
FROM python:3.11-slim

ARG EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
ARG EMBEDDING_REVISION=main
ARG RERANKER_MODEL=cross-encoder/ms-marco-MiniLM-L-6-v2
ARG RERANKER_REVISION=main
ARG FALLBACK_RERANKER_MODEL=BAAI/bge-reranker-base
ARG FALLBACK_RERANKER_REVISION=main

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

# Install the pinned runtime dependencies from pyproject.toml only (not the
# package itself), so this layer is cached until the dependency list changes.
COPY pyproject.toml ./
RUN python - <<'PY' > requirements.txt
import tomllib
with open("pyproject.toml", "rb") as f:
    print("\n".join(tomllib.load(f)["project"]["dependencies"]))
PY
RUN pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt \
    && rm -rf /build

# Download model weights at build time; the runtime is offline.
ENV HF_HOME=/opt/models
RUN python - <<PY
from huggingface_hub import snapshot_download
for repo, rev in (
    ("${EMBEDDING_MODEL}", "${EMBEDDING_REVISION}"),
    ("${RERANKER_MODEL}", "${RERANKER_REVISION}"),
    ("${FALLBACK_RERANKER_MODEL}", "${FALLBACK_RERANKER_REVISION}"),
):
    path = snapshot_download(repo_id=repo, revision=rev)
    print("downloaded", repo, rev, path)
PY

# Runtime: no network access to the model hub.
ENV HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    TOKENIZERS_PARALLELISM=false

WORKDIR /app
# No ENTRYPOINT/CMD: service images start Python entry points directly.
