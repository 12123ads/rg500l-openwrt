"""Exercise the guarded rootfs_a UBI trial as host C. No MTD or device access."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
WORK = TOP / "work/firmware"
PIO = TOP / "firmware/nand/mt6880-pio.patch"
UBI = TOP / "firmware/nand/mt6880-ubi.patch"
KERNEL = WORK / "installed-kernel"
NFI = "drivers/mtd/nand/raw/mtk_nand.c"
ECC = "drivers/mtd/nand/ecc-mtk.c"

ERASE_FUNCS = (
    "mt6880_ubi_page_allowed", "mt6880_ubi_erase_page", "mt6880_ubi_target_ok",
    "mt6880_ubi_window", "mt6880_ubi_write_oob", "mt6880_ubi_erase",
    "mt6880_check_op",
)

EXEC_FUNCS = (
    "mt6880_ubi_page_allowed", "mt6880_ubi_erase_page", "mt6880_check_op",
    "mtk_nfc_exec_op",
)

UNLOCK_FUNCS = (
    "mt6880_ubi_page_allowed", "mt6880_ubi_erase_page", "mt6880_ubi_window",
    "mt6880_ubi_write_oob", "mt6880_ubi_erase", "mt6880_geometry",
    "mt6880_bbt_page", "mt6880_bbt_entry", "mt6880_ubi_tables_match",
    "mt6880_ubi_bbt_ok", "mt6880_ubi_layout_ok", "mt6880_ubi_arg",
    "mt6880_ubi_bootargs_ok", "mt6880_setup_ubi",
)


def functions(src, *names):
    """Take function definitions verbatim, excluding forward declarations."""
    return "\n".join(re.search(
        rf"^(?:static (?:inline )?)?(?:int|bool|u8|void) \*?{name}\([^;{{]+\n\{{.*?^\}}",
        src, re.M | re.S
    )[0] for name in names)


def run_c(directory, code):
    env = dict(os.environ, TMPDIR=str(directory))
    subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-O2", "-x", "c",
                    "-", "-o", "test"], input=code, cwd=directory, env=env,
                   text=True, check=True, timeout=30)
    subprocess.run(["./test"], cwd=directory, env=env, check=True, timeout=10)


class GuardedUBI(unittest.TestCase):
    def setUp(self):
        if not (KERNEL / NFI).is_file():
            self.skipTest("needs installed kernel sources")
        WORK.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.ubi = UBI.read_text()
        self.assertEqual(re.findall(r"^\+\+\+ b/(.+)$", self.ubi, re.M), [NFI])
        self.added = "\n".join(line[1:] for line in self.ubi.splitlines()
                               if line.startswith("+") and not line.startswith("+++"))
        for name in (NFI, ECC):
            dst = self.tmp / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(KERNEL / name, dst)
        env = dict(os.environ, TMPDIR=str(self.tmp))
        for patch in (PIO, UBI):
            subprocess.run(["patch", "-p1", "--batch", "--fuzz=0", "-i", patch],
                           cwd=self.tmp, check=True, env=env)
        self.src = (self.tmp / NFI).read_text()
        self.defines = "\n".join(line for line in self.src.splitlines()
                                 if line.startswith("#define RG_"))

    def test_erase_targets_every_allowed_peb(self):
        run_c(self.tmp, TYPES + self.defines + "\n" + functions(
            self.src, *ERASE_FUNCS) + WINDOW)

    def test_exec_op_rebuilds_requested_page(self):
        run_c(self.tmp, TYPES + self.defines + "\n" + EXEC.replace(
            "/* functions */", functions(self.src, *EXEC_FUNCS)))

    def test_unlock_gate(self):
        table = (TOP / "kernel/ab256.dtsi").read_text()
        parts = re.findall(r'label = "(\w+)"; reg = <(\w+) (\w+)>; read-only;', table)
        self.assertEqual(len(parts), 50)
        self.assertEqual(parts[29], ("rootfs_a", "0x13600000", "0x10000000"))
        rows = "\n".join(
            f'{{"{name}", {{{start}, {size}}}, {int(i != 29)}}},'
            for i, (name, start, size) in enumerate(parts))
        run_c(self.tmp, TYPES + self.defines + "\n" + FLASH.replace("/* table */", rows)
              + functions(self.src, *UNLOCK_FUNCS) + UNLOCK)

    def test_patch_keeps_existing_driver(self):
        self.assertIn('rg500l,ubi-test', self.added)
        self.assertIn('"lab kernel: guarded rootfs_a UBI writes enabled\\n"', self.added)
        self.assertIn('rg500l,scratch-test', self.added)
        self.assertIn("(RG_A_START + RG_UBI_LAYOUT_PEBS * SZ_256K)", self.added)
        self.assertIn("(RG_A_START + (RG_UBI_LAYOUT_PEBS + RG_UBI_ROOT_PEBS) * SZ_256K)",
                      self.added)
        self.assertIn("saved_command_line", self.added)
        self.assertIn("mt6880_ubi_target_ok", functions(self.src, "mt6880_guarded_op"))
        self.assertNotIn("mt6880_setup_scratch", self.src)
        self.assertNotIn("mt6880_scratch_op", self.src)
        for name in ("mt6880_read_pio", "mt6880_init_bbt"):
            self.assertEqual(functions(self.src, name),
                             functions((KERNEL / NFI).read_text(), name))


TYPES = r"""
#include <assert.h>
#include <errno.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int64_t loff_t;
#define SZ_512 512
#define SZ_4K 4096
#define SZ_256K 262144
#define SZ_1G 1073741824
#define IS_ALIGNED(v,a) (((v) % (a)) == 0)
#define ARRAY_SIZE(a) (sizeof(a)/sizeof(*(a)))
#define GFP_KERNEL 0
enum { NAND_ROM=1, NAND_ROW_ADDR_3=2, MTD_CAP_NANDFLASH=4, NAND_BBT_CREATE=8, NAND_BBT_WRITE=16 };
enum { MTD_OPS_PLACE_OOB, MTD_OPS_AUTO_OOB, MTD_OPS_RAW };
enum { NAND_OP_CMD_INSTR, NAND_OP_ADDR_INSTR, NAND_OP_DATA_IN_INSTR,
       NAND_OP_DATA_OUT_INSTR, NAND_OP_WAITRDY_INSTR };
enum { NAND_CMD_READ0=0, NAND_CMD_RNDOUT=5, NAND_CMD_PAGEPROG=16,
       NAND_CMD_READSTART=0x30, NAND_CMD_ERASE1=0x60, NAND_CMD_STATUS=0x70,
       NAND_CMD_SEQIN=0x80, NAND_CMD_READID=0x90, NAND_CMD_ERASE2=0xd0,
       NAND_CMD_RNDOUTSTART=0xe0, NAND_CMD_PARAM=0xec, NAND_CMD_GET_FEATURES=0xee,
       NAND_CMD_RESET=0xff, NAND_STATUS_READY=64, NAND_STATUS_WP=128, NAND_STATUS_FAIL=1 };
struct nand_op_instr {
    int type;
    struct { struct { u8 opcode; } cmd; struct { unsigned naddrs; u8 *addrs; } addr; } ctx;
};
struct nand_operation { unsigned cs, ninstrs; bool deassert_wp; struct nand_op_instr *instrs; };
struct erase_info { u64 addr, len; };
struct mtd_oob_ops { unsigned mode; size_t len, ooblen, oobretlen; u8 *datbuf, *oobbuf; };
struct mtd_info;
typedef int (*write_cb)(struct mtd_info *, loff_t, struct mtd_oob_ops *);
typedef int (*erase_cb)(struct mtd_info *, struct erase_info *);
struct mtd_info {
    u64 size;
    unsigned writesize, erasesize, oobsize, flags;
    struct { unsigned failed, corrected; } ecc_stats;
    write_cb _write_oob;
    erase_cb _erase;
    void *_block_markbad, *_panic_write;
};
struct desc { int pages[1], options; };
struct nand_chip {
    int options, cur_cs, subpagesize, slc, badblockpos;
    struct { u8 data[8]; int len; } id;
    struct { unsigned size, steps, strength; } ecc;
    struct { int page; } pagecache;
    struct desc *bbt_td, *bbt_md;
    u8 *bbt, *oob_poi;
};
struct mtk_nfc_nand_chip {
    bool scratch, ubi, io_failed;
    write_cb write_oob;
    erase_cb erase;
    int nsels, sels[1], spare_per_sector;
    struct mtk_nfc_fdm { int reg_size, ecc_size; } fdm;
    struct { unsigned sec, pos; void (*bm_swap)(struct mtd_info *, u8 *, int); } bad_mark;
};
static struct mtd_info m;
static struct nand_chip c;
static struct mtk_nfc_nand_chip priv_data;
static char logbuf[512];
static size_t loglen;
#define to_mtk_nand(chip) ((void)(chip), &priv_data)
#define nand_to_mtd(chip) ((void)(chip), &m)
#define mtd_to_nand(mtd) ((void)(mtd), &c)
#define nand_is_slc(chip) ((chip)->slc)
#define __free(fn)
static void log_add(const char *fmt, ...)
{
    va_list ap;
    int len;
    va_start(ap, fmt);
    len=vsnprintf(logbuf+loglen, sizeof(logbuf)-loglen, fmt, ap);
    va_end(ap);
    if (len > 0) loglen += (size_t)len < sizeof(logbuf)-loglen ?
                            (size_t)len : sizeof(logbuf)-loglen-1;
}
#define dev_warn(dev, ...) log_add(__VA_ARGS__)
#define dev_err(dev, ...) log_add(__VA_ARGS__)
"""

WINDOW = r"""
static u8 data[4096];
static int wr(struct mtd_info *mtd, loff_t a, struct mtd_oob_ops *ops) { return 42; }
static int er(struct mtd_info *mtd, struct erase_info *info) { return 43; }

static bool expect_page(unsigned page)
{
    return (page >= 0x13600 && page < 0x13680) ||
           (page >= 0x13c80 && page < 0x23600);
}

static bool expect_range(unsigned page)
{
    return (page >= 0x13600 && page + 2 <= 0x13680) ||
           (page >= 0x13c80 && page + 2 <= 0x23600);
}

int main(void)
{
    struct mtd_oob_ops w = {.len = 4096, .datbuf = data};
    log_add("");
    struct erase_info e = {.len = SZ_256K};
    struct nand_op_instr seq[] = {
        {.type=NAND_OP_CMD_INSTR, .ctx.cmd.opcode=NAND_CMD_ERASE1},
        {.type=NAND_OP_ADDR_INSTR, .ctx.addr={3, NULL}},
        {.type=NAND_OP_CMD_INSTR, .ctx.cmd.opcode=NAND_CMD_ERASE2},
        {.type=NAND_OP_WAITRDY_INSTR}
    };
    struct nand_operation op = {0, 4, true, seq};
    u8 row[3];

    priv_data.ubi = true;
    priv_data.write_oob = wr;
    priv_data.erase = er;
    seq[1].ctx.addr.addrs = row;
    c.cur_cs = -1; /* The MTD entry has not selected a target yet. */

    for (unsigned page = 0; page < 0x40000; page++) {
        bool allowed = expect_page(page);
        bool aligned = allowed && !(page & (SZ_256K / SZ_4K - 1));
        int target = -1, ret;

        assert(mt6880_ubi_page_allowed(page) == allowed);
        assert(mt6880_ubi_erase_page(page) == aligned);

        w.len = 4096;
        assert(mt6880_ubi_write_oob(&m, (loff_t)page * 4096, &w) ==
               (allowed ? 42 : -EROFS));
        if (page + 1 < 0x40000) {
            w.len = 8192;
            assert(mt6880_ubi_write_oob(&m, (loff_t)page * 4096, &w) ==
                   (expect_range(page) ? 42 : -EROFS));
        }
        w.len = 4096;

        e.addr = (loff_t)page * 4096;
        assert(mt6880_ubi_erase(&m, &e) == (aligned ? 43 : -EROFS));

        row[0] = page;
        row[1] = page >> 8;
        row[2] = page >> 16;
        ret = mt6880_check_op(&op, true, &target);
        if (aligned) {
            assert(!ret && target == (int)page);
        } else {
            assert(ret == -EROFS && target == -1);
        }
        assert(mt6880_check_op(&op, false, &target) == -EROFS);
    }

    /* The bus operation keeps the CS0 check even though the entry sees -1. */
    assert(!mt6880_ubi_target_ok(&c));
    c.cur_cs = 0;
    assert(mt6880_ubi_target_ok(&c));
    c.cur_cs = 1;
    assert(!mt6880_ubi_target_ok(&c));
    c.cur_cs = -1;
    assert(mt6880_ubi_write_oob(&m, 0x13c80000, &w) == 42);
    e.addr = 0x13c80000;
    assert(mt6880_ubi_erase(&m, &e) == 43);

    /* Whole fixed windows, and never across the protected PEB 2..25. */
    w = (struct mtd_oob_ops){.len = 4096, .datbuf = data};
    assert(mt6880_ubi_write_oob(&m, 0x13600000, &w) == 42);
    assert(mt6880_ubi_write_oob(&m, 0x1367f000, &w) == 42);
    assert(mt6880_ubi_write_oob(&m, 0x13680000, &w) == -EROFS);
    assert(mt6880_ubi_write_oob(&m, 0x13c7f000, &w) == -EROFS);
    assert(mt6880_ubi_write_oob(&m, 0x13c80000, &w) == 42);
    assert(mt6880_ubi_write_oob(&m, 0x235ff000, &w) == 42);
    assert(mt6880_ubi_write_oob(&m, 0x23600000, &w) == -EROFS);
    w.len = 0x80000;
    assert(mt6880_ubi_write_oob(&m, 0x13600000, &w) == 42);
    w.len = 0x80400;
    assert(mt6880_ubi_write_oob(&m, 0x13600000, &w) == -EROFS);
    w.len = 0x10000000;
    assert(mt6880_ubi_write_oob(&m, 0x13600000, &w) == -EROFS);
    w.len = SIZE_MAX - 4095;
    assert(mt6880_ubi_write_oob(&m, 0x13600000, &w) == -EROFS);
    w.len = 0x100000;
    assert(mt6880_ubi_write_oob(&m, 0x13c80000, &w) == 42);
    assert(mt6880_ubi_write_oob(&m, 0x235c0000, &w) == -EROFS);

    for (unsigned off = 1; off < 4096; off++) {
        w.len = 4096;
        assert(mt6880_ubi_write_oob(&m, 0x13c80000 + off, &w) == -EROFS);
        w.len = off;
        assert(mt6880_ubi_write_oob(&m, 0x13c80000, &w) == -EROFS);
    }
    w.len = 4096;
    w.mode = MTD_OPS_RAW;
    assert(mt6880_ubi_write_oob(&m, 0x13c80000, &w) == -EROFS);
    w.mode = MTD_OPS_AUTO_OOB;
    w.oobbuf = data;
    assert(mt6880_ubi_write_oob(&m, 0x13c80000, &w) == -EROFS);
    w.oobbuf = NULL;
    w.datbuf = NULL;
    assert(mt6880_ubi_write_oob(&m, 0x13c80000, &w) == -EROFS);
    w.datbuf = data;

    /* One aligned PEB only, including the two layout blocks. */
    e = (struct erase_info){.len = SZ_256K};
    for (unsigned peb = 0; peb < 4096; peb++) {
        bool ok = (peb >= 0x4d8 && peb < 0x4da) ||
                  (peb >= 0x4f2 && peb < 0x8d8);
        e.addr = (u64)peb * SZ_256K;
        assert(mt6880_ubi_erase(&m, &e) == (ok ? 43 : -EROFS));
        e.len = SZ_256K - 4096;
        assert(mt6880_ubi_erase(&m, &e) == -EROFS);
        e.len = SZ_256K;
    }
    for (unsigned peb = 0x4da; peb < 0x4f2; peb++) {
        e.addr = (u64)peb * SZ_256K;
        assert(mt6880_ubi_erase(&m, &e) == -EROFS);
    }
    e.addr = 0x13600000 + 0x1000;
    assert(mt6880_ubi_erase(&m, &e) == -EROFS);
    e.addr = 0x13600000 + (1ULL << 32);
    e.len = SZ_256K;
    assert(mt6880_ubi_erase(&m, &e) == -EROFS);
    e.addr = 0x23600000;
    assert(mt6880_ubi_erase(&m, &e) == -EROFS);
    e.addr = 0x23600000 - SZ_256K;
    assert(mt6880_ubi_erase(&m, &e) == 43);

    /* Every lock-down flag wins over an otherwise valid request. */
    e = (struct erase_info){.addr = 0x13c80000, .len = SZ_256K};
    w = (struct mtd_oob_ops){.len = 4096, .datbuf = data};
    priv_data.ubi = false;
    assert(mt6880_ubi_write_oob(&m, e.addr, &w) == -EROFS);
    assert(mt6880_ubi_erase(&m, &e) == -EROFS);
    priv_data.ubi = true; priv_data.io_failed = true;
    assert(mt6880_ubi_write_oob(&m, e.addr, &w) == -EROFS);
    assert(mt6880_ubi_erase(&m, &e) == -EROFS);
    priv_data.io_failed = false; c.options |= NAND_ROM;
    assert(mt6880_ubi_write_oob(&m, e.addr, &w) == -EROFS);
    assert(mt6880_ubi_erase(&m, &e) == -EROFS);
    assert(!mt6880_ubi_target_ok(&c));
    c.options &= ~NAND_ROM; priv_data.sels[0] = 1;
    assert(mt6880_ubi_write_oob(&m, e.addr, &w) == -EROFS);
    assert(mt6880_ubi_erase(&m, &e) == -EROFS);
    assert(!mt6880_ubi_target_ok(&c));
    priv_data.sels[0] = 0;

    /* Malformed erase operations are rejected before any address is rebuilt. */
    op.cs = 1;
    assert(mt6880_check_op(&op, true, NULL) == -EROFS);
    op.cs = 0;
    op.ninstrs = 3;
    assert(mt6880_check_op(&op, true, NULL) == -EROFS);
    op.ninstrs = 4;
    seq[1].ctx.addr.naddrs = 2;
    assert(mt6880_check_op(&op, true, NULL) == -EROFS);
    seq[1].ctx.addr.naddrs = 3;
    seq[3].type = NAND_OP_DATA_OUT_INSTR;
    assert(mt6880_check_op(&op, true, NULL) == -EROFS);
    seq[3].type = NAND_OP_WAITRDY_INSTR;
    row[0] = 0x80; row[1] = 0x3c; row[2] = 1;
    assert(!mt6880_check_op(&op, true, NULL));
    op.deassert_wp = false;
    assert(mt6880_check_op(&op, true, NULL) == -EOPNOTSUPP);
    op.deassert_wp = true;
    seq[1].ctx.addr.addrs = NULL;
    assert(mt6880_check_op(&op, true, NULL) == -EROFS);
}
"""

FLASH = r"""
/* Fake OF nodes, ECC reads, and raw physical markers at probe time. */
struct device_node { const char *label; u32 cells[2]; bool ro, slc, off; };
static struct device_node children[51] = {
/* table */
    {"tail", {0x3ff00000, 0x00100000}, true, false, false}
};
static struct device_node ctrl, parts_node, ecc_node;
static int scratch_len = -1, ubi_len = -1, read_error, oob_error = -1, bad, reads, oob_reads;
static bool machine_ok = true, ecc_ok = true, compat_ok = true;
static int ctrl_children = 1, part_children = 50, nand_reg_elems = 1, part_reg_elems = 2;
static u32 cells_value = 1;
static u8 tables[2][4096], memory[8192], markers[2048];
static struct desc td = {{262080}}, md = {{262016}};
static const int property;
static char cmdline[] = "console=ttyAMA0 rootwait bootslot=a";
static char *saved_command_line = cmdline;

#define of_machine_is_compatible(name) (machine_ok)
#define of_get_parent(np) (&ctrl)
#define of_get_child_by_name(np,name) (&parts_node)
#define of_parse_phandle(np,key,i) (ecc_ok ? &ecc_node : NULL)
#define of_get_child_count(np) ((np) == &ctrl ? ctrl_children : part_children)
#define of_device_is_available(np) ((np) != NULL && !(np)->off)
#define of_device_is_compatible(np,name) (compat_ok)
#define of_property_count_u32_elems(np,key) \
    ((np) == &ctrl ? nand_reg_elems : part_reg_elems)
#define of_property_read_bool(p,key) \
    (!strcmp(key, "read-only") ? (p)->ro : \
     (!strcmp(key, "slc-mode") ? (p)->slc : false))
#define of_property_read_u32(np,k,p) (*(p) = cells_value, 0)
#define of_property_read_string(np,k,p) (*(p) = (np)->label, 0)
#define of_property_read_u32_array(np,k,p,n) \
    (memcpy(p, (np)->cells, sizeof((np)->cells)), 0)
#define for_each_child_of_node_scoped(np,p) \
    for (struct device_node *p = children; p != children + part_children; ++p)
#define kmalloc(n,f) ((n) == sizeof(memory) ? memory : NULL)
#define mtd_block_isbad(mtd,a) (bad)

static const void *of_find_property(const struct device_node *np,
                                    const char *key, int *lenp)
{
    int len;

    if (!strcmp(key, "rg500l,scratch-test"))
        len = scratch_len;
    else if (!strcmp(key, "rg500l,ubi-test"))
        len = ubi_len;
    else
        return NULL;
    if (lenp)
        *lenp = len;
    return len >= 0 ? &property : NULL;
}

static int mtd_read(struct mtd_info *mtd, loff_t a, size_t size, size_t *len, u8 *buf)
{
    int index = (a == 0x3ffc0000) ? 0 : 1;

    assert(a == (index ? 0x3ff80000 : 0x3ffc0000) && size == 4096 &&
           c.pagecache.page == -1);
    c.pagecache.page = a / 4096;
    reads++;
    memcpy(buf, tables[index], size);
    *len = size - (read_error == 3);
    return read_error == index + 1 ? -EIO : 0;
}

static int mtd_read_oob(struct mtd_info *mtd, loff_t a, struct mtd_oob_ops *o)
{
    size_t off = a - 0x13600000, index;

    assert(a >= 0x13600000 && off < 0x10000000 &&
           (off % SZ_256K == 0 || off % SZ_256K == SZ_4K) &&
           o->ooblen == 1 && o->mode == MTD_OPS_RAW);
    index = (off / SZ_256K) * 2 + (off % SZ_256K) / SZ_4K;
    assert(index < 2048);
    oob_reads++;
    *o->oobbuf = markers[index];
    o->oobretlen = 1;
    return oob_error == (int)index ? -EIO : 0;
}
"""

EXEC = r"""
struct mtk_nfc_caps { bool mt6880_layout; };
struct mtk_nfc { struct mtk_nfc_caps *caps; };
static struct mtk_nfc_caps caps = {true};
static struct mtk_nfc controller = {&caps};
static int guarded_page = -1;

#define nand_get_controller_data(chip) (&controller)
#define mtk_nfc_hw_reset(nfc) 0
#define mtk_nfc_select_target(chip,cs) ((void)0)
#define mtk_nfc_exec_instr(chip,instr) 0
#define mt6880_io_error(chip) ((void)0)
#define nfi_writew(n,val,reg) ((void)(n), (void)(val), (void)(reg))
#define NFI_CNFG 0
#define CNFG_OP_CUST 0

static int mt6880_guarded_op(struct nand_chip *chip, int page, const u8 *buf)
{
    guarded_page = page;
    return 0;
}

/* functions */

int main(void)
{
    struct nand_op_instr seq[] = {
        {.type=NAND_OP_CMD_INSTR, .ctx.cmd.opcode=NAND_CMD_ERASE1},
        {.type=NAND_OP_ADDR_INSTR, .ctx.addr={3, NULL}},
        {.type=NAND_OP_CMD_INSTR, .ctx.cmd.opcode=NAND_CMD_ERASE2},
        {.type=NAND_OP_WAITRDY_INSTR}
    };
    struct nand_operation op = {0, 4, true, seq};
    u8 row[3];

    log_add("");
    (void)m;
    seq[1].ctx.addr.addrs = row;
    priv_data.ubi = true;
    priv_data.nsels = 1;

    for (unsigned page = 0; page < 0x40000; page++) {
        bool allowed = mt6880_ubi_erase_page(page);

        row[0] = page;
        row[1] = page >> 8;
        row[2] = page >> 16;
        guarded_page = -1;
        if (allowed) {
            assert(!mtk_nfc_exec_op(&c, &op, false));
            assert(guarded_page == (int)page);
        } else {
            assert(mtk_nfc_exec_op(&c, &op, false) == -EROFS);
            assert(guarded_page == -1);
        }
        guarded_page = -1;
        assert((mtk_nfc_exec_op(&c, &op, true) == 0) == allowed);
        assert(guarded_page == -1);
    }

    row[0] = 0x80; row[1] = 0x3c; row[2] = 1;
    priv_data.ubi = false;
    assert(mtk_nfc_exec_op(&c, &op, false) == -EROFS);
    assert(guarded_page == -1);
}
"""

UNLOCK = r"""
static void check(bool enabled);

static void bbt_set(int block, int code)
{
    int shift = 2 * (block % 4);

    for (int t = 0; t < 2; t++)
        tables[t][5 + block / 4] = (tables[t][5 + block / 4] & ~(3 << shift)) |
                                   (code << shift);
}

static void bbt_reject(int block)
{
    u8 save0 = tables[0][5 + block / 4], save1 = tables[1][5 + block / 4];

    bbt_set(block, 0);
    check(false);
    tables[0][5 + block / 4] = save0;
    tables[1][5 + block / 4] = save1;
}

static void check(bool enabled)
{
    c.options |= NAND_ROM;
    priv_data.ubi = false;
    m._write_oob = NULL;
    m._erase = NULL;
    m._panic_write = m._block_markbad = &c;
    m.flags = 0;
    loglen = 0;
    logbuf[0] = 0;
    oob_reads = 0;
    mt6880_setup_ubi(&c, &ctrl);
    assert(!m._block_markbad && !m._panic_write);
    assert(priv_data.ubi == enabled);
    assert((!(c.options & NAND_ROM)) == enabled);
    assert(m.flags == (enabled ? MTD_CAP_NANDFLASH : 0));
    if (enabled) {
        assert(oob_reads == 2048);
        assert(m._write_oob == mt6880_ubi_write_oob);
        assert(m._erase == mt6880_ubi_erase);
        assert(strstr(logbuf, "lab kernel: guarded rootfs_a UBI writes enabled"));
    } else {
        assert(!strstr(logbuf, "lab kernel: guarded rootfs_a UBI writes enabled"));
    }
}

#define REJECT(field,value) do { \
    __typeof__(field) saved = (field); (field) = (value); check(false); (field) = saved; \
} while (0)

int main(void)
{
    char *noslot = "console=ttyAMA0 rootwait";
    char *twoslot = "bootslot=a bootslot=a";
    char *slotb = "bootslot=b";
    char *ubimtd = "bootslot=a ubi.mtd=29";
    char *ubiblock = "bootslot=a ubi.block=0,0";
    char *mtdparts = "bootslot=a mtdparts=spi0.0:1M(rootfs)";
    char *rgtest = "bootslot=a rgtest=nandsim";
    char *rdinit = "bootslot=a rdinit=/init";
    char *inits = "bootslot=a init=/sbin/init";

    c = (struct nand_chip){.options = NAND_ROW_ADDR_3, .slc = 1, .subpagesize = 4096,
        .id = {{0xad,0xa3,0x81,0x16,0x20,0x02,0xad,0xa3}, 6}, .ecc = {512,8,12},
        .bbt_td = &td, .bbt_md = &md, .bbt = memory};
    priv_data = (struct mtk_nfc_nand_chip){.nsels = 1, .spare_per_sector = 32,
        .fdm = {8,8}, .bad_mark = {7,288}};
    m = (struct mtd_info){.size = 1U<<30, .writesize = 4096,
        .erasesize = 262144, .oobsize = 256};
    memset(tables, 255, sizeof(tables));
    memcpy(tables[0], "Bbt0\1", 5);
    memcpy(tables[1], "1tbB\1", 5);
    memset(markers, 255, sizeof(markers));
    scratch_len = -1;
    ubi_len = 0;
    saved_command_line = cmdline;
    assert(mt6880_ubi_bootargs_ok());
    saved_command_line = (char *)"console=ttyAMA0 bootslot=a rootwait";
    assert(mt6880_ubi_bootargs_ok());
    saved_command_line = cmdline;
    check(true);
    assert(reads == 2);
    c.id.data[0] = 0;
    assert(!mt6880_geometry(&c));
    c.id.data[0] = 0xad;
    assert(mt6880_geometry(&c));

    REJECT(ubi_len, -1);
    REJECT(ubi_len, 4);
    REJECT(scratch_len, 0);
    REJECT(scratch_len, 4);
    REJECT(saved_command_line, NULL);
    REJECT(saved_command_line, (char *)"");
    REJECT(saved_command_line, noslot);
    REJECT(saved_command_line, twoslot);
    REJECT(saved_command_line, slotb);
    REJECT(saved_command_line, ubimtd);
    REJECT(saved_command_line, ubiblock);
    REJECT(saved_command_line, mtdparts);
    REJECT(saved_command_line, rgtest);
    REJECT(saved_command_line, rdinit);
    REJECT(saved_command_line, inits);


    for (int i = 0; i < 6; i++) REJECT(c.id.data[i], 0);
    REJECT(c.id.len, 5);
    REJECT(c.id.len, 7);
    REJECT(c.id.len, 8);
    REJECT(c.options, 0);
    REJECT(c.slc, 0);
    REJECT(c.ecc.strength, 8);
    REJECT(c.ecc.size, 1024);
    REJECT(c.ecc.steps, 4);
    REJECT(m.size, 1U<<29);
    REJECT(m.writesize, 2048);
    REJECT(m.erasesize, 131072);
    REJECT(m.oobsize, 128);
    REJECT(c.subpagesize, 2048);
    REJECT(c.badblockpos, 1);
    REJECT(priv_data.sels[0], 1);
    REJECT(priv_data.nsels, 2);
    REJECT(priv_data.spare_per_sector, 16);
    REJECT(priv_data.fdm.reg_size, 7);
    REJECT(priv_data.fdm.ecc_size, 7);
    REJECT(priv_data.bad_mark.sec, 6);
    REJECT(priv_data.bad_mark.pos, 287);
    REJECT(priv_data.io_failed, true);

    REJECT(machine_ok, false);
    REJECT(ecc_ok, false);
    REJECT(compat_ok, false);
    REJECT(ctrl_children, 2);
    REJECT(part_children, 49);
    REJECT(part_children, 51);
    REJECT(nand_reg_elems, 2);
    REJECT(part_reg_elems, 1);
    REJECT(cells_value, 0);
    REJECT(children[29].off, true);
    REJECT(children[29].ro, true);
    REJECT(children[29].slc, true);
    REJECT(children[0].ro, false);
    REJECT(children[0].off, true);
    REJECT(children[0].slc, true);
    REJECT(children[29].label, "rootfs");
    REJECT(children[0].label, "rootfs_a");
    REJECT(children[29].cells[0], 0x13640000);
    REJECT(children[29].cells[1], 0x0ff00000);
    REJECT(children[30].cells[0], 0x23601000);
    REJECT(children[0].cells[0], 1);

    REJECT(td.pages[0], -1);
    REJECT(td.pages[0], 262016);
    REJECT(md.pages[0], td.pages[0]);
    REJECT(md.pages[0], 261952);
    REJECT(td.options, NAND_BBT_CREATE);
    REJECT(md.options, NAND_BBT_WRITE);
    REJECT(c.bbt, NULL);
    REJECT(bad, 1);
    REJECT(m.ecc_stats.corrected, 1);
    REJECT(m.ecc_stats.failed, 1);
    for (int i = 1; i <= 3; i++) REJECT(read_error, i);
    REJECT(oob_error, 0);
    REJECT(oob_error, 1024);
    REJECT(oob_error, 2047);
    REJECT(markers[0], 0);
    REJECT(markers[1], 0);
    REJECT(markers[1024], 0);
    REJECT(markers[2047], 0);

    for (int i = 0; i < 1029; i++) REJECT(tables[1][i], tables[1][i] ^ 1);
    tables[0][4] = tables[1][4] = 2;
    check(false);
    tables[0][4] = tables[1][4] = 1;

    /* Every one of the 1024 A-rootfs PEBs must be good in the BBT. */
    for (int block = 0x4d8; block < 0x4d8 + 1024; block++)
        bbt_reject(block);

    /* Table PEBs may be reserved (01) or good (11), never bad. */
    bbt_set(4094, 0); check(false);
    bbt_set(4094, 1); check(true);
    bbt_set(4094, 2); check(false);
    bbt_set(4094, 3); check(true);
    bbt_set(4095, 0); check(false);
    bbt_set(4095, 1); check(true);
    bbt_set(4095, 2); check(false);
    bbt_set(4095, 3); check(true);
}
"""

if __name__ == "__main__":
    unittest.main()
