# Schatz 3D · Two engines, one MCP server

**Ask for a part you can measure or a character you can pose.** Your agent writes a short, editable model. The local server returns previews and downloadable geometry. No cloud rendering or GPU required.

[По-русски](README.ru.md) · [Part source](examples/tray.sculta) · [Character source](examples/animal.sculpta)

| Sculta · mechanical design | Sculpta · organic shapes |
|---|---|
| ![Plate](part.png) | ![Quadruped](animal.png) |
| 90 × 60 × 8 mm · cylindrical pocket | 31 joints · skin weights |
| STEP / STL / GLB / PNG | GLB / STL / PNG |

![Neutral, step and look](poses.png)

These are renders of the included examples. Poses are stills, not animation clips. Keep the rigged GLB from Sculpta: converting through Sculta can discard weights. Check tolerances before manufacturing.

## Run both demos

Linux x86-64, Landlock ABI 3+, Docker, Python 3.11+, Git, curl, GNU tar/coreutils, current stable Rust with Cargo and a C linker. Review the build script first. Build as an unprivileged user on a compatible Linux system; setup downloads upstream code and compiles Rust. Runtime uses no network.

```sh
git clone -b agent-3d --single-branch https://github.com/Hanukashats/Schatz.git
cd Schatz/agent-3d
sh setup.sh
python3 verify.py
python3 client.py examples/tray.sculta out-part
python3 client.py examples/animal.sculpta out-rig --poses
```

Use a new output directory each time. The client verifies SHA-256 for each downloaded file. Reference run: 8,897-byte STEP with one analytic cylinder; 2,086,192-byte GLB, 31 joints and zero clips. Local compiler builds may differ.

## Connect an agent

Merge the `geometry` entry from [mcp.json](mcp.json) into your MCP client's `mcpServers`. Use a trusted launcher; never grant a model general access to the Docker socket. One stdio process per session, read-only root, no ports, 1 CPU and 640 MiB. Requires a kernel and container policy permitting Landlock. If unavailable, the compiler fails closed.

> Use geometry_guide. Make a 90 × 60 × 8 mm plate with a centered 20 mm radius pocket 4 mm deep. Show the preview, export STEP and keep the source.

Call `geometry_guide` for examples, then `sculta_build` or `sculpta_build` with `source` and `format`. Use `geometry_preview` and `geometry_file` on the same connection. Download immediately: only the last four jobs survive, for at most 15 minutes or until disconnect. No host paths. See [client.py](client.py) for chunked downloads.

## Credits

MIT for this adapter (see [license](../LICENSE)). Engines are separate programs, not bundled: [Sculta](https://github.com/wrong-nebula/sculta) v0.4.7 (GPL-3.0-or-later) and [Sculpta](https://github.com/klmz/sculpta) v0.1.0 (MIT or Apache-2.0). [Reference revisions and checksums](engines.json). The local Rust binary is fingerprinted at build time, not authenticated by that local hash. Respect upstream terms if redistributing images.
