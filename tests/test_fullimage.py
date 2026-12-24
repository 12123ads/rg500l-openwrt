"""Read-only AB256 layout checks."""
from dataclasses import replace
import unittest

from firmware import fullimage as full, ubi


class Layout(unittest.TestCase):
    def test_baseline(self):
        layout = full.load_layout()
        self.assertEqual(layout.digest, "2c19fa3e7c00637f273ce84390eda7c947656fdc236eed432264c6f01a929461")
        self.assertEqual([layout.parts[i][0] for i in (layout.boot_index, layout.sig_index,
                                                      layout.ubi_index)],
                         ["boot_a", "rootfs_sig_a", "rootfs_a"])
        self.assertEqual(layout.capacity(24 * ubi.LEB), (24, 916))
        self.assertEqual(layout.capacity(812 * ubi.LEB), (812, 128))
        with self.assertRaises(ValueError):
            layout.capacity(812 * ubi.LEB + 1)

    def test_geometry(self):
        layout = full.load_layout()
        first, *rest = layout.parts
        for row in ((rest[0][0], *first[1:]), (first[0], 1, *first[2:]),
                    (*first[:2], 123, True), (*first[:2], 2 << 30, True)):
            with self.assertRaises(ValueError):
                replace(layout, parts=(row, *rest))
        for index in (-1, 0, layout.sig_index, layout.ubi_index, len(layout.parts), True):
            with self.assertRaises(ValueError):
                replace(layout, boot_index=index)
