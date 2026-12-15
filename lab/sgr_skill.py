"""Stage two reviewed documents in a NEW disposable profile. Never load a skill."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path

NAME = 'sgr-evolution-lab'
ROOT = Path(__file__).resolve().parents[1] / 'skills' / NAME
FILES = {
    'SKILL.md': '333b9f7f0079d6b59b90dfa108d7ab1c995c652e1687aad649afcf4b53d1af83',
    'references/task-card.md': '745ba89c69a37059ed740ab4a001205811b10ea5ff67e9d12a4f7556cab8cc3d',
}


def stage(home):
    """The caller owns the parent directory. Refuse existing paths, links and drift."""
    home = Path(home).absolute()
    if home.is_symlink() or home.exists():
        raise FileExistsError(home)
    if '..' in home.parts or home.parent.resolve(strict=True) != home.parent:
        raise ValueError('use a trusted parent without symlinks or traversal')
    contents = {}
    for name, digest in FILES.items():
        source = ROOT / name
        if source.resolve(strict=True) != source or not source.is_file():
            raise ValueError('expected a regular skill file')
        data = source.read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError('review the changed skill before staging')
        contents[name] = data
    home.mkdir(mode=0o700)
    target = home / 'skills' / NAME
    (target / 'references').mkdir(parents=True, mode=0o700)
    hashes = {}
    for name, data in contents.items():
        path = target / name
        with path.open('xb') as f:
            f.write(data)
        hashes[name] = sha256(path.read_bytes()).hexdigest()
    if hashes != FILES:
        raise RuntimeError('incomplete staging; discard the new profile')
    return hashes


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--new-profile', required=True, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        print(json.dumps(stage(args.new_profile), indent=2))
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(2, f'STOP: {exc}\n')
