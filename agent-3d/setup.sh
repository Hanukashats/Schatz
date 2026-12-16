#!/bin/sh
set -eu
cd "$(dirname "$0")"
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
mkdir -p bin
curl -fsSL https://github.com/wrong-nebula/sculta/releases/download/v0.4.7/sculta-linux-x86_64-musl.tar.gz -o "$t/cad.gz"
printf '%s  %s\n' 6372c368ff2fd2c5525d400ef1746ea8765617c0c0f701809933027d6d107f29 "$t/cad.gz" | sha256sum -c -
tar -C "$t" -xzf "$t/cad.gz" sculta
install -m 755 "$t/sculta" bin/sculta
git clone -q --no-checkout https://github.com/klmz/sculpta.git "$t/source"
git -C "$t/source" checkout -q --detach b575cab5510b863636e3909d8ada57cc6f89584c
cargo build --locked --release --manifest-path "$t/source/Cargo.toml" -p sculpta-cli --bin sculpta --target-dir "$t/build"
install -m 755 "$t/build/release/sculpta" bin/sculpta
python3 lock.py
docker build -t schatz-3d:local .
