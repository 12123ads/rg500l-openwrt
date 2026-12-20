import unittest

from cryptography.exceptions import InvalidSignature

from kernel import mtk
from firmware import TOP, abrelease, mtdpolicy, ubi
from firmware.sim import abpreloader as factory


class FactoryPreloader(unittest.TestCase):
    def test_changed_backup_padding(self):
        program = b"fixture program"
        window = program.ljust(ubi.PEB, b"\xff")
        prefix = bytes(ubi.PEB)
        corrupt = prefix + window[:-1] + b"\0"
        with self.assertRaisesRegex(ValueError, "backup"):
            factory.window_images(program, [prefix + window, corrupt], mtk.sha(window).hex())

    def test_factory_option_stays_outside_board_release(self):
        with self.assertRaisesRegex(ValueError, "Preloader"):
            abrelease._payload_region(factory.PROGRAM_NAME)
        for slot in ("a", "b"):
            self.assertEqual([row[3] for row in mtdpolicy.release_policy(slot, serial=12)[:2]],
                             [False, False])

    def test_signatures_and_crossed_inputs(self):
        inputs = TOP / "private/input"
        actual = inputs / "RG500L_Restore" / factory.PROGRAM_NAME
        if not actual.is_file():
            self.skipTest("requires the 013424 factory GFH")
        program = actual.read_bytes()
        keys = (mtk.FACTORY_013424, mtk.FACTORY_013424)
        factory.check_gfh(program, 228516, factory.FACTORY_PROGRAM, keys)
        for offset, reason in ((320, ValueError), (-1644+0x430, InvalidSignature), (-1, InvalidSignature)):
            with self.subTest(offset=offset):
                changed = bytearray(program)
                changed[offset] ^= 1
                # Give the altered bytes their own outer digest. The inner
                # content binding or RSA signature must still reject them.
                with self.assertRaises(reason):
                    factory.check_gfh(changed, 228516, mtk.sha(changed).hex(), keys)
        with self.assertRaisesRegex(ValueError, "signing key"):
            factory.check_gfh(program, 228516, factory.FACTORY_PROGRAM, (mtk.ROOT, mtk.IMAGE))
        other = inputs / "RG500L-EU_Factory/RG500L-EU_Factory" / factory.PROGRAM_NAME
        if other.is_file():
            with self.assertRaisesRegex(ValueError, "length"):
                factory.check_gfh(other.read_bytes(), 228516, factory.FACTORY_PROGRAM, keys)
