"""Local weight bundle verification. Never execute code or download model assets."""
from hashlib import sha256
from pathlib import Path
import json
import os
import re

MANIFEST = Path(__file__).with_name('WEIGHTS.sha256')


def verify_weights(root):
    root = Path(root).expanduser().absolute()
    if not root.is_dir() or root.is_symlink():
        raise RuntimeError(f'Weights directory missing or symlink: {root}')
    expected = {}
    for line in MANIFEST.read_text(encoding='utf-8').splitlines():
        digest, name = line.split(maxsplit=1)
        rel = Path(name.strip()).relative_to('weights')
        if not re.fullmatch(r'[0-9a-f]{64}', digest) or rel.is_absolute() or '..' in rel.parts:
            raise RuntimeError('Invalid packaged weight manifest')
        expected[rel.as_posix()] = digest
    # Reject extra files inside HF folders; they could influence from_pretrained.
    for folder in ('grounding-dino-tiny', 'dinov2-small'):
        d = root / folder
        if not d.is_dir() or d.is_symlink():
            raise RuntimeError(f'Missing model directory: {folder}')
        if {p.relative_to(root).as_posix() for p in d.iterdir()} != {p for p in expected if p.startswith(folder+'/')}:
            raise RuntimeError(f'Unexpected or missing model files in {folder}; use the original bundle')
    for name, digest in expected.items():
        path = root / name
        if path.is_symlink() or not path.is_file() or any(p.is_symlink() for p in path.parents if p != root and root in p.parents):
            raise RuntimeError(f'Missing or unsafe weight: {name}')
        if path.stat().st_size > (1024**3 if path.suffix in ('.pt','.pth','.safetensors') else 16*1024**2):
            raise RuntimeError(f'Weight file exceeds size bound: {name}')
        h = sha256()
        with path.open('rb') as f:
            for block in iter(lambda: f.read(1024*1024), b''): h.update(block)
        if h.hexdigest() != digest:
            raise RuntimeError(f'Weight SHA-256 mismatch: {name}')
        if path.suffix == '.json':
            data=json.loads(path.read_text(encoding='utf-8'))
            if isinstance(data,dict) and ('auto_map' in data or 'custom_pipelines' in data):
                raise RuntimeError(f'Custom model code forbidden: {name}')
    return root


def offline_environment():
    # Must be set before importing any model libraries. PyTorch enforces the
    # restricted loader even when a downstream caller supplies weights_only=False.
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                      YOLO_AUTOINSTALL='false', TORCH_FORCE_WEIGHTS_ONLY_LOAD='1',
                      HF_HUB_DISABLE_TELEMETRY='1', YOLO_OFFLINE='true')
    os.environ.pop('TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD', None)

if __name__ == '__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('directory',nargs='?',default='weights')
    print('Verified bundle:',verify_weights(p.parse_args().directory))
