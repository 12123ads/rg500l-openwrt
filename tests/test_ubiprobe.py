"""Offline checks of the isolated UBI lab image. No USB, access to NAND or signing."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import TOP, WORK, ubi, ubiprobe
from tests.test_persistcheck import candidate_raw


class Mapping(unittest.TestCase):
    def test_physical_root_mapping_must_be_fixed(self):
        blocks = tuple(bytes([i]) * ubi.LEB for i in range(24))
        # The fixture normally puts the two table PEBs at the end.
        moved = candidate_raw(blocks)
        raw = moved[-2 * ubi.PEB:] + moved[:-2 * ubi.PEB]
        volume = ubiprobe.fixed_volume(raw)
        self.assertEqual(volume, b"".join(blocks))
        for left, right in ((0, 1), (1, 2), (2, 25), (24, 25)):
            with self.subTest(left=left, right=right):
                copy = bytearray(raw)
                a, b = left * ubi.PEB, right * ubi.PEB
                copy[a:a + ubi.PEB], copy[b:b + ubi.PEB] = copy[b:b + ubi.PEB], copy[a:a + ubi.PEB]
                self.assertEqual(ubi.root_volume(copy, fresh=True), volume)
                with self.assertRaisesRegex(ValueError, "physical mapping"):
                    ubiprobe.fixed_volume(copy)
        for wrong in (raw[:-ubi.PEB], raw + bytes(ubi.PEB), moved):
            with self.assertRaises(ValueError):
                ubiprobe.fixed_volume(wrong)

    def test_invalid_digest_is_not_a_path(self):
        for key in ("../seed", "a" * 63, "F" * 64, "1" * 65):
            with self.assertRaisesRegex(ValueError, "digest"):
                ubiprobe.load_pair(key, {})


class DeviceTree(unittest.TestCase):
    def test_write_window_and_boot_selector(self):
        WORK.mkdir(parents=True, exist_ok=True)
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))
        for path in (TOP / "kernel").glob("*.dtsi"):
            shutil.copy(path, tmp)
        board = tmp / "rg500l.dts"
        board.write_text((TOP / "kernel/rg500l.dts").read_text().replace(
            " ubi.mtd=28 ubi.block=0,0", ""))
        phy = tmp / "phy13.dtsi"
        phy.write_text(phy.read_text().replace(
            '"mediatek,evb6890v1_64_cpe", "mediatek,mt6890", "cyber,rg500l-eu-aa"',
            '"cyber,rg500l-eu-aa", "mediatek,evb6890v1_64_cpe", "mediatek,mt6890"'))
        self.enterContext(patch.object(ubiprobe.image, "BOARD", board))
        dtb = tmp / "test.dtb"
        base = ubiprobe.PARTITIONS
        def get(*args):
            return subprocess.check_output(["fdtget", *args], text=True).splitlines()

        for operation in ("seed", "verify", "persistent"):
            dtb.write_bytes(ubiprobe.tree(operation))
            self.assertEqual(get(dtb, "/chosen", "rg500l,action"), [operation])
            names = get("-l", dtb, base)
            self.assertEqual(len(names), 50)
            writable = [p for p in names if "read-only" not in get("-p", dtb, base + "/" + p)]
            self.assertEqual(writable, ["partition@13600000"])
            self.assertEqual(get("-t", "x", dtb, base + "/" + writable[0], "reg"),
                             ["13600000 10000000"])
        with self.assertRaises(ValueError):
            ubiprobe.tree("erase")
        board.write_text((TOP / "kernel/rg500l.dts").read_text())
        with self.assertRaisesRegex(ValueError, "boot arguments"):
            ubiprobe.tree("seed")
        table = tmp / "ab256.dtsi"
        table.write_bytes(table.read_bytes().replace(b"read-only;", b"", 1))
        with self.assertRaisesRegex(ValueError, "AB256"):
            ubiprobe.tree("verify")


class ResidentDrivers(unittest.TestCase):
    def test_cached_dpmaif_mmio(self):
        from tests.test_nand_ubi import run_c
        WORK.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            tmp = Path(name)
            port = Path("drivers/misc/mediatek/eccci/port")
            dma = Path("drivers/misc/mediatek/eccci/hif/ccci_hif_dpmaif.c")
            dvfs = Path("drivers/soc/mediatek/mtk-dvfsrc-mt6890.c")
            registers = Path("drivers/misc/mediatek/eccci/mt6890/ap_md_reg_dump.c")
            ports = (port / "port_cfg.c", port / "port_rpc.c", port / "port_proxy.c")
            for src in (dma, dvfs, registers, *ports):
                cached = tmp / src
                cached.parent.mkdir(parents=True, exist_ok=True)
                cached.write_text("stale")
                cached.with_suffix(".o").write_bytes(b"old object")
            header = dma.with_suffix(".h")
            (tmp / header).write_text("stale queue layout")
            ubiprobe.refresh_resident_drivers(tmp)
            self.assertEqual((tmp / header).read_bytes(), (TOP / "kernel/src" / header).read_bytes())
            for src in (dma, dvfs, registers, *ports):
                self.assertEqual((tmp / src).read_bytes(), (TOP / "kernel/src" / src).read_bytes())
                self.assertFalse((tmp / src).with_suffix(".o").exists())
            code = (tmp / dma).read_text()
            body = code[code.index("static void dpmaif_dump_register("):
                        code.index("void dpmaif_dump_reg(void)")]
            self.assertNotIn("ccci_util_mem_dump(", body)
            self.assertIn("dpmaif_pd_wdma_base, 0x58 + 4", body)
            helper = code[code.index("static void dpmaif_dump_mmio("):
                          code.index("static void dpmaif_dump_register(")]
            run_c(tmp, r"""
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
typedef uint32_t u32;
#define __iomem
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define IS_ALIGNED(n,a) (!((n)% (a)))
static void ccci_dump_write(int id, int t, int f, const char *format, ...)
{
    (void)id; (void)t; (void)f; (void)format;
}
static int pos, limit;
static unsigned int read32(void *base, int off)
{
    assert(base == (void *)0x1000 && !(off & 3) && off == pos && off+4 <= limit);
    pos += 4;
    return pos;
}
#define dpmaif_read32 read32
""" + helper + r"""
int main(void)
{
    int lengths[] = {4, 12, 16, 0x5c, 0xc4, 0x200};
    for (unsigned i=0; i<ARRAY_SIZE(lengths); i++) {
        pos=0; limit=lengths[i];
        dpmaif_dump_mmio(0,5,(void *)0x1000,limit);
        assert(pos==limit);
    }
    pos=0;
    dpmaif_dump_mmio(0,5,NULL,4);
    dpmaif_dump_mmio(0,5,(void *)0x1001,4);
    dpmaif_dump_mmio(0,5,(void *)0x1000,15);
    assert(!pos);
}
""")
