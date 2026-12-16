import json
import subprocess
import sys
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory() as work:
    def demo(src, dest, *flags):
        cmd = [sys.executable, 'client.py', 'examples/' + src, str(Path(work, dest)), *flags]
        return {f['file']: f for f in json.loads(subprocess.check_output(cmd))['files']}

    step = demo('tray.sculta', 'part')['model.step']
    assert step['millimeters'] and step['analytic_cylinders'] == 1
    animal = demo('animal.sculpta', 'rig', '--poses')
    rig = animal['model.glb']
    assert rig['skinned'] and rig['joints'] == 31 and 'poses.png' in animal
    print('STEP bytes:', step['bytes'], 'GLB joints:', rig['joints'], 'clips:', rig['animations'])
