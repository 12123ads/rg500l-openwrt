"""Compare the regenerated payloads with the saved A/B repair; never access a live device."""
import argparse
import json
import os
from pathlib import Path
import tempfile

from . import editable, layout, mtk
from . import firmware as fw
from . import rootfs as fs


def payloads(data, name):
    parts = mtk.segments(data, name)
    return [mtk.sha(h+d).hex() for h,d,_ in parts]


def compare_candidate(pkg, baseline):
    actual = {}
    for name, filename in layout.IMAGES.items():
        d = (pkg/filename).read_bytes()
        expected = baseline[name]
        if name in fw.OCPU_PARTS or name in ('rootfs','mcf1','mcf2'):
            value = mtk.sha(d).hex()
        elif name == 'rootfs_sig':
            payload = fw.squash_payload((pkg/'root.squashfs').read_bytes())
            mtk.check_pair(d, payload, b'')
            value = mtk.sha(payload).hex()
        else:
            value = payloads(d, name)
        fs.require(value == expected, 'baseline mismatch: '+name)
        actual[name] = value
    fs.require(len(actual) == 16, 'missing component')
    print('PASS: all 16 shared A/B components match the saved system content (32 targets).')
    print('Stock boot chain and UBI compared byte-for-byte; regenerated RSA-PSS signatures verified separately.')


def export(pkg, output, text_only=False):
    fs.require(not output.exists(), 'destination already exists: '+str(output))
    data = fw.squash_payload((pkg/'root.squashfs').read_bytes())
    os.umask(0o077)
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as td:
        scratch = Path(td)
        file = scratch/'root.sqfs'
        file.write_bytes(data)
        fs.extract(file, scratch/'root')
        if text_only:
            return editable.export_text(scratch/'root', output, matched=not (pkg/"build.json").is_file())
        (scratch/'root').rename(output)
    print('Private, read-only image contents (no writable overlay or console device):', output)


def check_baseline(pkg):
    compare_candidate(pkg, json.loads((fw.board.TARGET/'profiles/current.json').read_text()))


if __name__ == '__main__':
    from . import release
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('package', type=Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--unpack', type=Path)
    mode.add_argument('--edit', type=Path)
    args = p.parse_args()
    base = Path(os.environ.get('RG_INPUT', fw.DEFAULT))
    pkg = args.package.resolve()
    legacy = (pkg/"build.json").is_file()
    if legacy:
        release.verify(base, pkg)
    else:
        from . import phy13, vendor
        if vendor.DATA.is_dir():
            base = vendor.DATA
        fw.WORK.mkdir(exist_ok=True)
        phy13.verify(base, phy13.BEFORE, pkg, matched=True)
    if args.unpack:
        export(pkg, args.unpack)
    else:
        if legacy and not json.loads((pkg/"build.json").read_text()).get("baseline_checked"):
            check_baseline(pkg)
        if args.edit:
            export(pkg, args.edit, text_only=True)
