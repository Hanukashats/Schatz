"""Keep the upstream CAD checksum; record the local Rust build separately."""
import hashlib
import json
from pathlib import Path

pins = json.loads(Path('engines.json').read_text())
for name, pin in pins.items():
    blob = Path('bin', name).read_bytes()
    sha = hashlib.sha256(blob).hexdigest()
    if name == 'sculta' and sha != pin['sha256']:
        raise SystemExit('Unexpected Sculta release')
    pin.update(bytes=len(blob), sha256=sha)
Path('bin/local.json').write_text(json.dumps(pins))
