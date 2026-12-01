# Service image: the shared base (deps + offline models) plus this package,
# the config files and the Sample_Corpus. Reused by the bench service and, later,
# the stack services. Build the base first from the repository root:
#   docker build -f docker/base.Dockerfile -t ska-base:latest .
ARG BASE_IMAGE=ska-base:latest
FROM ${BASE_IMAGE}

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
COPY config ./config
COPY sample_docs ./sample_docs

# Dependencies already live in the base image.
RUN pip install --no-deps .

ENV CONFIG_DIR=/app/config \
    CORPUS_DIR=/app/sample_docs
