"""Exercise the signed candidate up to the OCPU kernel's first instructions.

QEMU virt cannot emulate MT6890 peripherals. Emulate the observed register and
RAM handoff, not LK itself. Only run the unpacked payload in the guest.
"""
import gzip
import struct
import subprocess
import qemu
from rg500l import mtk


def test_entry():
    w = qemu.WORK
    img = (qemu.ROOT/'dist/recovery/boot_a-LAB-UNTESTED.img').read_bytes()
    (header, data, _), = mtk.segments(img, 'boot')
    raw = gzip.decompress(data[:mtk.u32(header, 8)])
    (w/'mt.Image').write_bytes(raw)
    (w/'mt.dtb').write_bytes(mtk.boot_tree(img))
    # A minimal ARM64 Image at 0x44000000 avoids QEMU's own DT at RAM base.
    # ldr x0,dt; mov x1,xzr; mov x2,xzr; mov x3,xzr; ldr x4,entry; br x4
    stub = struct.pack('<II6Q4sI', 0x14000010, 0, 0x4000000, 104, 10, 0, 0, 0, b'ARMd', 0)
    stub += struct.pack('<6IQQ', 0x580000c0, 0xaa1f03e1, 0xaa1f03e2, 0xaa1f03e3,
                        0x58000084, 0xd61f0080, 0x42f00000, 0x40080000)
    (w/'stub.bin').write_bytes(stub)
    cmd = qemu.command(18085)
    cmd = cmd[:cmd.index('-netdev')] + ['-kernel', str(w/'stub.bin')]
    for name, addr in [('mt.Image', '0x40080000'), ('mt.dtb', '0x42f00000')]:
        cmd += ['-device', f'loader,file={w/name},addr={addr},force-raw=on']
    trace = w/'mt.trace'
    trace.unlink(missing_ok=True)
    try:
        subprocess.run(cmd+['-d', 'in_asm', '-D', str(trace)], timeout=1.5, check=True)
    except subprocess.TimeoutExpired:
        pass
    log = trace.read_text()
    hits = [s.split()[1] for s in log.splitlines() if s.startswith('0x40080000:')]
    expected = [f'{mtk.u32(raw, off):08x}' for off in (0, 0x100000)]
    assert hits[:2] == expected, (hits, expected)
    print('PASS: unpacked boot_a: U-Boot -> OCPU kernel entry at 0x40080000')


if __name__ == '__main__':
    test_entry()
