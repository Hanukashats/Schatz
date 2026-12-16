#!/bin/sh
# A dedicated, initially empty data volume belongs only to AgentMemory.
set -eu
umask 077
DATA_DIR=/data
HMAC_FILE=/data/.hmac
RUN_AS=node:node
III_CONFIG=/opt/agentmemory/node_modules/@agentmemory/agentmemory/dist/iii-config.yaml

mkdir -p "$DATA_DIR"
fresh=false
if [ "$#" -eq 0 ] && [ -z "$(ls -A "$DATA_DIR")" ]; then
  fresh=true
fi
chown "$RUN_AS" "$DATA_DIR"
chmod 0700 "$DATA_DIR"
cat > "$III_CONFIG" <<'EOF'
workers:
  - name: iii-http
    config:
      port: 3111
      host: 0.0.0.0
      default_timeout: 180000
      cors:
        # Keep this inline. AgentMemory 0.9.30's first-start migration rewrites
        # the parent key and would leave block-list children as invalid YAML.
        allowed_origins: ["http://localhost:3111", "http://localhost:3113", "http://127.0.0.1:3111", "http://127.0.0.1:3113"]
        allowed_methods: [GET, POST, PUT, DELETE, OPTIONS]
  - name: iii-worker-manager
    config:
      port: 49134
      host: 127.0.0.1
  - name: iii-state
    config:
      adapter:
        name: kv
        config:
          store_method: file_based
          save_interval_ms: 2000
          file_path: /data/state_store.db
  - name: iii-queue
    config:
      adapter:
        name: builtin
  - name: iii-pubsub
    config:
      adapter:
        name: local
  - name: iii-cron
    config:
      adapter:
        name: kv
  - name: iii-stream
    config:
      port: 3112
      host: 127.0.0.1
      adapter:
        name: kv
        config:
          store_method: file_based
          save_interval_ms: 2000
          file_path: /data/stream_store
  - name: iii-observability
    config:
      enabled: true
      service_name: agentmemory
      exporter: memory
      sampling_ratio: 0.1
      metrics_enabled: true
      logs_enabled: true
      logs_console_output: false
EOF
chown "$RUN_AS" "$III_CONFIG"

if [ -L "$HMAC_FILE" ]; then
  echo "Signing key must not be a symlink" >&2
  exit 1
fi
if [ ! -e "$HMAC_FILE" ]; then
  openssl rand -hex 32 > "$HMAC_FILE"
fi
test -f "$HMAC_FILE" && test -s "$HMAC_FILE" || exit 1
chmod 600 "$HMAC_FILE"
chown "$RUN_AS" "$HMAC_FILE"
AGENTMEMORY_SECRET="$(cat "$HMAC_FILE")"
printf '%s' "$AGENTMEMORY_SECRET" | grep -Eq '^[0-9a-f]{64}$' || exit 1
export AGENTMEMORY_SECRET
if [ "$fresh" = true ]; then
  gosu "$RUN_AS" node /opt/agentmemory/graph-index.mjs initialize &
fi
exec gosu "$RUN_AS" agentmemory "$@"
