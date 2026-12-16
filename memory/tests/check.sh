#!/bin/sh
# Exercise only a disposable instance with fresh credentials and no network.
set -eu
cd "$(dirname "$0")"
image=${1:?Pass the locally built AgentMemory image ID}
case "$image" in -*) exit 2 ;; esac
cid=$(docker run -d --network none --pull never \
  --tmpfs /data:rw,noexec,nodev,nosuid,size=96m \
  --memory=1200m --memory-swap=1200m --cpus=1 --pids-limit=128 \
  --security-opt=no-new-privileges "$image")
cleanup() { docker rm -f "$cid" >/dev/null 2>&1 || true; }
trap cleanup EXIT
trap 'exit 1' INT TERM
attempt=0
until docker exec --user node "$cid" node graph-index.mjs status >/dev/null 2>&1; do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 60 ]; then
    echo "Timed out waiting for the local index" >&2
    exit 1
  fi
  sleep 1
done
docker exec --user node "$cid" curl -sf --max-time 2 http://127.0.0.1:3111/agentmemory/livez >/dev/null
for expected in '2,1' '0,0'; do
  summary=$(docker exec -i --user node "$cid" node import-graphify.mjs <<'JSON'
{"nodes":[{"id":"a","label":"DemoRoot","file_type":"code"},{"id":"b","label":"DemoDep","file_type":"code"}],"links":[{"source":"a","target":"b","relation":"calls","confidence":"EXTRACTED"}]}
JSON
  )
  case "$expected" in
    '2,1') printf '%s' "$summary" | grep -q '"newNodes":2,"newEdges":1' ;;
    '0,0') printf '%s' "$summary" | grep -q '"newNodes":0,"newEdges":0' ;;
  esac
done
if printf '%s' '{"nodes":[{"id":"a"}],"links":[{"source":"a","target":"z"}]}' |
    docker exec -i --user node "$cid" node import-graphify.mjs 2>/dev/null; then
  echo "Accepted a dangling edge" >&2
  exit 1
fi
docker exec -i --user node "$cid" node --input-type=module <memory.mjs
docker exec --user node "$cid" sh -c 'test -z "$(find /data -name graph-import-\*)"'
echo "PASS"
