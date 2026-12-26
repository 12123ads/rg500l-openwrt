"""Authenticated transport modes, including the actual compiled PID 1 archive."""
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
PROFILES = ((38, False), (39, True), (40, False), (40, True), (41, False), (41, True))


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
            for serial, med in PROFILES:
                fixture.tmp = cls.folder / f"{serial}-{med}"
                fixture.tmp.mkdir()
                squash = fixture.squash("a", serial=serial)
                volume = squash.ljust(24 * ubi.LEB, b"\xff")
                boot = fixture.tmp / "boot"
                boot.mkdir()
                cls.ramdisk[serial, med] = abbuild.release_initramfs(
                    boot, squash, volume, "a", serial=serial, med=med)
        cls.volume = volume

    def check(self, serial, med, rd, config, transport):
        image.check_release_kernel(kernel(rd, config, transport), rd, "a",
                                   serial=serial, med=med, ppe=True)

    def test_direct_build_rejects_med39_before_touching_inputs(self):
        # Exercise the entry gate without running the board installer on either branch.
        tree = self.folder / "direct-entry"
        (tree / "firmware/target").mkdir(parents=True)
        (tree / "firmware/target/config-6.18").write_text("# CONFIG_RG500L_MED_RESIDENT is not set\n")
        script = tree / "firmware/board.sh"
        script.write_bytes(Path("firmware/board.sh").read_bytes())
        with patch.object(abrelease, "HERE", tree / "firmware"):
            with self.assertRaisesRegex(ValueError, "med branch"):
                abrelease.build(None, None, None, None, 39)
        result = subprocess.run(["bash", script], env=dict(os.environ, RG_SERIAL="39"),
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn("med branch", result.stderr)

    def test_build_default_does_not_control_verification(self):
        tree = self.folder / "default"
        (tree / "target").mkdir(parents=True)
        for med in (False, True):
            (tree / "target/config-6.18").write_text(
                "CONFIG_RG500L_MED_RESIDENT=y\n" if med else "# CONFIG_RG500L_MED_RESIDENT is not set\n")
            with patch.object(image, "HERE", tree):
                self.assertEqual(image.med_resident(41), med)
                for serial, transport in PROFILES:
                    self.check(serial, transport, self.ramdisk[serial, transport],
                               BASE_CONFIG | (MED_CONFIG if transport else set()),
                               TRANSPORT if transport else b"")

    def test_kernel_and_pid1_profiles(self):
        for serial, med in PROFILES:
            rd = self.ramdisk[serial, med]
            config = BASE_CONFIG | (MED_CONFIG if med else {"CONFIG_REGULATOR=y"})
            tag = TRANSPORT if med else b""
            self.check(serial, med, rd, config, tag)
            for option in ("CONFIG_RG500L_MED_TRIAL=y", "CONFIG_RG500L_MED_PEER=m"):
                with self.subTest(serial=serial, med=med, option=option), self.assertRaises(ValueError):
                    self.check(serial, med, rd, config | {option}, tag)
            for lab in (b"RG-MED physical first-start trial", b"rg500l_med_peer_start\0",
                        b"RG-AB policy med-peer\n", b"RG-AB policy med-ram\n"):
                with self.subTest(serial=serial, med=med, lab=lab), self.assertRaises(ValueError):
                    self.check(serial, med, rd, config, tag + lab)
            if serial >= 40:
                for wrong in ((rd, BASE_CONFIG | (set() if med else MED_CONFIG), b"" if med else TRANSPORT),
                              (self.ramdisk[serial, not med], config, tag)):
                    with self.subTest(serial=serial, med=med), self.assertRaises(ValueError):
                        self.check(serial, med, *wrong)
        new = self.ramdisk[39, True]
        for config, tag in [
            ((BASE_CONFIG - {"CONFIG_PANIC_TIMEOUT=1"}) | MED_CONFIG | {"CONFIG_PANIC_TIMEOUT=0"}, TRANSPORT),
            (BASE_CONFIG | MED_CONFIG, TRANSPORT.replace(b"transport", b"wrong")),
            (BASE_CONFIG | MED_CONFIG, TRANSPORT.replace(b"rg500l_med_start", b"wrong")),
            *((BASE_CONFIG | (MED_CONFIG - {option}), TRANSPORT) for option in MED_CONFIG),
        ]:
            with self.assertRaises(ValueError):
                self.check(39, True, new, config, tag)
        raw = gzip.decompress(new)
        for prop in (b"/sys/kernel/rg500l_med_start", b"/proc/device-tree/chosen/rg500l,med-resident", b"WDTFD"):
            self.assertIn(prop + b"\0", raw)
            bad = gzip.compress(raw.replace(prop + b"\0", b"x" * len(prop) + b"\0"), mtime=0)
            with self.subTest(missing=prop), self.assertRaises(ValueError):
                self.check(39, True, bad, BASE_CONFIG | MED_CONFIG, TRANSPORT)

    def test_embedded_ramdisk_is_unique_complete_and_bounded(self):
        rd = self.ramdisk[39, True]
        data = kernel(rd, BASE_CONFIG | MED_CONFIG, TRANSPORT)
        self.assertEqual(image.release_ramdisk(data), rd)
        for bad in (data.replace(rd, b""), data + rd, data[:-1],
                    gzip.compress(b"070701" + bytes(32 << 20), mtime=0)):
            with self.assertRaises(ValueError):
                image.release_ramdisk(bad)

    def test_chosen_matches_serial_slot_and_transport(self):
        dt = self.folder / "profile.dtb"
        for serial, med in PROFILES:
            for slot in "ab":
                original = image.release_tree("a" * 64, self.volume, slot, serial=serial,
                                              batch="b" * 32, preinit="c" * 64, med=med)
                image.nand_tree(original)
                image.nand_tree(original, serial=serial, slot=slot, med=med)
                with self.assertRaises(ValueError):
                    image.nand_tree(original, serial=serial, slot=slot, med=not med)
                with self.assertRaises(ValueError):
                    image.nand_tree(original, serial=serial + 1, slot=slot)
                dt.write_bytes(original)
                chosen = subprocess.check_output(["fdtget", "-p", dt, "/chosen"]).splitlines()
                self.assertEqual(b"rg500l,med-resident" in chosen, med)
                mutations = [
                    (["-t", "s"], "/chosen", "rg500l,action", "ab-" + ("b" if slot == "a" else "a")),
                    (["-t", "s"], "/chosen", "rg500l,action", "med-ram"),
                    ([], "/chosen", "rg500l,med-trial"), ([], image.NAND_PATH, "rg500l,med-peer"),
                    (["-t", "s"], "/chosen", "rg500l,med-resident", "yes"),
                    (["-d"], image.NAND_PATH, "rg500l,ab-" + slot),
                    ([], "/chosen", "rg500l,unknown"),
                ]
                if serial <= 39:
                    mutations.append((["-d"] if med else [], "/chosen", "rg500l,med-resident"))
                if med:
                    mutations.append((["-t", "s"], "/chosen", "bootargs", "panic=0"))
                for options, *args in mutations:
                    dt.write_bytes(original)
                    subprocess.run(["fdtput", *options, dt, *args], check=True)
                    with self.subTest(serial=serial, med=med, mutation=args), self.assertRaises(ValueError):
                        image.nand_tree(dt.read_bytes())

    def test_direct_after_property_removal_and_bootargs(self):
        dt = self.folder / "edited.dtb"
        fields = dict(serial=40, batch="b" * 32, preinit="c" * 64)
        dt.write_bytes(image.release_tree("a" * 64, self.volume, "a", med=True, **fields))
        subprocess.run(["fdtput", "-d", dt, "/chosen", "rg500l,med-resident"], check=True)
        self.assertFalse(image.check_release_tree(dt.read_bytes(), "a" * 64, self.volume, "a", **fields))
        for mode in (True, False):
            for arg in ("ubi.mtd=28", "ubi.block=0,0", "bootslot=b", "rdinit=/init"):
                with self.subTest(mode=mode, arg=arg):
                    dt.write_bytes(image.release_tree("a" * 64, self.volume, "a", med=mode, **fields))
                    subprocess.run(["fdtput", "-t", "s", dt, "/chosen", "bootargs", "panic=8 " + arg], check=True)
                    with self.assertRaisesRegex(ValueError, "production bootargs"):
                        image.nand_tree(dt.read_bytes())

    def test_signed_bindings_do_not_use_current_board(self):
        dt = self.folder / "bound.dtb"
        for med in (False, True):
            original = image.release_tree("a" * 64, self.volume, "b", serial=41,
                                          batch="b" * 32, preinit="c" * 64, med=med)
            with patch.object(image, "BOARD", self.folder / "missing-board.dts"):
                self.assertEqual(image.check_release_tree(original, "a" * 64, self.volume, "b",
                                 serial=41, batch="b" * 32, preinit="c" * 64), med)
            for args in (["-t", "s", "/chosen", "rg500l,kernel-sha256", "d" * 64],
                         ["-t", "s", "/chosen", "rg500l,preinit-sha256", "d" * 64],
                         ["-t", "s", "/chosen", "rg500l,root-sha256", "d" * 64],
                         ["-d", image.PARTITIONS_PATH + "/partition@0", "read-only"]):
                dt.write_bytes(original)
                subprocess.run(["fdtput", *args[:2], dt, *args[2:]] if args[0] == "-t"
                               else ["fdtput", args[0], dt, *args[1:]], check=True)
                with self.assertRaises(ValueError):
                    image.check_release_tree(dt.read_bytes(), "a" * 64, self.volume, "b",
                                             serial=41, batch="b" * 32, preinit="c" * 64)
