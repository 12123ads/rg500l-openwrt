"""Main direct releases and deployed MED39 compatibility, including compiled PID 1."""
import gzip
import os
from pathlib import Path
import struct
import subprocess
import unittest
from unittest.mock import patch

from firmware import abbuild, abrelease, image, ubi
from tests import test_abearly


BASE = """ARM64 RELOCATABLE ARCH_MEDIATEK COMMON_CLK_MT6890 MEDIATEK_WATCHDOG
          PSTORE_CONSOLE MTD_RAW_NAND MTD_NAND_MTK MTD_UBI MTD_UBI_BLOCK
          YAFFS_FS JFFS2_LZMA PINCTRL_MT6880 NET_MEDIATEK_SOC REALTEK_PHY
          MTK_ECCCI_DRIVER MTK_NET_CCMNI USB_MTU3 USB_CONFIGFS_ECM OVERLAY_FS
          BLK_DEV_INITRD VIRTIO_NET VIRTIO_MMIO SERIAL_AMBA_PL011_CONSOLE
          INITRAMFS_FORCE WATCHDOG_SYSFS UBIFS_FS WATCHDOG_HANDLE_BOOT_ENABLED
          USB_CONFIGFS_F_FS USB_F_FS DMA_SHARED_BUFFER""".split()
BASE_CONFIG = {f"CONFIG_{option}=y" for option in BASE} | {
    'CONFIG_INITRAMFS_SOURCE="usr/rg-ubi.cpio.gz"', "CONFIG_WATCHDOG_OPEN_TIMEOUT=60",
    "CONFIG_MTD_UBI_BEB_LIMIT=20", "CONFIG_NF_FLOW_TABLE=m", "CONFIG_NFT_FLOW_OFFLOAD=m",
    "CONFIG_PANIC_TIMEOUT=1",
}
MED_CONFIG = {"CONFIG_RG500L_MED=y", "CONFIG_RG500L_MED_RESIDENT=y",
              "CONFIG_MTK_TINYSYS_MEDMCU_SUPPORT=y", "CONFIG_REGULATOR=y"}
TRANSPORT = b"RG-MED resident transport\n\0rg500l_med_start\0MED stop unconfirmed"


def kernel(ramdisk, config, transport, slot="a"):
    header = bytearray(64)
    struct.pack_into("<QQQ", header, 8, 0, image.DT_ADDR - image.LOAD_ADDR, 2)
    header[56:60] = b"ARM\x64"
    cfg = gzip.compress("\n".join(sorted(config)).encode(), mtime=0)
    return (bytes(header) + b"Linux version 6.18.67\0IKCFG_ST" + cfg + b"IKCFG_ED"
            b"rg500l,ppe-forward\0mt6890_ppe_xmit\0mt6890_ppe_forget\0"
            b"RG-AB policy ab-" + slot.encode() + b"\n" + transport + ramdisk)


class ResidentImages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = test_abearly.Early()
        fixture.setUp()
        cls.addClassCleanup(fixture.doCleanups)
        cls.folder = fixture.tmp
        tool = Path("linux-6.18.67/usr/gen_init_cpio")
        generator = cls.folder / tool
        generator.parent.mkdir(parents=True)
        subprocess.run(["cc", (image.kernel_dir() / tool).with_suffix(".c"), "-o", generator], check=True)
        cls.ramdisk = {}
        with patch.object(image, "kernel_dir", return_value=cls.folder):
            for serial in (38, 39, 40):
                fixture.tmp = cls.folder / str(serial)
                fixture.tmp.mkdir()
                squash = fixture.squash("a", serial=serial)
                volume = squash.ljust(24 * ubi.LEB, b"\xff")
                boot = fixture.tmp / "boot"
                boot.mkdir()
                cls.ramdisk[serial] = abbuild.release_initramfs(boot, squash, volume, "a", serial=serial)
        cls.volume = volume

    def check(self, serial, rd, config, transport):
        image.check_release_kernel(kernel(rd, config, transport), rd, "a", serial=serial, ppe=True)

    def test_main_rejects_med39_build_before_touching_inputs(self):
        with self.assertRaisesRegex(ValueError, "med branch"):
            abrelease.build(None, None, None, None, 39)
        env = dict(os.environ, RG_SERIAL="39")
        result = subprocess.run(["bash", "firmware/board.sh"], env=env,
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn("med branch", result.stderr)

    def test_kernel_and_pid1_profiles(self):
        old, new = self.ramdisk[38], self.ramdisk[39]
        self.check(38, old, BASE_CONFIG, b"")
        self.check(39, new, BASE_CONFIG | MED_CONFIG, TRANSPORT)
        direct = self.ramdisk[40]
        self.check(40, direct, BASE_CONFIG | {"CONFIG_REGULATOR=y"}, b"")
        for serial, rd, config, tag in [
            (38, old, BASE_CONFIG | MED_CONFIG, TRANSPORT),
            (40, direct, BASE_CONFIG | MED_CONFIG, TRANSPORT),
            (40, new, BASE_CONFIG | {"CONFIG_REGULATOR=y"}, b""),
            (39, direct, BASE_CONFIG | MED_CONFIG, TRANSPORT),
            (38, new, BASE_CONFIG, b""),
            (39, old, BASE_CONFIG | MED_CONFIG, TRANSPORT),
            (39, new, BASE_CONFIG, b""),
            (39, new, (BASE_CONFIG - {"CONFIG_PANIC_TIMEOUT=1"}) | MED_CONFIG |
             {"CONFIG_PANIC_TIMEOUT=0"}, TRANSPORT),
            (39, new, BASE_CONFIG | MED_CONFIG, TRANSPORT.replace(b"transport", b"wrong")),
            (39, new, BASE_CONFIG | MED_CONFIG, TRANSPORT.replace(b"rg500l_med_start", b"wrong")),
            *((39, new, BASE_CONFIG | (MED_CONFIG - {option}), TRANSPORT) for option in MED_CONFIG),
        ]:
            with self.subTest(serial=serial, tag=tag, missing=MED_CONFIG - config), self.assertRaises(ValueError):
                self.check(serial, rd, config, tag)

        for serial, config, tag in ((38, BASE_CONFIG, b""), (39, BASE_CONFIG | MED_CONFIG, TRANSPORT),
                                    (40, BASE_CONFIG | {"CONFIG_REGULATOR=y"}, b"")):
            for option in ("CONFIG_RG500L_MED_TRIAL=y", "CONFIG_RG500L_MED_PEER=m"):
                with self.subTest(serial=serial, option=option), self.assertRaises(ValueError):
                    self.check(serial, self.ramdisk[serial], config | {option}, tag)
            for lab in (b"RG-MED physical first-start trial", b"rg500l_med_peer_start\0",
                        b"RG-AB policy med-peer\n", b"RG-AB policy med-ram\n"):
                with self.subTest(serial=serial, lab=lab), self.assertRaises(ValueError):
                    self.check(serial, self.ramdisk[serial], config, tag + lab)

        raw = gzip.decompress(new)
        for prop in (b"/sys/kernel/rg500l_med_start", b"/proc/device-tree/chosen/rg500l,med-resident",
                     b"WDTFD"):
            self.assertIn(prop + b"\0", raw)
            bad = gzip.compress(raw.replace(prop + b"\0", b"x" * len(prop) + b"\0"), mtime=0)
            with self.subTest(missing=prop), self.assertRaises(ValueError):
                self.check(39, bad, BASE_CONFIG | MED_CONFIG, TRANSPORT)

    def test_chosen_matches_serial_slot_and_nand(self):
        dt = self.folder / "profile.dtb"
        for serial, slot in ((38, "a"), (39, "a"), (40, "b")):
            original = image.release_tree("a" * 64, self.volume, slot, serial=serial,
                                          batch="b" * 32, preinit="c" * 64)
            image.nand_tree(original)
            with self.assertRaises(ValueError):
                image.nand_tree(original, serial=serial + 1, slot=slot)
            dt.write_bytes(original)
            chosen = subprocess.check_output(["fdtget", "-p", dt, "/chosen"]).splitlines()
            self.assertEqual(b"rg500l,med-resident" in chosen, serial == 39)
            if serial == 39:
                self.assertEqual(subprocess.check_output(
                    ["fdtget", "-t", "bx", dt, "/chosen", "rg500l,med-resident"]).strip(), b"")
            mutations = [
                (["-t", "s"], "/chosen", "rg500l,action", "ab-" + ("b" if slot == "a" else "a")),
                (["-t", "s"], "/chosen", "rg500l,action", "med-ram"),
                ([], "/chosen", "rg500l,med-trial"), ([], image.NAND_PATH, "rg500l,med-peer"),
                (["-t", "s"], "/chosen", "rg500l,med-resident", "yes"),
                (["-d"] if serial == 39 else [], "/chosen", "rg500l,med-resident"),
                (["-d"], image.NAND_PATH, "rg500l,ab-" + slot),
            ]
            if serial == 39:
                mutations.append((["-t", "s"], "/chosen", "bootargs", "panic=0"))
            for options, *args in mutations:
                dt.write_bytes(original)
                subprocess.run(["fdtput", *options, dt, *args], check=True)
                with self.subTest(serial=serial, mutation=args), self.assertRaises(ValueError):
                    image.nand_tree(dt.read_bytes(), serial=serial, slot=slot)
                with self.subTest(inferred=True, mutation=args), self.assertRaises(ValueError):
                    image.nand_tree(dt.read_bytes())
