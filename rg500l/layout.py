"""Generate a Factory-derived scatter and compare an offline PMT dump (no device access)."""
from pathlib import Path
import argparse
import hashlib
import struct
import xml.etree.ElementTree as ET

MIB = 1 << 20
BLOCK = 0x40000
PMT = 0x3fe80000
MARKER = 0xffff0004
SCATTER = 'MT6890_openwrt_scatter.xml'
FACTORY_HASH = '0103516bc34bfc25da9d28318db16efa5f8f6789c648e3d8a0da2e96a29143ac'
SIGNED = {p: p + '-verified.img' for p in
          'spmfw pi_img dpm medmcu sspm mcupm lk tee boot loader_ext'.split()}
SIGNED.update(md1img='modem-verified.img', md1dsp='dsp-verified.bin')
IMAGES = dict(SIGNED, mcf1='MCF_OTA_1.img', mcf2='MCF_OTA_2.img',
              rootfs_sig='root_ro.sig', rootfs='root.squashfs')
TARGETS = {k+'_'+slot: v for slot in 'ab' for k, v in IMAGES.items()}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def rows(tree):
    parts = tree.findall('./storage_type/partition_index')
    check(len(parts) == 50 and tree.findtext('.//check_plat') == 'yes' and
          tree.findtext('./general/config_version/platform') == 'MT6890' and
          tree.find('./storage_type').get('name') == 'NAND', 'platform or partition count')
    output = {}
    for i, row in enumerate(parts):
        key = row.findtext('partition_name')
        addr, phys, size = (int(row.findtext(k), 0) for k in
                            ('linear_start_addr', 'physical_start_addr', 'partition_size'))
        check(row.get('name') == f'SYS{i}' and addr == phys and key not in output, key)
        if key == 'pmt':
            check(i == 49 and addr == MARKER and size == BLOCK*2, 'PMT marker')
            addr = PMT
        check(addr % BLOCK == size % BLOCK == 0 and size > 0, key)
        output[key] = addr, size
    return output


def render(factory):
    raw = factory.read_bytes()
    check(hashlib.sha256(raw).hexdigest() == FACTORY_HASH, 'unrecognized Factory XML')
    tree = ET.fromstring(raw)
    source = rows(tree)
    cursor = 0
    for row in tree.findall('./storage_type/partition_index'):
        key = row.findtext('partition_name')
        start, size = source[key]
        if key in ('rootfs_a', 'rootfs_b'):
            check(size == 64*MIB, key)
            size = 256*MIB
            row.find('partition_size').text = hex(size)
        if key != 'pmt':
            check(cursor + size <= PMT, 'PMT collision')
            for tag in ('linear_start_addr', 'physical_start_addr'):
                row.find(tag).text = hex(cursor)
            cursor += size
        row.find('file_name').text = TARGETS.get(key, 'NONE')
        row.find('is_download').text = 'true' if key in TARGETS else 'false'
        if key in ('preloader', 'preloader_backup'):
            row.find('is_upgradable').text = 'false'
    check(cursor == 0x3e500000, 'unexpected NAND use')
    result = ET.tostring(tree, encoding='utf-8', xml_declaration=True, short_empty_elements=False) + b'\n'
    validate(ET.fromstring(result))
    return result


def validate(tree):
    layout = rows(tree)
    for row in tree.findall('./storage_type/partition_index'):
        key = row.findtext('partition_name')
        check(row.findtext('file_name') == TARGETS.get(key, 'NONE') and
              row.findtext('is_download') == ('true' if key in TARGETS else 'false'), key)
        check(row.findtext('is_upgradable') == ('true' if key in TARGETS else 'false'), key)
        if key in TARGETS:
            check(row.findtext('operation_type') == 'UPDATE', key)
        if key == 'user_data':
            check(row.findtext('operation_type') == 'NEEDRESIZE', key)
    check(set(TARGETS) <= set(layout) and len(TARGETS) == 32, 'image map')
    cursor = 0
    for key, (offset, size) in layout.items():
        if key != 'pmt':
            check(offset == cursor and offset+size <= PMT, key)
            cursor = offset+size
    for key, value in {'rootfs_a': (0x13600000, 256*MIB), 'md1img_b': (0x23600000, 80*MIB),
                       'rootfs_b': (0x2bc00000, 256*MIB), 'loader_ext_a': (0x3bc00000, MIB),
                       'user_data': (0x3c500000, 32*MIB), 'pmt': (PMT, 2*BLOCK)}.items():
        check(layout[key] == value, key)
    return layout


def pmt(path):
    check(path.is_file() and path.stat().st_size == 2*BLOCK, 'expected 512 KiB PMT dump')
    data = path.read_bytes()
    check(data[:4] == b'3vTP' and data[BLOCK:BLOCK+4] == b'3TPM', 'PMT identifiers')
    check(data[8:4808] == data[BLOCK+8:BLOCK+4808], 'PMT copies disagree')
    result = {}
    end = 0
    for pos in range(8, 4808, 96):
        name, size, tag, start, flags = struct.unpack_from('<64sQQQQ', data, pos)
        key = name.partition(b'\0')[0].decode('ascii')
        check(key and key not in result and start == end and start % BLOCK == 0
              and size > 0 and size % BLOCK == 0, 'bad PMT record ' + key)
        result[key] = start, size
        end = start + size
    check(result.get('pmt') == (PMT, BLOCK*2), 'unexpected NAND geometry')
    return result


def compare(expected, actual):
    check(list(expected) == list(actual), 'partition names or order differ')
    diff = []
    for k, (off, size) in expected.items():
        addr, length = actual[k]
        if k == 'user_data' and addr == off and size <= length <= PMT-addr:
            continue
        if (addr, length) != (off, size):
            diff.append(f'{k}: PMT {addr:#x}+{length:#x}, XML {off:#x}+{size:#x}')
    return diff


def table(factory, old, new):
    check(list(factory) == list(old) == list(new), 'order')
    lines = ['index\tpartition\tFactory_start\tFactory_bytes\tBackup_start\tBackup_bytes\tTarget_start\tTarget_bytes\tfile']
    for i, k in enumerate(new):
        fields = [str(i), k]
        for src in (factory, old, new):
            addr, size = src[k]
            fields.extend([f'0x{addr:08X}', str(size)])
        lines.append('\t'.join(fields + [TARGETS.get(k, '-')]))
    return '\n'.join(lines) + '\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Offline comparison only. No flash or USB commands.')
    parser.add_argument('dump', type=Path)
    parser.add_argument('--scatter', type=Path, default=Path(__file__).with_name(SCATTER))
    args = parser.parse_args()
    try:
        diff = compare(validate(ET.parse(args.scatter)), pmt(args.dump))
    except (ValueError, KeyError, OSError, ET.ParseError) as exc:
        raise SystemExit('STOP: ' + str(exc))
    if diff:
        print(*diff, sep='\n')
        raise SystemExit('STOP: layout mismatch. Do not use Download Only.')
    print('50 PMT entries match the target layout. No check of device identity, signatures or NAND health.')
