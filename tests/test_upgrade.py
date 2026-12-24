"""Offline faults. Temporary usign keys only, no MTK signing material."""
import gzip
import io
import tarfile
import unittest
from firmware import upgrade as u


class Format(unittest.TestCase):
    def test_only_canonical_headers(self):
        for name, kind, size in (
            ("../manifest.json", tarfile.REGTYPE, 1), ("/manifest.json", tarfile.REGTYPE, 1),
            ("manifest.json", tarfile.SYMTYPE, 1), ("manifest.json", tarfile.LNKTYPE, 1),
            ("manifest.json", tarfile.XHDTYPE, 1), ("manifest.json", tarfile.DIRTYPE, 1),
            ("manifest.json", tarfile.REGTYPE, 4097), ("manifest.json", tarfile.REGTYPE, 0),
        ):
            info = tarfile.TarInfo(name)
            info.size = size
            info.type = kind
            if info.islnk() or info.issym():
                info.linkname = "../escape"
            f = io.BytesIO(info.tobuf(tarfile.USTAR_FORMAT) + bytes(4608))
            with self.subTest(name=name, kind=kind, size=size), self.assertRaises(ValueError):
                u.read_member(f, "manifest.json")
            self.assertEqual(f.tell(), 512)
        for name, limit in u.LIMITS.items():
            with self.assertRaises(ValueError):
                u.header(name, limit + 1)

    def test_bounded_single_gzip(self):
        raw = gzip.compress(bytes(4096))
        self.assertEqual(u.inflate(raw, 4096), bytes(4096))
        for invalid in (raw + raw, raw + b"\0", raw[:-1], gzip.compress(bytes(4097))):
            with self.assertRaises(ValueError):
                u.inflate(invalid, 4096)
