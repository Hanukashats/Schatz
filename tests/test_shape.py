"""Exercise the actual GLB decoder without a browser or external assets."""
import json
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
render = runpy.run_path(str(ROOT / 'scripts/render.py'))['render']


def sample(*, bad_id=0, weight=1., offset=1., cycle=False, animated=False):
    # The mesh comes BEFORE its skeleton in the scene. Matrices use column order.
    gltf: dict = dict(asset={'version':'2.0'}, scenes=[{'nodes':[0,1]}],
                nodes=[{'mesh':0, 'skin':0}, {'children':[2]}, {'translation':[1,0,0]}],
                skins=[{'joints':[1,2], 'inverseBindMatrices':3, 'skeleton':1}],
                meshes=[{'primitives':[{'attributes':{'POSITION':0, 'JOINTS_0':1, 'WEIGHTS_0':2}}]}],
                bufferViews=[], accessors=[])
    if cycle:
        gltf['nodes'][-1]['children'] = [1]
    if animated:
        gltf['animations'] = [{}]
    identity = [float(i%5 == 0) for i in range(16)]
    inverse = identity.copy()
    inverse[12] = -offset
    binary = b''
    for i, (kind, dim, coords) in enumerate([
        ('VEC3',3,[0,0,0,1,0,0,0,1,0]), ('VEC4',4,[bad_id,1,0,0]*3),
        ('VEC4',4,[weight,0,0,0]*3), ('MAT4',16,identity+inverse)
    ]):
        part = struct.pack('<'+('H' if i == 1 else 'f')*len(coords), *coords)
        gltf['bufferViews'].append(dict(buffer=0, byteLength=len(part), byteOffset=len(binary)))
        gltf['accessors'].append(dict(bufferView=i, count=len(coords)//dim, type=kind,
                                      componentType=5123 if i == 1 else 5126))
        binary += part
    gltf['buffers'] = [{'byteLength':len(binary)}]
    data = json.dumps(gltf).encode()
    data += b' '*(-len(data)%4)
    return (struct.pack('<5I',0x46546c67,2,len(binary)+len(data)+28,len(data),0x4e4f534a) + data
            + struct.pack('<2I',len(binary),0x004e4942) + binary)


class Shape(unittest.TestCase):
    def test_local_input_only(self):
        page = render({'model':'shape','brand':False})
        self.assertNotRegex(page, r'fetch\(|XMLHttpRequest|<script src|github.com')
        self.assertIn('default-src',page)
        with self.assertRaises(ValueError):
            render({'model':'shape','path':'example.glb'})

    @unittest.skipUnless(shutil.which('node'), 'requires Node.js for the binary decoder')
    def test_skin(self):
        page = render({'model':'shape','brand':False})
        js = 'const {hypot}=Math;'+page[page.index('function need('):page.index('file.onchange=')]
        js += """
        const bytes = require('fs').readFileSync(0);
        try {
          const group = glb(Uint8Array.from(bytes).buffer);
          console.log(JSON.stringify([group[0].a.length,group[0].rig.points.length,group[0].rig.edges]));
        } catch(e) { console.log('rejected') }
        """
        def parse(**kw):
            return subprocess.check_output(['node','-e',js], input=sample(**kw),timeout=10).strip()
        self.assertEqual(parse(),b'[9,2,[[0,1]]]')
        for kw in [dict(bad_id=2),dict(weight=.75),dict(weight=float('nan')),
                   dict(offset=1.1),dict(cycle=True),dict(animated=True)]:
            with self.subTest(**kw):
                self.assertEqual(parse(**kw),b'rejected')
