"""Offline MT6890 test signing, restricted to this board's image formats."""
import hashlib
import struct
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from .rootfs import require

ROOT = "edf343d880317d38c6cd9ba2ab77505156045024cd6cfdb0a7addda997bebe68"
IMAGE = "051e3c5a1d927b9c756a339e62ed04124d9e3f54246c66fb3202ecffeae26a87"
ORIGINAL = "91cdfb7990b480449659bbc8db3a5bdf1279c95ad1121603bba7e99e24a92e0b"
MARK = bytes.fromhex("88168858")
PSS = padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32)
OID = bytes.fromhex("06076086769316")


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


def certificates(block, original=False):
    cursor = 0
    certs = []
    expected = (ORIGINAL, ORIGINAL) if original else (ROOT, IMAGE)
    for num, keyid in enumerate(expected, 1):
        names = (b"cert1", b"cert1md") if num == 1 else (b"cert2",)
        require(block[cursor:cursor+4] == MARK and
                block[cursor+8:cursor+40].rstrip(b"\0") in names, "bad cert wrapper")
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


def check_pair(pair, payload, header, original=False):
    cert1, cert2 = certificates(pair, original)
    attrs = cert2[3]
    require(attrs[OID+b"\x02\x01"][1] == b"\0" + sha(payload), "payload hash")
    require(attrs[OID+b"\x02\x04"][1] == b"\0" + (sha(header) if header else b"\0"), "header hash")
    if header[8:15] == b"md1rom\0" and not original:
        require(payload[1540:1548] == bytes.fromhex("4d4d4d0114020202"), "MD key descriptor")
        require(cert1[3][OID+b"\x01\x03"][1] == b"\0" + sha(payload[1548:2072]), "MD key binding")
    return cert1, cert2


PARTS = {
    "boot": ["ANDROID!"], "md1img": ["md1rom", "md1drdi"], "md1dsp": ["md1dsp"],
    "spmfw": ["spmfw"], "pi_img": ["pi_img"], "dpm": ["dpmpm", "dpmdm", "dpmpt"],
    "medmcu": ["tinysys-medmcu-RV33_A"] + [f"medhw-gc{i}-{mem}" for i in range(3) for mem in ("pm", "dm")],
    "sspm": ["tinysys-sspm"], "mcupm": ["tinysys-mcupm-RV33_A"],
    "lk": ["lk", "aee_lk", "lk_main_dtb"], "tee": ["atf"], "loader_ext": ["loader_ext_dram"],
}


def segments(raw, name, original=False):
    records = []
    pos = 0
    names = PARTS
    for number, part in enumerate(names[name]):
        if part == "ANDROID!":
            require(raw[:8] == b"ANDROID!" and u32(raw, 36) == 2048 and
                    u32(raw, 40) == 2 and u32(raw, 16) == u32(raw, 24) == 0, "Android boot v2")
            hsize = 2048
            cert = hsize + align(u32(raw, 8), hsize) + align(u32(raw, 1648), hsize)
        else:
            require(raw[pos:pos+4] == MARK and raw[pos+8:pos+40].rstrip(b"\0").decode() == part,
                    "MTK partition header " + part)
            hsize = u32(raw, pos+52)
            require(hsize == 512, "MTK header length")
            cert = pos + hsize + align(u32(raw, pos+4))
        header, data = raw[pos:pos+hsize], raw[pos+hsize:cert]
        second = cert + 512 + align(u32(raw, cert+4))
        end = second + 512 + align(u32(raw, second+4))
        require(u32(raw, second+64) == int(number == len(names[name])-1), "segment ordering")
        pair = raw[cert:end]
        check_pair(pair, data, header, original)
        records.append((header, data, pair))
        pos = end
    require(pos == len(raw) or (original and raw[pos:] == b"\xff" * (len(raw)-pos)), "unexpected trailer")
    return records


class TestSigner:
    def __init__(self, key_dir):
        self.keys = []
        for name, wanted in (("ROOT", ROOT), ("IMAGE", IMAGE)):
            key = serialization.load_pem_private_key((key_dir / (name + "_prvk.pem")).read_bytes(), None)
            require(fingerprint(key.public_key()) == wanted, name + " test key mismatch")
            self.keys.append(key)

    def sign_pair(self, template, data, header=b""):
        certs = certificates(template)
        output = bytearray(template)
        for idx, (start, end, _, fields) in enumerate(certs):
            if idx:
                for tag, value in ((1, data), (4, header)):
                    content = fields[OID+bytes([2, tag])][0]
                    if not value:
                        require(tag == 4 and content == b"\x03\x02\0\0", "header type")
                        continue
                    require(content[:3] == b"\x03\x21\0" and output.count(content, start, end) == 1, "hash field")
                    offset = output.index(content, start, end) + 3
                    output[offset:offset+32] = sha(value)
            tbs = bytes(output[start+4:start+8+int.from_bytes(output[start+6:start+8], "big")])
            output[end-256:end] = self.keys[idx].sign(tbs, PSS, hashes.SHA256())
        pair = bytes(output)
        check_pair(pair, data, header)
        return pair

    def sign_parts(self, backup, reference, name):
        parts = segments(backup, name, original=True)
        templates = segments(reference, name)
        output = bytearray()
        for (header, data, _), (_, _, template) in zip(parts, templates, strict=True):
            output.extend(header + data + self.sign_pair(template, data, header))
        return bytes(output)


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
