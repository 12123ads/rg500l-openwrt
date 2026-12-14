"""End-to-end check: U-Boot -> Linux -> initramfs -> HTTP -> NAND simulator."""
from http.client import HTTPConnection
from pathlib import Path
import socket
import subprocess
import time
import qemu

IMAGE = qemu.ROOT/'dist/recovery/RG500L-AB256-A.rgu'
WEB = Path(__file__).with_name('index.html')
PORT = 18081


def http(path, data=None, code=200, extra=None, method=None):
    conn = HTTPConnection('127.0.0.1', PORT, timeout=90)
    try:
        conn.request(method or ('POST' if data is not None else 'GET'), path, body=data,
                     headers={'X-RG500L': '1'} if extra is None else extra)
        res = conn.getresponse()
        body = res.read()
        assert res.status == code, (path, res.status, body[:300])
        return body
    finally:
        conn.close()


def boot(slot):
    path = qemu.WORK/f'test-{slot}.log'
    with path.open('w') as log:
        p = subprocess.Popen(qemu.command(PORT, slot), stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(200):
            text = path.read_text(errors='replace')
            if p.poll() is not None or 'Kernel panic' in text:
                break
            if 'RG500L: http://' in text:
                assert 'U-Boot 2025.10' in text and 'RG500L: Linux 40080000' in text
                assert 'RG500L: RAM rescue init' in text
                return p
            time.sleep(.1)
        raise AssertionError('boot failed: '+text[-800:])
    except BaseException:
        p.terminate()
        p.wait()
        raise


def check():
    data = IMAGE.read_bytes()
    guest = boot('b')
    try:
        http('/status', code=409)
        http('/upload', b'', code=409)
        print('PASS: slot mismatch locks writes')
    finally:
        guest.terminate()
        guest.wait()
    guest = boot('a')
    try:
        assert http('/') == WEB.read_bytes()
        assert http('/status') == b'qemu'
        http('/upload', b'', code=403, extra={})
        http('/upload', b'', code=403, extra={'Host':'bad.invalid','X-RG500L':'1'})
        http('/upload', b'', code=413, extra={'Content-Length':'999999999','X-RG500L':'1'})
        http('/write/test', b'', code=409)
        print('PASS: web UI, request guards and size limits')
        with socket.create_connection(('127.0.0.1', PORT), timeout=5) as s:
            s.sendall(f'POST /upload HTTP/1.1\r\nHost: 127.0.0.1:{PORT}\r\nX-RG500L: 1\r\nContent-Length: {len(data)}\r\n\r\n'.encode()+data[:65536])
        http('/write/test', b'', code=409)
        http('/upload', bytes(1 << 20), code=422)
        http('/upload', data[:-1]+bytes([data[-1]^1]), code=422)
        assert b'rootfs_a verified' not in (qemu.WORK/'test-a.log').read_bytes()
        print('PASS: interrupted upload, wrong format, altered signed package')
        target = http('/upload', data).decode('ascii')
        assert target.startswith('/write/') and len(target) == 39
        http('/write/wrong', b'', code=409)
        print('PASS: authenticated, awaiting explicit confirmation')
        print(http(target, b'').decode())
        assert http('/status') == b'done'
        http(target, b'', code=409)
        assert 'rootfs_a verified; mounted OpenWrt 23.05.3' in (qemu.WORK/'test-a.log').read_text()
        print('PASS: simulated NAND write, readback of UBI and signature, replay blocked')
        http('/reboot', b'')
        guest.wait(timeout=10)
        assert guest.returncode == 0
        print('PASS: reboot')
    finally:
        guest.terminate()
        guest.wait()


if __name__ == '__main__':
    check()
