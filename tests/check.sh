#!/bin/sh
# The default checks do not use a model, Docker, real accounts or a shared database.
set -eu
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1
for suite in tests timeline goal/tests handoff; do
  python3 -B -m unittest discover -s "$suite" -p 'test_*.py'
done
node --check timeline/timeline.js
node clients/test_bridge.mjs clients/plugin-bridge.mjs
cargo build --locked --manifest-path board/Cargo.toml
cargo test --locked --manifest-path board/Cargo.toml
export BOARD_BIN="${BOARD_BIN:-${CARGO_TARGET_DIR:-board/target}/debug/agent-teams-rust}"
python3 -IB board/test_client.py
python3 -B brain.py --board "$BOARD_BIN" --check
