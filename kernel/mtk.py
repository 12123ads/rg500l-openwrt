"""MT6890 boot and detached root volume signatures."""
import hashlib
from pathlib import Path
import struct
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

ROOT = "edf343d880317d38c6cd9ba2ab77505156045024cd6cfdb0a7addda997bebe68"
IMAGE = "051e3c5a1d927b9c756a339e62ed04124d9e3f54246c66fb3202ecffeae26a87"
FACTORY_013424 = "91cdfb7990b480449659bbc8db3a5bdf1279c95ad1121603bba7e99e24a92e0b"
MARK = bytes.fromhex("88168858")
PSS = padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32)
OID = bytes.fromhex("06076086769316")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).digest()


def fingerprint(key):
    return sha(key.public_bytes(serialization.Encoding.DER,
                                serialization.PublicFormat.SubjectPublicKeyInfo)).hex()


def u32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def align(size, unit=16):
    return (size + unit - 1) // unit * unit


def der_items(raw):
    start = 0
    while start < len(raw):
        require(start + 2 <= len(raw), "short DER tag")
        size = raw[start+1]
        offset = start + 2
        if size >= 128:
            width = size & 127
            require(1 <= width <= 3, "DER length")
            size = int.from_bytes(raw[offset:offset+width], "big")
            offset += width
        end = offset + size
        require(end <= len(raw), "short DER")
        yield raw[start:end], raw[offset:end]
        start = end


def certificates(block, *, last=True):
    return _certificates(block, (ROOT, IMAGE), last=last)


def _certificates(block, keyids, *, last):
    cursor = 0
    certs = []
    for num, keyid in enumerate(keyids, 1):
        require(len(block) >= cursor + 512 and block[cursor:cursor+4] == MARK and
                block[cursor+8:cursor+40].rstrip(b"\0") == f"cert{num}".encode(), "bad cert wrapper")
        if num == 2:
            require(type(last) is bool and u32(block, cursor+64) == int(last), "segment ordering")
        size = u32(block, cursor+4)
        start = cursor + 512
        end = start + size
        cursor = align(end)
        require(cursor <= len(block) and not any(block[end:cursor]), "cert pad")
        outer, = der_items(block[start:end])
        tbs, alg, signature = der_items(outer[1])
        require(alg[1].startswith(bytes.fromhex("06092a864886f70d01010a")) and
                signature[0][:5] == bytes.fromhex("0382010100"), "RSA-PSS")
        fields = list(der_items(tbs[1]))
        public = serialization.load_der_public_key(fields[6][0])
        require(fingerprint(public) == keyid, f"wrong key in cert{num}")
        public.verify(signature[1][1:], tbs[0], PSS, hashes.SHA256())
        attrs = {key[0]: val for key, val in zip(fields[7::2], fields[8::2], strict=True)}
        certs.append((start, end, fields[6][0], attrs))
    require(certs[0][3][OID+b"\x01\x02"][0] == certs[1][2], "image key not bound to cert1")
    require(len(block) == cursor, "extra bytes after cert2")
    return certs


def check_pair(pair, payload, header, *, last=True):
    _check_pair(pair, payload, header, (ROOT, IMAGE), last=last)


def check_013424_pair(pair, payload, header):
    """Verify original 013424 evidence under its separate factory trust anchor."""
    _check_pair(pair, payload, header, (FACTORY_013424, FACTORY_013424), last=True)


def _check_pair(pair, payload, header, keyids, *, last):
    _, cert2 = _certificates(pair, keyids, last=last)
    attrs = cert2[3]
    require(attrs[OID+b"\x02\x01"][1] == b"\0" + sha(payload), "payload hash")
    expected = sha(header) if header else b"\0"
    require(attrs[OID+b"\x02\x04"][1] == b"\0" + expected, "header hash")


class TestSigner:
    def __init__(self, key_dir):
        self.keys = []
        for name, wanted in (("ROOT", ROOT), ("IMAGE", IMAGE)):
            key = serialization.load_pem_private_key((key_dir / (name + "_prvk.pem")).read_bytes(), None)
            require(fingerprint(key.public_key()) == wanted, name + " test key mismatch")
            self.keys.append(key)

    def sign_pair(self, template, data, header, *, last=True):
        certs = certificates(template, last=last)
        output = bytearray(template)
        for idx, (start, end, _, fields) in enumerate(certs):
            if idx:
                for tag, value in ((1, data), (4, header)):
                    content = fields[OID+bytes([2, tag])][0]
                    if tag == 4 and not header:
                        require(content == b"\x03\x02\0\0", "expected detached root signature")
                        continue
                    require(content[:3] == b"\x03\x21\0" and output.count(content, start, end) == 1, "hash field")
                    offset = output.index(content, start, end) + 3
                    output[offset:offset+32] = sha(value)
            tbs = bytes(output[start+4:start+8+int.from_bytes(output[start+6:start+8], "big")])
            output[end-256:end] = self.keys[idx].sign(tbs, PSS, hashes.SHA256())
        pair = bytes(output)
        check_pair(pair, data, header, last=last)
        return pair


def boot_tree(raw):
    start = 2048 + align(u32(raw, 8), 2048)
    table = raw[start:start+u32(raw, 1648)]
    magic, size, head, width, count, offset = struct.unpack_from(">6I", table)
    require((magic, size, head, width, count, offset) == (0xd7b7ab1e, len(table), 32, 32, 1, 32),
            "DT table")
    length, pos = struct.unpack_from(">II", table, offset)
    dtb = table[pos:pos+length]
    require(len(dtb) == length and struct.unpack_from(">II", dtb) == (0xd00dfeed, length), "FDT")
    return dtb


HOST_TAINT = Path("/proc/sys/kernel/tainted")


def check_host():
    # Linux TAINT_MACHINE_CHECK, BAD_PAGE, DIE and SOFTLOCKUP. An oops
    # may leave RCU and USB enumeration wedged even if adb still responds.
    value = HOST_TAINT.read_text().strip()
    require(value.isascii() and value.isdecimal(), "missing Linux host health data")
    require(not int(value) & ((1 << 4) | (1 << 5) | (1 << 7) | (1 << 14)),
            "host kernel fault; stop flashing, reboot host and verify again")
