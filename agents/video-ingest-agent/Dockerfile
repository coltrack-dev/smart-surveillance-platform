# syntax=docker/dockerfile:1.7
FROM rust:1.89-bookworm AS builder
WORKDIR /build
ENV CARGO_BUILD_JOBS=1
COPY Cargo.toml Cargo.lock* ./
COPY src ./src
RUN --mount=type=cache,id=streaming-cargo-registry,target=/usr/local/cargo/registry,sharing=locked \
    --mount=type=cache,id=streaming-cargo-git,target=/usr/local/cargo/git,sharing=locked \
    --mount=type=cache,id=streaming-cargo-target,target=/build/target,sharing=locked \
    cargo build --release --locked

FROM debian:bookworm-slim
ARG SOURCE_REVISION=unknown
ARG RELEASE_VERSION=unknown
LABEL org.opencontainers.image.revision=$SOURCE_REVISION \
      org.opencontainers.image.version=$RELEASE_VERSION \
      org.opencontainers.image.title="Streaming Ingest Agent"
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl ffmpeg \
    && rm -rf /var/lib/apt/lists/*
COPY --from=builder /build/target/release/video-ingest-agent /usr/local/bin/video-ingest-agent
RUN useradd --system --uid 10001 --create-home agent \
    && mkdir -p /data \
    && chown agent:agent /data
USER agent
ENV AGENT_BIND=0.0.0.0:8098 \
    AGENT_DATA_DIR=/data \
    RUST_LOG=info
EXPOSE 8098
ENTRYPOINT ["video-ingest-agent"]
