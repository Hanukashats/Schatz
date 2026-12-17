"""Rebuild the public domain Natural Earth layer from v5.1.2. No network."""
import hashlib
import json
from pathlib import Path
import sys

# https://github.com/nvkelso/natural-earth-vector/tree/f1890d9f152c896d250a77557a5751a93d494776/geojson
SOURCES = {
    'land': 'e874b27a51d146452be360cafb3cc50c86001074a67d534113e6534682f9826b',
    'lakes': 'd350b75978b26fe839b797c2c529b2fb8f47fb3983c03f4964e36d5df9378a52',
    'rivers_lake_centerlines': 'f286e0ce978fde999ca2d7a78c764be08542e19b63cded52b05c12d5173ccc51',
}


def pack(directory):
    atlas = {}
    for layer, digest in SOURCES.items():
        data = (directory / f'ne_50m_{layer}.geojson').read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f'Unexpected revision of {layer}')
        paths = atlas[layer.split('_')[0]] = []
        for item in json.loads(data)['features']:
            shape = item['geometry']
            lines = shape['coordinates']
            if shape['type'] == 'MultiPolygon':
                lines = [ring for polygon in lines for ring in polygon]
            elif shape['type'] not in ('Polygon', 'MultiLineString'):
                raise ValueError('Unexpected geometry')
            for line in lines:
                coords = [(round(x*10000), round(y*10000)) for x, y in line]
                xs, ys = zip(*coords)
                paths.append([min(xs), min(ys), max(xs), max(ys), coords])
    return json.dumps(atlas, separators=(',', ':')) + '\n'


if __name__ == '__main__':
    directory, output = map(Path, sys.argv[1:])
    output.write_bytes(pack(directory).encode('ascii'))
    print(hashlib.sha256(output.read_bytes()).hexdigest(), output.name)
