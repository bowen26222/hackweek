"""Vendor the browser runtime: npm pack @google/model-viewer@4.1.0, then pass the tgz here."""
import argparse
import base64
import hashlib
from pathlib import Path
import tarfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    path = parser.parse_args().package
    with path.open('rb') as f:
        digest = base64.b64encode(hashlib.file_digest(f, 'sha512').digest()).decode()
    if digest != '7WB/jS6wfBfRl/tWhsUUvDMKFE1KlKME97coDLlZQfvJD0nCwjhES1lJ+k7wnmf7T3zMvCfn9mIjM/mgZapuig==':
        raise ValueError('Expected the published @google/model-viewer@4.1.0 tarball')
    with tarfile.open(path, 'r:gz') as archive:
        bundle = archive.extractfile('package/dist/model-viewer.min.js').read()
        license_text = archive.extractfile('package/LICENSE').read()
    # Standard perspective depth aliases centimetre-separated map layers at a km-scale orbit.
    ctor = b'{canvas:this.canvas3D,alpha:!0,antialias:!0,powerPreference:'
    if bundle.count(ctor) != 1:
        raise ValueError('Unexpected renderer constructor')
    bundle = bundle.replace(ctor, ctor.replace(b'{canvas:', b'{logarithmicDepthBuffer:!0,canvas:'))
    bundle = bundle.partition(b'//# sourceMappingURL=model-viewer.min.js.map')[0]
    dest = Path(__file__).resolve().parents[1] / 'product' / 'vendor'
    dest.mkdir(exist_ok=True)
    (dest/'model-viewer.min.js').write_bytes(b'/* @google/model-viewer 4.1.0, modified: logarithmic depth for campus map layers. */\n' + bundle)
    (dest/'model-viewer-LICENSE.txt').write_bytes(license_text)


if __name__ == '__main__':
    main()
