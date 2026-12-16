FROM rust:1.99.1-bookworm AS build
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY src/ src/
RUN cargo build --locked --release --jobs 2

FROM debian:bookworm-slim
COPY --from=build /src/target/release/agent-teams-rust /usr/local/bin/agent-teams-rust
ENV TEAMS_BIND=0.0.0.0:18473 TEAMS_DB=/data/board.db TEAMS_PRINCIPALS=/config/principals.json
USER 10001:10001
HEALTHCHECK --interval=10s --timeout=3s CMD ["agent-teams-rust", "probe"]
ENTRYPOINT ["agent-teams-rust"]
