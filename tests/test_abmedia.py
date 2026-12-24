import hashlib
from dataclasses import replace
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import WORK, abmedia, persistcheck as pc, ubi, upgrade


class ReleaseMedia(unittest.TestCase):
    def test_limits(self):
        for blocks in (23, 33):
            with self.assertRaises(ValueError):
                abmedia.template(b"", "a", blocks)
        for blocks in (23, 33):
            with self.assertRaises(ValueError):
                abmedia.layout(bytes(blocks * ubi.LEB))

    def test_atomic_layout_boundary(self):
        """Fresh tables are valid Linux atomic copies, not just accepted bytes."""
        volume = bytes(24 * ubi.LEB)
        media = abmedia.layout(volume)
        self.assertEqual(len(media), 2 * ubi.PEB)
        sequences = []
        for lnum in range(2):
            peb = media[lnum * ubi.PEB:(lnum + 1) * ubi.PEB]
            vid = peb[ubi.PAGE:ubi.PAGE + 64]
            table = peb[2 * ubi.PAGE:]
            self.assertEqual(pc._ec_header(peb, lnum), abmedia._sequence(volume))
            self.assertEqual((vid[6], vid[7]), (1, pc.LAYOUT_COMPAT))
            vol, index, sqnum = pc._vid_header(vid, table, lnum, installed=True)
            self.assertEqual((vol, index), (ubi.LAYOUT, lnum))
            self.assertEqual(int.from_bytes(table[:4], "big"), 24)
            sequences.append(sqnum)
        # Small non-zero sequence numbers keep the global counter far from wrap.
        self.assertEqual(sequences, [1, 2])

    def test_real_media(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            tmp = Path(name)
            seed = tmp / "seed"
            seed.mkdir()
            (seed / "upper").mkdir()
            (seed / "upper/sentinel").write_bytes(b"local configuration")
            (seed / "work").mkdir()
            (seed / "rg-ab").mkdir(mode=0o700)
            source = tmp / "source"
            source.mkdir()
            for blocks, slot in ((24, "a"), (25, "b"), (32, "a")):
                with self.subTest(blocks=blocks):
                    # Exercise the final LEB, including the zero and erased padding boundaries.
                    (source / "payload").write_bytes(b"x" * ((blocks - 1) * ubi.LEB + 123))
                    subprocess.run([upgrade.HOST / "mksquashfs4", source, tmp / "root",
                                    "-comp", "xz", "-noD", "-processors", "1",
                                    "-noappend", "-nopad"], check=True, stdout=subprocess.DEVNULL)
                    squash = (tmp / "root").read_bytes()
                    self.assertGreater(len(squash), (blocks - 1) * ubi.LEB)
                    with self.assertRaises(ValueError):
                        abmedia.template(squash, slot, blocks - 1)
                    bundle, volume = abmedia.template(squash, slot, blocks)
                    self.assertEqual(len(volume), blocks * ubi.LEB)
                    self.assertEqual(abmedia.validate(bundle), volume)
                    target = tmp / str(blocks)
                    digest = abmedia.materialize(bundle, seed, target)
                    media = target.read_bytes()
                    self.assertEqual(digest, hashlib.sha256(media).hexdigest())
                    start = (blocks + 2) * ubi.PEB
                    self.assertEqual(media[:start], bundle.media[:start])
                    self.assertIn(b"sentinel", media[start:])
                    with self.assertRaises(FileExistsError):
                        abmedia.materialize(bundle, seed, target)
                    with self.assertRaises(ValueError):
                        abmedia.validate(replace(bundle, media=media))
                    with self.assertRaises(ValueError):
                        abmedia.validate(replace(bundle, media=bundle.media[:start]))
                    with self.assertRaises(ValueError):
                        abmedia.validate(replace(bundle, signature=bytes(3680)))
                    for offset in (ubi.PAGE + 6, ubi.PEB + 2 * ubi.PAGE,
                                   start - 1, start + 2 * ubi.PAGE + 100):
                        broken = bytearray(bundle.media)
                        broken[offset] ^= 1
                        with self.assertRaises(ValueError):
                            abmedia.validate(replace(bundle, media=bytes(broken)))
