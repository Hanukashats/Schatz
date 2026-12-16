ARG III_VERSION=0.22.1

FROM iiidev/iii:0.22.1@sha256:bbb992c0e915f6ec3e4bcd81f7fc2cbff2c81688a282a850587b59e9bdb5a656 AS iii-image

FROM node:22-slim@sha256:c3de60bf2f9dd0ac6370e6117950ff62d6e339527e7472301c9c78a017978392 AS build

ARG AGENTMEMORY_COMMIT=6a182c410ed3858adacd57af141591d913d00aba
ARG AGENTMEMORY_SOURCE_SHA256=83d9ac55d2cce8cd3596f1b1544279e9fe141b67b70793d9fc5d1e6245e16bdb
ARG AGENTMEMORY_PATCH_SHA256=8789fc76a3d014be576835da4c280d2c702cdb0c893cf92e5748afece2b2382d
ARG AGENTMEMORY_LOCK_SHA256=b4afb61e089c6faa05ec977f5f7a5005757ba7285821c4edce9b703793ace39a
ARG AGENTMEMORY_RETRIEVAL_SHA256=635d4abe55aba0b04bc303b920b570862e47eb5a1cd01296013afcedf99ba2f2
ARG AGENTMEMORY_COLD_CACHE_SHA256=1cdc7a384961063764fe42d508870c53f7f8cbf5b24fba1aa55ca37f327bc946
ARG AGENTMEMORY_CACHE_MAINTENANCE_SHA256=220efb318d20ed5de8b48c25384829920d7a1d082b2641059b83ad31e33a6b00
ARG AGENTMEMORY_SOURCE_LIFECYCLE_SHA256=8a6ab104830db484ec23533a9b9074ddba15a5689cb58a74a99bfa01ae764049
ARG AGENTMEMORY_SHUTDOWN_SHA256=facda7b5df760cf3a8678f058f7fe7d25859e7c458f0db2c711fb761347729bd
ARG AGENTMEMORY_GRAPH_EXTRACTION_SHA256=f0ce546c583006cea9854638b34199198e0a09ceecbaf2f5e2043fc93336d14d
ARG AGENTMEMORY_GRAPH_NATIVE_STATE_SHA256=3ac3dff5d2e438fde55277d8c92e9438e2645ef611e66a3441b4d37843629fa6
ARG AGENTMEMORY_GRAPH_QUERY_BUDGET_SHA256=1263338f5fb32f87b16d4ba009aecc1692379b9ae7a23a10fd5a3f7cb33c38d2
ARG AGENTMEMORY_SCOPED_SESSIONS_SHA256=4d015514dd977cdcd3befa78847c861d38b69110cbeca9b68ae6c8e0d7b1deab
ARG AGENTMEMORY_SUMMARY_PROGRESS_SHA256=1287e84e4612b872aac3feb3bbbde76982d329488249c614e5c864a8111b216c
ARG AGENTMEMORY_CONTEXT_TIMEOUT_SHA256=dcc03aea59c98944179746a4aa1989ec4b7b2374b0e7e28956133be54410166d
ARG AGENTMEMORY_CHRONOLOGY_SHA256=5747a0911d6b8046d48a80ccfa1c8e850806120b60ae7779da9b056619455bab
ARG AGENTMEMORY_PROJECT_TEMPORAL_SHA256=343349806d50a8122daa843ac33840ba3b93841e0c924798451b9ccb8eec19ea
ARG AGENTMEMORY_SUMMARY_EVIDENCE_SHA256=05f2f45d12c23eaecf61fd0cd4ee6900c0f9c688143178c091f89021a1922ff2

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl git patch python3 unzip zip \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /src
RUN curl -fL --retry 3 --proto '=https' --tlsv1.2 \
      -o /tmp/agentmemory-source.tar.gz \
      "https://github.com/rohitg00/agentmemory/archive/${AGENTMEMORY_COMMIT}.tar.gz" \
 && echo "${AGENTMEMORY_SOURCE_SHA256}  /tmp/agentmemory-source.tar.gz" | sha256sum -c - \
 && tar -xzf /tmp/agentmemory-source.tar.gz --strip-components=1 -C /src \
 && rm /tmp/agentmemory-source.tar.gz

COPY patches/agentmemory/v2/scoped-core.patch /tmp/scoped-core.patch
COPY patches/agentmemory/v2/package-lock.json /tmp/package-lock.json
COPY patches/agentmemory/retrieval-v3.1.patch /tmp/retrieval.patch
COPY patches/agentmemory/cold-cache-v3.2.patch /tmp/cold-cache.patch
COPY patches/agentmemory/cache-maintenance-v3.3.patch /tmp/cache-maintenance.patch
COPY patches/agentmemory/source-lifecycle-v3.4.patch /tmp/source-lifecycle.patch
COPY patches/agentmemory/shutdown-graph-diagnostics-v3.5.patch /tmp/shutdown.patch
COPY patches/agentmemory/graph-extraction-v3.6.patch /tmp/graph-extraction.patch
COPY patches/agentmemory/graph-native-state-v3.6.1.patch /tmp/graph-native-state.patch
COPY patches/agentmemory/graph-query-budget-v3.6.2.patch /tmp/graph-query-budget.patch
COPY patches/agentmemory/scoped-sessions-v3.6.3.patch /tmp/scoped-sessions.patch
COPY patches/agentmemory/summary-progress-v3.6.4.patch /tmp/summary-progress.patch
COPY patches/agentmemory/context-timeout-v3.6.6.patch /tmp/context-timeout.patch
COPY patches/agentmemory/summary-evidence-v3.6.7.patch /tmp/summary-evidence.patch
COPY patches/agentmemory/chronology-current-records.patch /tmp/chronology.patch
COPY patches/agentmemory/project-temporal-relations.patch /tmp/project-temporal.patch
RUN echo "${AGENTMEMORY_PATCH_SHA256}  /tmp/scoped-core.patch" | sha256sum -c - \
 && echo "${AGENTMEMORY_LOCK_SHA256}  /tmp/package-lock.json" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/scoped-core.patch \
 && patch --fuzz=0 -p1 < /tmp/scoped-core.patch \
 && echo "${AGENTMEMORY_RETRIEVAL_SHA256}  /tmp/retrieval.patch" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/retrieval.patch \
 && patch --fuzz=0 -p1 < /tmp/retrieval.patch \
 && echo "${AGENTMEMORY_COLD_CACHE_SHA256}  /tmp/cold-cache.patch" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/cold-cache.patch \
 && patch --fuzz=0 -p1 < /tmp/cold-cache.patch \
 && echo "${AGENTMEMORY_CACHE_MAINTENANCE_SHA256}  /tmp/cache-maintenance.patch" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/cache-maintenance.patch \
 && patch --fuzz=0 -p1 < /tmp/cache-maintenance.patch \
 && echo "${AGENTMEMORY_SOURCE_LIFECYCLE_SHA256}  /tmp/source-lifecycle.patch" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/source-lifecycle.patch \
 && patch --fuzz=0 -p1 < /tmp/source-lifecycle.patch \
 && echo "${AGENTMEMORY_SHUTDOWN_SHA256}  /tmp/shutdown.patch" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/shutdown.patch \
 && patch --fuzz=0 -p1 < /tmp/shutdown.patch \
 && echo "${AGENTMEMORY_GRAPH_EXTRACTION_SHA256}  /tmp/graph-extraction.patch" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/graph-extraction.patch \
 && patch --fuzz=0 -p1 < /tmp/graph-extraction.patch \
 && echo "${AGENTMEMORY_GRAPH_NATIVE_STATE_SHA256}  /tmp/graph-native-state.patch" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/graph-native-state.patch \
 && patch --fuzz=0 -p1 < /tmp/graph-native-state.patch \
 && echo "${AGENTMEMORY_GRAPH_QUERY_BUDGET_SHA256}  /tmp/graph-query-budget.patch" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/graph-query-budget.patch \
 && patch --fuzz=0 -p1 < /tmp/graph-query-budget.patch \
 && echo "${AGENTMEMORY_SCOPED_SESSIONS_SHA256}  /tmp/scoped-sessions.patch" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/scoped-sessions.patch \
 && patch --fuzz=0 -p1 < /tmp/scoped-sessions.patch \
 && echo "${AGENTMEMORY_SUMMARY_PROGRESS_SHA256}  /tmp/summary-progress.patch" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/summary-progress.patch \
 && patch --fuzz=0 -p1 < /tmp/summary-progress.patch \
 && echo "${AGENTMEMORY_CONTEXT_TIMEOUT_SHA256}  /tmp/context-timeout.patch" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/context-timeout.patch \
 && patch --fuzz=0 -p1 < /tmp/context-timeout.patch \
 && echo "${AGENTMEMORY_SUMMARY_EVIDENCE_SHA256}  /tmp/summary-evidence.patch" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/summary-evidence.patch \
 && patch --fuzz=0 -p1 < /tmp/summary-evidence.patch \
 && echo "${AGENTMEMORY_CHRONOLOGY_SHA256}  /tmp/chronology.patch" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/chronology.patch \
 && patch --fuzz=0 -p1 < /tmp/chronology.patch \
 && echo "${AGENTMEMORY_PROJECT_TEMPORAL_SHA256}  /tmp/project-temporal.patch" | sha256sum -c - \
 && patch --dry-run --fuzz=0 -p1 < /tmp/project-temporal.patch \
 && patch --fuzz=0 -p1 < /tmp/project-temporal.patch \
 && cp /tmp/package-lock.json package-lock.json \
 && npm ci --legacy-peer-deps --ignore-scripts --no-audit --no-fund \
 && npm run build \
 && chown -R node:node /src

# The native fs.watch tests need an independent inotify quota. Host UID 0 can
# exhaust its quota across unrelated containers; the upstream node user avoids
# sharing that quota without changing host sysctls or skipping watcher tests.
USER node
RUN env -u AGENTMEMORY_PROJECT_NAME -u AGENTMEMORY_PROJECT -u AGENT_ID -u DEVIN_PROJECT_DIR npm test -- --maxWorkers=2
USER root
RUN npm prune --omit=dev --omit=optional --legacy-peer-deps --ignore-scripts --no-audit \
 && node -e "if (require('./package.json').overrides['@opentelemetry/propagator-jaeger'] !== '2.9.0') process.exit(1)"

FROM node:22-slim@sha256:c3de60bf2f9dd0ac6370e6117950ff62d6e339527e7472301c9c78a017978392

ARG AGENTMEMORY_VERSION=0.9.30
ARG AGENTMEMORY_COMMIT=6a182c410ed3858adacd57af141591d913d00aba
ARG AGENTMEMORY_PATCH_SHA256=8789fc76a3d014be576835da4c280d2c702cdb0c893cf92e5748afece2b2382d
ARG AGENTMEMORY_RETRIEVAL_SHA256=635d4abe55aba0b04bc303b920b570862e47eb5a1cd01296013afcedf99ba2f2
ARG AGENTMEMORY_COLD_CACHE_SHA256=1cdc7a384961063764fe42d508870c53f7f8cbf5b24fba1aa55ca37f327bc946
ARG AGENTMEMORY_CACHE_MAINTENANCE_SHA256=220efb318d20ed5de8b48c25384829920d7a1d082b2641059b83ad31e33a6b00
ARG AGENTMEMORY_SOURCE_LIFECYCLE_SHA256=8a6ab104830db484ec23533a9b9074ddba15a5689cb58a74a99bfa01ae764049
ARG AGENTMEMORY_SHUTDOWN_SHA256=facda7b5df760cf3a8678f058f7fe7d25859e7c458f0db2c711fb761347729bd
ARG AGENTMEMORY_GRAPH_EXTRACTION_SHA256=f0ce546c583006cea9854638b34199198e0a09ceecbaf2f5e2043fc93336d14d
ARG AGENTMEMORY_GRAPH_NATIVE_STATE_SHA256=3ac3dff5d2e438fde55277d8c92e9438e2645ef611e66a3441b4d37843629fa6
ARG AGENTMEMORY_GRAPH_QUERY_BUDGET_SHA256=1263338f5fb32f87b16d4ba009aecc1692379b9ae7a23a10fd5a3f7cb33c38d2
ARG AGENTMEMORY_SCOPED_SESSIONS_SHA256=4d015514dd977cdcd3befa78847c861d38b69110cbeca9b68ae6c8e0d7b1deab
ARG AGENTMEMORY_SUMMARY_PROGRESS_SHA256=1287e84e4612b872aac3feb3bbbde76982d329488249c614e5c864a8111b216c
ARG AGENTMEMORY_CONTEXT_TIMEOUT_SHA256=dcc03aea59c98944179746a4aa1989ec4b7b2374b0e7e28956133be54410166d
ARG AGENTMEMORY_CHRONOLOGY_SHA256=5747a0911d6b8046d48a80ccfa1c8e850806120b60ae7779da9b056619455bab
ARG AGENTMEMORY_PROJECT_TEMPORAL_SHA256=343349806d50a8122daa843ac33840ba3b93841e0c924798451b9ccb8eec19ea
ARG AGENTMEMORY_SUMMARY_EVIDENCE_SHA256=05f2f45d12c23eaecf61fd0cd4ee6900c0f9c688143178c091f89021a1922ff2
ARG III_VERSION=0.22.1

LABEL org.opencontainers.image.source="https://github.com/rohitg00/agentmemory" \
      org.opencontainers.image.revision="${AGENTMEMORY_COMMIT}" \
      org.opencontainers.image.version="${AGENTMEMORY_VERSION}-native-v3.6.8" \
      agi-space.agentmemory.overlay-sha256="${AGENTMEMORY_PATCH_SHA256}" \
      agi-space.agentmemory.retrieval-sha256="${AGENTMEMORY_RETRIEVAL_SHA256}" \
      agi-space.agentmemory.cold-cache-sha256="${AGENTMEMORY_COLD_CACHE_SHA256}" \
      agi-space.agentmemory.cache-maintenance-sha256="${AGENTMEMORY_CACHE_MAINTENANCE_SHA256}" \
      agi-space.agentmemory.source-lifecycle-sha256="${AGENTMEMORY_SOURCE_LIFECYCLE_SHA256}" \
      agi-space.agentmemory.shutdown-sha256="${AGENTMEMORY_SHUTDOWN_SHA256}" \
      agi-space.agentmemory.graph-extraction-sha256="${AGENTMEMORY_GRAPH_EXTRACTION_SHA256}" \
      agi-space.agentmemory.graph-native-state-sha256="${AGENTMEMORY_GRAPH_NATIVE_STATE_SHA256}" \
      agi-space.agentmemory.graph-query-budget-sha256="${AGENTMEMORY_GRAPH_QUERY_BUDGET_SHA256}" \
      agi-space.agentmemory.scoped-sessions-sha256="${AGENTMEMORY_SCOPED_SESSIONS_SHA256}" \
      agi-space.agentmemory.summary-progress-sha256="${AGENTMEMORY_SUMMARY_PROGRESS_SHA256}" \
      agi-space.agentmemory.context-timeout-sha256="${AGENTMEMORY_CONTEXT_TIMEOUT_SHA256}" \
      agi-space.agentmemory.chronology-sha256="${AGENTMEMORY_CHRONOLOGY_SHA256}" \
      agi-space.agentmemory.project-temporal-sha256="${AGENTMEMORY_PROJECT_TEMPORAL_SHA256}" \
      agi-space.agentmemory.summary-evidence-sha256="${AGENTMEMORY_SUMMARY_EVIDENCE_SHA256}"

RUN apt-get update \
 && apt-get upgrade -y \
 && apt-get install -y --no-install-recommends openssl ca-certificates tini gosu curl \
 && rm -rf /var/lib/apt/lists/*

COPY --from=iii-image /app/iii /usr/local/bin/iii

WORKDIR /opt/agentmemory
COPY --from=build /src/node_modules/ ./node_modules/
COPY --from=build /src/package.json /src/LICENSE /src/README.md /src/AGENTS.md ./node_modules/@agentmemory/agentmemory/
COPY --from=build /src/.env.example /src/iii-config.yaml /src/iii-config.docker.yaml /src/docker-compose.yml ./node_modules/@agentmemory/agentmemory/
COPY --from=build /src/dist/ ./node_modules/@agentmemory/agentmemory/dist/
COPY --from=build /src/plugin/ ./node_modules/@agentmemory/agentmemory/plugin/
COPY --from=build /src/integrations/pi/ ./node_modules/@agentmemory/agentmemory/integrations/pi/
COPY --from=build /src/integrations/hermes/ ./node_modules/@agentmemory/agentmemory/integrations/hermes/
COPY --from=build /src/integrations/openclaw/ ./node_modules/@agentmemory/agentmemory/integrations/openclaw/

RUN node -e "if (require('./node_modules/@agentmemory/agentmemory/package.json').version !== '${AGENTMEMORY_VERSION}') process.exit(1)" \
 && node -e "if (require('./node_modules/iii-sdk/package.json').version !== '${III_VERSION}') process.exit(1)" \
 && node -e "if (require('./node_modules/@opentelemetry/propagator-jaeger/package.json').version !== '2.9.0') process.exit(1)" \
 && ln -s /opt/agentmemory/node_modules/@agentmemory/agentmemory/dist/cli.mjs /usr/local/bin/agentmemory \
 && rm -rf /usr/local/lib/node_modules/npm /usr/local/bin/npm /usr/local/bin/npx

COPY --chmod=0644 issue-token.mjs /opt/agentmemory/issue-token.mjs
COPY --chmod=0644 import-graphify.mjs /opt/agentmemory/import-graphify.mjs
COPY --chmod=0644 graph-index.mjs /opt/agentmemory/graph-index.mjs

ENV AGENTMEMORY_III_VERSION=${III_VERSION} \
    AGENTMEMORY_SOURCE_COMMIT=${AGENTMEMORY_COMMIT} \
    AGENTMEMORY_SCOPE_OVERLAY_SHA256=${AGENTMEMORY_PATCH_SHA256} \
    AGENTMEMORY_SHARED_CONTEXT=true \
    AGENTMEMORY_PROJECT_NAME=demo \
    AGENTMEMORY_DATA_DIR=/data \
    AGENTMEMORY_AUTO_COMPRESS=false \
    AGENTMEMORY_ALLOW_AGENT_SDK=false \
    AUTO_FORGET_ENABLED=false \
    LESSON_DECAY_ENABLED=false \
    INSIGHT_DECAY_ENABLED=false \
    CONSOLIDATION_ENABLED=false \
    AGENTMEMORY_CAPTURE_RETENTION_ENABLED=false \
    AGENTMEMORY_AUDIT_RETENTION_MONTHS=0 \
    MAX_OBS_PER_SESSION=0 \
    OTEL_ENABLED=false \
    III_TELEMETRY_ENABLED=false \
    TINI_SUBREAPER=1

COPY --chmod=0755 entrypoint.sh /usr/local/bin/agentmemory-entrypoint.sh

EXPOSE 3111

HEALTHCHECK --interval=10s --timeout=6s --start-period=60s --retries=3 \
  CMD curl -fsS --max-time 2 http://127.0.0.1:3111/agentmemory/livez >/dev/null && gosu node:node node /opt/agentmemory/graph-index.mjs status || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/agentmemory-entrypoint.sh"]
