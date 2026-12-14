"""Only QEMU's private simulation. No host disks, USB or network bridges."""
from pathlib import Path
import os, sys, subprocess, argparse, xml.etree.ElementTree as ET
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rg500l import firmware, layout
WORK = ROOT/'work/uboot'


def command(port, slot='a'):
    base = Path(os.getenv('RG_INPUT', firmware.DEFAULT))
    sizes = layout.validate(ET.fromstring(layout.render(base/firmware.FACTORY/layout.SCATTER)))
    parts = ','.join(f'{size//1024}k({name})' for name, (_, size) in sizes.items() if name != 'pmt')
    args = f'console=ttyAMA0 bootslot={slot} ubi.mtd=29 nandsim.id_bytes=0x2c,0xd3,0x90,0x26 mtdparts=rgtest:{parts}'
    local = WORK/'qemu/usr'
    exe = local/'bin/qemu-system-aarch64'
    cmd = ['qemu-system-aarch64']
    if exe.exists():
        cmd = ['env', 'LD_LIBRARY_PATH='+str(local/'lib'), str(exe), '-L', str(local/'share/qemu')]
    return cmd + ['-M', 'virt', '-cpu', 'cortex-a53', '-m', '768M', '-nographic', '-monitor', 'none',
                  '-nodefaults', '-serial', 'stdio', '-no-reboot',
                  '-netdev', f'user,id=lan,restrict=on,hostfwd=tcp:127.0.0.1:{port}-:80',
                  '-device', 'virtio-net-device,netdev=lan', '-kernel', str(WORK/'qemu.Image'),
                  '-append', args]


if __name__ == '__main__':
    subprocess.run(command(18080), check=True)
