"""Offline RG500L-EU build and verification. No flash or transport operations."""
import hashlib
import json
from pathlib import Path
import struct
import xml.etree.ElementTree as ET

from . import INPUTS, ROOT, board, layout, mtk, rootfs
from .rootfs import require

WORK = ROOT / 'work'
DEFAULT = ROOT / 'private/input'
FACTORY = Path('RG500L-EU_Factory/RG500L-EU_Factory')
OCPU = Path('RG500LEU_OCPU_')
KEYS = WORK / ('reference/lg6851f_sign_tool/fg370-2305-opensdk/mtk/tools/common/'
               'security/sign_master/hsm_test_keys/RSA2048')
AGENT = ('DA_BR.bin', 'flash.xml', 'flash.xsd')
LIMIT = 32 * layout.MIB
OCPU_PARTS = frozenset({'loader_ext', 'lk', 'tee', 'boot'})


def digest(path):
    with path.open('rb') as fp:
        return hashlib.file_digest(fp, 'sha256').hexdigest()


def authenticate(base):
    sources = json.loads(INPUTS.read_text())
    for name, wanted in sources.items():
        require(digest(base / name) == wanted, f'input changed: {name}')
        if name.startswith('Backup/') and name.endswith('_a') and name != 'Backup/rootfs_a':
            require(sources[name[:-1] + 'b'] == wanted, f'A/B mismatch: {name}')
    return sources


def squash_payload(ubi):
    data = rootfs.read_ubi(ubi, fresh=True)
    used = struct.unpack_from('<Q', data, 40)[0]
    end = mtk.align(used, rootfs.PAGE)
    require(data[:4] == b'hsqs' and 96 <= used <= len(data) and
            struct.unpack_from('<I', data, 12)[0] == rootfs.PEB and
            struct.unpack_from('<H', data, 20)[0] == 4, 'expected XZ SquashFS')
    require(end <= len(data) and not any(data[used:end]) and
            data[end:] == b'\xff' * (len(data)-end), 'unexpected padding')
    return data[:mtk.align(used)]


def mcf(raw):
    # Determine the end from JFFS2 node lengths, not a potentially lossy rstrip.
    pos = 0
    while pos + 12 <= len(raw) and raw[pos:pos+2] == b'\x85\x19':
        size = mtk.u32(raw, pos + 4)
        require(12 <= size <= len(raw) - pos, 'MCF node')
        pos += mtk.align(size, 4)
    require(0 < pos < len(raw) and raw[pos:] == b'\xff' * (len(raw) - pos), 'MCF trailer')
    return raw[:pos]


def template(base, name):
    folder = OCPU if name in OCPU_PARTS or name == 'md1img' else FACTORY
    return (base / folder / layout.SIGNED[name]).read_bytes()


def emit(base, pkg, temp, edits=None):
    from .userspace import input_stamp
    stamp = WORK / "compiled/source.sha256"
    require(stamp.is_file() and stamp.read_text().strip() == input_stamp(),
            "missing or outdated IPKs: run make compile")
    authenticate(base)
    backup = base / 'Backup'
    factory = base / FACTORY
    signer = mtk.TestSigner(KEYS)
    original = rootfs.read_ubi(rootfs.checked(backup/'rootfs_a'))
    length = struct.unpack_from('<Q', original, 40)[0]
    signature = (backup/'rootfs_sig_a').read_bytes()
    mtk.check_pair(signature[:3680], original[:mtk.align(length)], b'', original=True)
    require(signature[3680:] == b'\xff' * (len(signature)-3680), 'rootfs_sig trailer')
    pkg.mkdir()
    (pkg / 'download_agent').mkdir()
    for name in AGENT:
        rel = Path('download_agent') / name
        (pkg / rel).write_bytes((factory / rel).read_bytes())
    xml = layout.render(factory / layout.SCATTER)
    (pkg / layout.SCATTER).write_bytes(xml)
    mapping = layout.validate(ET.fromstring(xml))
    old = layout.pmt(backup / 'pmt')
    (pkg / 'partitions.tsv').write_text(layout.table(
        layout.rows(ET.parse(factory / layout.SCATTER)), old, mapping))
    info, assembled = board.rebuild(template(base, 'boot'), template(base, 'lk'),
                         (backup/'boot_a').read_bytes(), temp/'board')
    for name, filename in layout.SIGNED.items():
        if name in OCPU_PARTS:
            image = assembled[name] if name in assembled else template(base, name)
            mtk.segments(image, name)
        else:
            original = (backup / (name + '_a')).read_bytes()
            image = signer.sign_parts(original, template(base, name), name)
        (pkg / filename).write_bytes(image)
    for name in ('mcf1', 'mcf2'):
        (pkg / layout.IMAGES[name]).write_bytes(mcf((backup / (name + '_a')).read_bytes()))
    print('OCPU chain verified; modem, DSP and platform payloads signed. Rebuilding OpenWrt ...', flush=True)
    ubi, payload, report = rootfs.build(backup, temp / 'unsigned', temp, WORK / 'compiled', edits)
    require(squash_payload(ubi) == payload, 'signed range mismatch')
    (pkg / layout.IMAGES['rootfs']).write_bytes(ubi)
    sig = signer.sign_pair((base / OCPU / 'root_ro.sig').read_bytes(), payload)
    (pkg / layout.IMAGES['rootfs_sig']).write_bytes(sig)
    report.update(status='Current B-slot composition; offline rebuild only. Known LAN and kernel module faults.', board=info,
                  signed_rootfs_bytes=len(payload), signed_rootfs_sha256=mtk.sha(payload).hex(),
                  public_keys_sha256=[mtk.ROOT, mtk.IMAGE])
    return report


def verify_images(base, pkg):
    backup = base / 'Backup'
    factory = base / FACTORY
    for name in AGENT:
        rel = Path('download_agent') / name
        require(digest(pkg / rel) == digest(factory / rel), name)
    entry = ET.parse(pkg / 'download_agent/flash.xml')
    require(entry.findtext('scatter') == '../' + layout.SCATTER and
            entry.findtext('dagent') == 'DA_BR.bin', 'flash entry')
    xml = (pkg / layout.SCATTER).read_bytes()
    require(xml == layout.render(factory / layout.SCATTER), 'unexpected XML deviation')
    mapping = layout.validate(ET.fromstring(xml))
    for name, f in layout.TARGETS.items():
        n = (pkg / f).stat().st_size
        require(0 < n < LIMIT and mtk.align(n, rootfs.PAGE) <= mapping[name][1], f'size: {name}')
    segments = {}
    for name, filename in layout.SIGNED.items():
        actual = mtk.segments((pkg / filename).read_bytes(), name)
        if name in OCPU_PARTS:
            require((pkg/filename).read_bytes() == template(base, name), 'stock image changed: '+name)
            expected = mtk.segments(template(base, name), name)
        else:
            expected = mtk.segments((backup / (name + '_a')).read_bytes(), name, original=True)
        refs = mtk.segments(template(base, name), name)
        hashes = []
        for (h, data, sig), (src_h, src_data, _), (_, _, ref) in zip(actual, expected, refs, strict=True):
            require(h == src_h and data == src_data, 'source payload mismatch: ' + name)
            # Preserve the original SDK certificate policy and wrapper, including segment ordering.
            for i, ((s, e, _, attrs), (rs, re, _, fields)) in enumerate(zip(
                    mtk.certificates(sig), mtk.certificates(ref), strict=True)):
                require((s, e) == (rs, re) and sig[s-512:s] == ref[rs-512:rs], 'wrapper ' + name)
                skip = set() if i == 0 else {mtk.OID + b'\x02\x01', mtk.OID + b'\x02\x04'}
                require(set(attrs) == set(fields) and all(attrs[k] == fields[k] for k in fields.keys()-skip),
                        'cert metadata ' + name)
            hashes.append(mtk.sha(h + data).hex())
        segments[name] = hashes
    for name in ('mcf1', 'mcf2'):
        image = (pkg / layout.IMAGES[name]).read_bytes()
        src = (backup / (name + '_a')).read_bytes()
        require(image == mcf(src) and image.ljust(len(src), b'\xff') == src, 'MCF mismatch')
    boot = (pkg / layout.SIGNED['boot']).read_bytes()
    board.check_current(boot, (pkg/layout.SIGNED['lk']).read_bytes())
    payload = squash_payload((pkg / layout.IMAGES['rootfs']).read_bytes())
    mtk.check_pair((pkg / layout.IMAGES['rootfs_sig']).read_bytes(), payload, b'')
    return dict(segment_sha256=segments,
                component_sources={n: "RG500LEU_OCPU_" if n in OCPU_PARTS else "Backup"
                                   for n in layout.SIGNED}, signed_segments=sum(map(len, segments.values()))+1,
                partition_count=len(mapping), download_count=len(layout.TARGETS),
                max_image_bytes=max((pkg / f).stat().st_size for f in layout.TARGETS.values()))
