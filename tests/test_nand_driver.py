"""Exercise the lab patch as host C. No MTD, Kbuild, or device access."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
WORK = TOP / "work/firmware"
PATCH = TOP / "firmware/nand/mt6880-pio.patch"
KERNEL = WORK / "installed-kernel"
NFI = "drivers/mtd/nand/raw/mtk_nand.c"
ECC = "drivers/mtd/nand/ecc-mtk.c"


def functions(src, *names):
    """Take function definitions verbatim, excluding forward declarations."""
    return "\n".join(re.search(
        rf"^(?:static (?:inline )?)?(?:int|bool|u8|void) \*?{name}\([^;{{]+\n\{{.*?^\}}", src, re.M | re.S
    )[0] for name in names)


def run_c(directory, code):
    env = dict(os.environ, TMPDIR=str(directory))
    subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-O2", "-x", "c",
                    "-", "-o", "test"], input=code, cwd=directory, env=env,
                   text=True, check=True, timeout=30)
    subprocess.run(["./test"], cwd=directory, env=env, check=True, timeout=10)


class Scratch(unittest.TestCase):
    def setUp(self):
        WORK.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.patch = PATCH.read_text()
        self.added = "\n".join(line[1:] for line in self.patch.splitlines()
                               if line.startswith("+") and not line.startswith("+++"))
        self.defines = "\n".join(line for line in self.added.splitlines()
                                 if line.startswith("#define RG_"))

    def test_window_and_commands(self):
        run_c(self.tmp, TYPES + self.defines + "\n" + functions(
            self.added, "mt6880_page_allowed", "mt6880_check_op",
            "mt6880_write_oob", "mt6880_erase") + WINDOW)

    def test_unlock(self):
        # Model exactly one split in the board partition table.
        table = (TOP / "kernel/ab256.dtsi").read_text()
        parts = re.findall(r'label = "(\w+)"; reg = <(\w+) (\w+)>; read-only;', table)
        self.assertEqual(len(parts), 50)
        self.assertEqual(parts[29], ("rootfs_a", "0x13600000", "0x10000000"))
        parts[29:30] = [("rootfs_a", "0x13600000", "0xffc0000"),
                        ("rg_scratch", "0x235c0000", "0x40000")]
        rows = "\n".join(f'{{"{name}", {{{start}, {size}}}, {int(i != 30)}}},'
                          for i, (name, start, size) in enumerate(parts))
        run_c(self.tmp, TYPES + self.defines + "\n" + FLASH.replace("/* table */", rows)
              + functions(self.added, "mt6880_write_oob", "mt6880_erase",
                          "mt6880_geometry", "mt6880_layout_ok", "mt6880_bbt_page",
                          "mt6880_tables_match", "mt6880_bbt_ok", "mt6880_setup_scratch")
              + UNLOCK)

    @unittest.skipUnless((KERNEL / NFI).is_file(), "needs installed kernel sources")
    def test_patched_pio(self):
        self.assertEqual(re.findall(r"^\+\+\+ b/(.+)$", self.patch, re.M), [NFI, ECC])
        for name in [NFI, ECC]:
            dst = self.tmp / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(KERNEL / name, dst)
        subprocess.run(["patch", "-p1", "--batch", "--fuzz=0", "-i", PATCH],
                       cwd=self.tmp, check=True, env=dict(os.environ, TMPDIR=str(self.tmp)))
        src = (self.tmp / NFI).read_text()
        for name in ("mt6880_read_pio", "mtk_nfc_read_page_raw", "mt6880_init_bbt"):
            self.assertEqual(functions(src, name), functions((KERNEL / NFI).read_text(), name))
        self.assertIn("mtk_ecc_wait_idle(ecc, op)", functions(
            (self.tmp / ECC).read_text(), "mtk_ecc_wait_done"))
        regs = src[src.index("#define NFI_CNFG"):src.index("struct mtk_nfc_caps {")]
        run_c(self.tmp, TYPES + regs + self.defines + "\n" + MOCK_NFI + functions(
            src, "mtk_data_len", "oob_ptr", "mtk_nfc_bad_mark_swap", "mtk_nfc_write_fdm",
            "mtk_nfc_read_fdm", "mt6880_read_pio",
            "mt6880_page_allowed", "mt6880_check_op", "mt6880_io_error",
            "mt6880_write_pio", "mt6880_status", "mt6880_scratch_op", "mtk_nfc_exec_op",
            "mtk_nfc_write_page_hwecc", "mtk_nfc_write_page_raw",
            "mtk_nfc_write_subpage_hwecc", "mtk_nfc_write_oob_std") + BUS)


TYPES = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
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
    bool scratch, io_failed;
    write_cb write_oob;
    erase_cb erase;
    int nsels, sels[1], spare_per_sector;
    struct mtk_nfc_fdm { int reg_size, ecc_size; } fdm;
    struct { unsigned sec, pos; void (*bm_swap)(struct mtd_info *, u8 *, int); } bad_mark;
};
static struct mtd_info m;
static struct nand_chip c;
static struct mtk_nfc_nand_chip priv_data;
#define to_mtk_nand(chip) ((void)(chip), &priv_data)
#define nand_to_mtd(chip) ((void)(chip), &m)
#define mtd_to_nand(mtd) ((void)(mtd), &c)
#define dev_warn(...) ((void)0)
#define dev_err(...) ((void)0)
"""

WINDOW = r"""
static int wr(struct mtd_info *mtd, loff_t a, struct mtd_oob_ops *ops) { return 42; }
static int er(struct mtd_info *mtd, struct erase_info *info) { return 43; }
int main(void)
{
    u8 addr[3], data[4096];
    struct nand_op_instr seq[] = {
        {.type=NAND_OP_CMD_INSTR, .ctx.cmd.opcode=0x60},
        {.type=NAND_OP_ADDR_INSTR, .ctx.addr={3,addr}},
        {.type=NAND_OP_CMD_INSTR, .ctx.cmd.opcode=0xd0},
        {.type=NAND_OP_WAITRDY_INSTR}
    };
    struct nand_operation op={0,4,true,seq};
    struct mtd_oob_ops w={.datbuf=data,.len=4096};
    struct erase_info e={.len=262144};
    priv_data.write_oob=wr;
    priv_data.erase=er;
    for (int i=-1; i<=262144; ++i) {
        loff_t pos=(loff_t)i*4096;
        bool good = pos>=0x235c0000 && pos<0x23600000;
        assert(mt6880_page_allowed(i)==good);
        assert(mt6880_write_oob(&m,pos,&w)==(good ? 42 : -EROFS));
        e.addr=pos;
        assert(mt6880_erase(&m,&e)==(pos==0x235c0000 ? 43 : -EROFS));
        addr[0]=i; addr[1]=i>>8; addr[2]=i>>16;
        assert((mt6880_check_op(&op,true)==0)==(pos==0x235c0000));
        assert(mt6880_check_op(&op,false)<0);
    }
    e.addr=0x235c0000; e.len*=2;
    assert(mt6880_erase(&m,&e)<0);
    for (int i=1;i<4096;i++) {
        assert(mt6880_write_oob(&m,e.addr+i,&w)<0);
        w.len=i;
        assert(mt6880_write_oob(&m,e.addr,&w)<0);
        w.len=4096;
    }
    w.len=262144;
    assert(mt6880_write_oob(&m,e.addr,&w)==42);
    assert(mt6880_write_oob(&m,e.addr+4096,&w)<0);
    w.len=SIZE_MAX-4095;
    assert(mt6880_write_oob(&m,e.addr,&w)<0);
    w.len=4096; w.mode=MTD_OPS_RAW;
    assert(mt6880_write_oob(&m,e.addr,&w)<0);
    w.mode=MTD_OPS_AUTO_OOB; w.oobbuf=data;
    assert(mt6880_write_oob(&m,e.addr,&w)<0);
    w.datbuf=NULL;
    assert(mt6880_write_oob(&m,e.addr,&w)<0);
    addr[0]=0xc0; addr[1]=0x35; addr[2]=2;
    assert(!mt6880_check_op(&op,true));
    op.cs=1; assert(mt6880_check_op(&op,true)<0);
    op.cs=0; op.ninstrs=3; assert(mt6880_check_op(&op,true)<0);
    op.ninstrs=4; seq[1].ctx.addr.naddrs=2; assert(mt6880_check_op(&op,true)<0);
    seq[1].ctx.addr.naddrs=3; seq[3].type=NAND_OP_DATA_OUT_INSTR;
    assert(mt6880_check_op(&op,true)<0);
    op.deassert_wp=false; assert(mt6880_check_op(&op,true)<0);
    seq[0].ctx.cmd.opcode=0; op.ninstrs=3;
    for (int i=0;i<256;i++) {
        seq[2].ctx.cmd.opcode=i;
        bool ok=i==0 || i==5 || i==0x30 || i==0x70 || i==0x90 ||
                i==0xe0 || i==0xec || i==0xee || i==0xff;
        assert((!mt6880_check_op(&op,false))==ok);
        assert((!mt6880_check_op(&op,true))==ok);
    }
    seq[2].type=NAND_OP_DATA_OUT_INSTR;
    assert(mt6880_check_op(&op,true)<0);
}
"""

FLASH = r"""
/* Fake OF nodes, ECC reads, and raw physical markers at probe time. */
struct device_node { const char *label; u32 cells[2]; bool ro; };
static struct device_node children[] = {
/* table */
};
static struct device_node ctrl, parts_node, ecc_node;
static int opt_len, read_error, bad, reads;
static u8 tables[2][4096], memory[8192], markers[2];
static struct desc td={{262080}}, md={{262016}};
#define __free(fn)
#define nand_is_slc(chip) ((chip)->slc)
#define of_machine_is_compatible(name) (!strcmp(name,"cyber,rg500l-eu-aa"))
#define of_get_parent(np) (&ctrl)
#define of_get_child_by_name(np,name) (&parts_node)
#define of_parse_phandle(np,key,i) (&ecc_node)
#define of_get_child_count(np) ((np)==&ctrl ? 1 : ARRAY_SIZE(children))
#define of_device_is_available(np) ((np)!=NULL)
#define of_device_is_compatible(np,name) (true)
#define of_property_count_u32_elems(np,key) ((np)==&ctrl ? 1 : 2)
#define of_property_read_bool(p,key) (!strcmp(key,"read-only") && (p)->ro)
#define of_property_read_u32(np,k,p) (*(p)=1,0)
#define of_property_read_string(np,k,p) (*(p)=(np)->label,0)
#define of_property_read_u32_array(np,k,p,n) (memcpy(p,(np)->cells,sizeof((np)->cells)),0)
#define for_each_child_of_node_scoped(np,p) \
    for (struct device_node *p=children;p!=children+ARRAY_SIZE(children);++p)
#define of_find_property(np,key,p) (*(p)=opt_len,!strcmp(key,"rg500l,scratch-test") && opt_len>=0)
#define kmalloc(n,f) ((n)==sizeof(memory) ? memory : NULL)
#define mtd_block_isbad(mtd,a) (bad)
static int mtd_read(struct mtd_info *mtd, loff_t a, size_t size, size_t *len, u8 *buf)
{
    int index=(a==0x3ffc0000) ? 0 : 1;
    assert(a==(index ? 0x3ff80000 : 0x3ffc0000) && size==4096 && c.pagecache.page==-1);
    c.pagecache.page=a/4096;
    reads++;
    memcpy(buf,tables[index],size);
    *len=size-(read_error==3);
    return read_error==index+1 ? -EIO : 0;
}
static int mtd_read_oob(struct mtd_info *mtd, loff_t a, struct mtd_oob_ops *o)
{
    assert((a==0x235c0000 || a==0x235c1000) && o->ooblen==1 && o->mode==MTD_OPS_RAW);
    *o->oobbuf=markers[(a-0x235c0000)/4096];
    o->oobretlen=1;
    return read_error==4 ? -EIO : 0;
}
"""

UNLOCK = r"""
static void check(bool enabled)
{
    c.options |= NAND_ROM;
    priv_data.scratch=false;
    m._panic_write=m._block_markbad=&c;
    m.flags=0;
    reads=0;
    mt6880_setup_scratch(&c,&ctrl);
    assert(!m._block_markbad && !m._panic_write);
    assert(priv_data.scratch==enabled && !(c.options & NAND_ROM)==enabled);
    assert(m.flags==(enabled ? MTD_CAP_NANDFLASH : 0));
    if (enabled) assert(reads==2 && m._erase==mt6880_erase && m._write_oob==mt6880_write_oob);
}
#define REJECT(field,value) do { \
    __typeof__(field) saved=(field); (field)=(value); check(false); (field)=saved; \
} while (0)
int main(void)
{
    c=(struct nand_chip){.options=NAND_ROW_ADDR_3, .slc=1, .subpagesize=4096,
        .id={{0xad,0xa3,0x81,0x16,0x20,0x02,0xad,0xa3},6}, .ecc={512,8,12},
        .bbt_td=&td, .bbt_md=&md, .bbt=memory};
    priv_data=(struct mtk_nfc_nand_chip){.nsels=1, .spare_per_sector=32,
        .fdm={8,8}, .bad_mark={7,288}};
    m=(struct mtd_info){.size=1U<<30, .writesize=4096, .erasesize=262144, .oobsize=256};
    memset(tables,255,sizeof(tables));
    memcpy(tables[0],"Bbt0\1",5);
    memcpy(tables[1],"1tbB\1",5);
    markers[0]=markers[1]=255;
    check(true);
    REJECT(opt_len,-1);
    REJECT(opt_len,4);
    for (int i=0;i<6;i++) REJECT(c.id.data[i],0);
    REJECT(c.id.len,5);
    REJECT(c.id.len,7);
    REJECT(c.id.len,8);
    REJECT(c.options,0);
    REJECT(c.slc,0);
    REJECT(c.ecc.strength,8);
    REJECT(c.ecc.size,1024);
    REJECT(m.size,1U<<29);
    REJECT(m.writesize,2048);
    REJECT(m.erasesize,131072);
    REJECT(m.oobsize,128);
    REJECT(priv_data.sels[0],1);
    REJECT(priv_data.nsels,2);
    REJECT(priv_data.fdm.reg_size,7);
    REJECT(priv_data.bad_mark.pos,287);
    REJECT(priv_data.io_failed,true);
    for (int i=0;i<51;i++) REJECT(children[i].ro,!children[i].ro);
    REJECT(children[30].cells[0],0x23600000);
    REJECT(children[29].cells[1],0x10000000);
    REJECT(children[30].label,"alias");
    REJECT(td.pages[0],-1);
    REJECT(md.pages[0],td.pages[0]);
    REJECT(md.pages[0],262016-64);
    REJECT(md.options,NAND_BBT_WRITE);
    REJECT(td.options,NAND_BBT_CREATE);
    REJECT(c.bbt,NULL);
    REJECT(bad,1);
    REJECT(m.ecc_stats.corrected,1);
    REJECT(m.ecc_stats.failed,1);
    for (int i=1;i<=4;i++) REJECT(read_error,i);
    for (int i=0;i<2;i++) REJECT(markers[i],0);
    for (int i=0;i<1029;i++) REJECT(tables[1][i],tables[1][i]^1);
    tables[0][4]=tables[1][4]=2;
    check(false);
    tables[0][4]=tables[1][4]=1;
    /* Independent calculation for PEB 2263, in the high pair of byte 565. */
    for (int v=0;v<4;v++) {
        tables[0][5+565]=tables[1][5+565]=63|(v<<6);
        check(v==3);
    }
    tables[0][1028]=tables[1][1028]=0x5f;
    check(true);
    tables[0][1028]=tables[1][1028]=0x1f;
    check(false);
}
"""

MOCK_NFI = r"""
#define BIT(b) (1u << (b))
#define GENMASK(hi,lo) (((2u << (hi))-1) & ~((1u << (lo))-1))
#define swap(a,b) do { u8 tmp=(a); (a)=(b); (b)=tmp; } while (0)
#define nand_get_controller_data(chip) (&controller)
#define mtk_nfc_select_target(chip,cs) ((void)0)
#define mtk_nfc_exec_instr(chip,in) (read_cycles++,0)
#define mtk_nfc_write_page(mtd,...) ((void)(mtd),abort(),0)
#define mtk_nfc_format_page(...) abort()
#define mtk_nfc_format_subpage(...) (abort(),0)
#define udelay(n) ((void)0)
enum { ECC_ENCODE=1, ECC_NFI_MODE=2, ECC_DECODE=3 };
struct caps { bool mt6880_layout; };
struct mtk_nfc {
    struct caps *caps;
    struct { int mode, op, sectors; } ecc_cfg;
    int regs;
    u8 buffer[4352];
};
static struct caps caps={true};
static struct mtk_nfc controller={.caps=&caps};
enum failure { OK, PRE, RESET, CONFIG, CMD, ADDRESS, ENABLE, FIFO, SLOW, COUNT, IDLE,
               CONFIRM, BUSY, STATUS, FAIL, PROTECT, NOT_READY };
static enum failure fault;
static unsigned read_cycles, words, ncmd, naddr, checks, resets, conf, con, star;
static u8 commands[2], addr[5], wire[4096], fdm[64];
static bool encoding;
typedef long ktime_t;
#define ktime_get() (fault==SLOW ? words*1000 : words)
#define ktime_add_us(a,b) ((a)+(b))
#define ktime_after(a,b) ((a)>(b))
#define dev_info_once(...) ((void)0)
#define mtk_nfc_update_ecc_stats(...) 0
static unsigned read_words;
static u32 nfi_readl(struct mtk_nfc *n, int reg)
{
    u32 value;
    assert(encoding && controller.ecc_cfg.op==ECC_DECODE);
    if (reg==NFI_DATAR) {
        assert(conf==0x6302 && con==0x8100 && star && read_words<1024);
        memcpy(&value,wire+4*read_words++,4);
    } else {
        assert(reg>=NFI_FDML(0) && reg<=NFI_FDMM(7));
        memcpy(&value,fdm+(reg-NFI_FDML(0)),4);
    }
    return value;
}
static void nfi_writel(struct mtk_nfc *n, u32 val, int reg)
{
    if (reg==NFI_DATAW) {
        assert(encoding && conf==0x6300 && con==0x8200 && star==1 && words<1024);
        memcpy(wire+4*words++,&val,4);
    } else if (reg>=NFI_FDML(0) && reg<=NFI_FDMM(7)) {
        assert(encoding && !words);
        memcpy(fdm+(reg-NFI_FDML(0)),&val,4);
    } else if (reg==NFI_CNFG) conf=val;
    else if (reg==NFI_CON) con=val;
    else if (reg==NFI_STRDATA) star=val;
    else assert(reg==NFI_CSEL && val==0);
}
#define nfi_writew nfi_writel
static int sample(int reg, int timeout)
{
    assert(timeout>0 && timeout<=500000);
    if (reg==NFI_PIO_DIRDY) return !(fault==FIFO && words==991);
    if (reg==NFI_ADDRCNTR) return (fault==COUNT ? 7 : 8)<<12;
    assert(reg==NFI_STA && ncmd==2);
    return fault==BUSY ? STA_BUSY : 0;
}
#define readl_poll_timeout(reg,v,ok,d,t) ((v)=sample(reg,t), (ok) ? 0 : -ETIMEDOUT)
#define readl_poll_timeout_atomic readl_poll_timeout
#define mtk_nfc_hw_reset(nfc) (fault==RESET ? -ETIMEDOUT : 0)
#define mtk_nfc_hw_runtime_config(mtd) (fault==CONFIG ? -EINVAL : 0)
#define nand_reset_op(chip) ((void)++resets)
#define mtk_ecc_wait_done(ecc,op) (fault==IDLE ? -ETIMEDOUT : 0)
#define mtk_ecc_disable(ecc) do { assert(encoding); encoding=false; } while (0)
#define mtk_ecc_enable(ecc,cfg) enable()
static int enable(void)
{
    assert(!encoding && controller.ecc_cfg.mode==ECC_NFI_MODE &&
           controller.ecc_cfg.op==(words ? ECC_DECODE : ECC_ENCODE) && controller.ecc_cfg.sectors==8);
    encoding=fault!=ENABLE;
    return encoding ? 0 : -EIO;
}
static int mtk_nfc_send_command(struct mtk_nfc *n, u8 cmd)
{
    assert(ncmd<2 && !encoding);
    commands[ncmd++]=cmd;
    return fault==(ncmd==1 ? CMD : CONFIRM) ? -EIO : 0;
}
static int mtk_nfc_send_address(struct mtk_nfc *n, int a)
{
    assert(ncmd==1 && naddr<5);
    addr[naddr++]=a;
    return fault==ADDRESS && naddr==3 ? -EIO : 0;
}
static int nand_status_op(struct nand_chip *chip, u8 *status)
{
    checks++;
    assert(ncmd==(checks==1 ? 0 : 2));
    *status=NAND_STATUS_READY|NAND_STATUS_WP;
    if (checks==1) return fault==PRE ? -ETIMEDOUT : 0;
    if (fault==FAIL) *status|=1;
    if (fault==PROTECT) *status&=~NAND_STATUS_WP;
    if (fault==NOT_READY) *status&=~NAND_STATUS_READY;
    return fault==STATUS ? -ETIMEDOUT : 0;
}
"""

BUS = r"""
static u8 oob[256], buf[4096];
static void setup(enum failure failure)
{
    fault=failure;
    words=ncmd=naddr=checks=resets=conf=con=star=0;
    priv_data=(struct mtk_nfc_nand_chip){.scratch=true,.nsels=1,.spare_per_sector=32,
        .fdm={8,8},.bad_mark={7,288,mtk_nfc_bad_mark_swap}};
    m=(struct mtd_info){.writesize=4096,.oobsize=256};
    c=(struct nand_chip){.oob_poi=oob,.ecc={512,8,12}};
    memset(oob,0,sizeof(oob));
    memset(fdm,0,sizeof(fdm));
}
int main(void)
{
    u8 row[]={0xc0,0x35,2};
    struct nand_op_instr seq[] = {
        {.type=NAND_OP_CMD_INSTR,.ctx.cmd.opcode=0x60},
        {.type=NAND_OP_ADDR_INSTR,.ctx.addr={3,row}},
        {.type=NAND_OP_CMD_INSTR,.ctx.cmd.opcode=0xd0},
        {.type=NAND_OP_WAITRDY_INSTR}
    };
    struct nand_operation op={0,4,true,seq};
    setup(OK);
    priv_data.scratch=false;
    assert(mtk_nfc_exec_op(&c,&op,false)<0);
    assert(mtk_nfc_write_page_hwecc(&c,buf,0,0x235c0)<0);
    priv_data.scratch=true;
    assert(mtk_nfc_write_page_raw(&c,buf,0,0x235c0)<0);
    assert(mtk_nfc_write_subpage_hwecc(&c,0,512,buf,0,0x235c0)<0);
    assert(mtk_nfc_write_oob_std(&c,0x235c0)<0);
    assert(mtk_nfc_write_page_hwecc(&c,buf,1,0x235c0)<0);
    assert(mtk_nfc_write_page_hwecc(&c,NULL,0,0x235c0)<0);
    assert(mtk_nfc_write_page_hwecc(&c,buf,0,0x235bf)<0);
    assert(mtk_nfc_write_page_hwecc(&c,buf,0,0x23600)<0);
    assert(!mtk_nfc_exec_op(&c,&op,true));
    assert(!ncmd && !checks && !read_cycles);
    assert(!mtk_nfc_exec_op(&c,&op,false));
    assert(ncmd==2 && commands[0]==0x60 && commands[1]==0xd0 && naddr==3 &&
           !memcmp(addr,row,3) && !words && checks==2);
    for (int page=0x235c0;page<0x23600;page++) {
        setup(OK);
        for (int i=0;i<4096;i++) buf[i]=(i+page)%251;
        u8 saved=buf[3872];
        assert(!mtk_nfc_write_page_hwecc(&c,buf,0,page));
        assert(ncmd==2 && commands[0]==0x80 && commands[1]==0x10 && naddr==5);
        assert(!addr[0] && !addr[1] && (addr[2]+256*addr[3]+65536*addr[4])==page);
        assert(words==1024 && !encoding && !con && !star && checks==2);
        assert(buf[3872]==saved && wire[3872]==255 && fdm[56]==saved);
        for (int i=0;i<64;i++) assert(i==56 || fdm[i]==255);
        /* Replay the captured FIFO and FDM through the real PIO read path.
         * The mock supplies error-free data, it does not implement BCH. */
        u8 out[4096];
        read_words=0;
        memset(oob,0,sizeof(oob));
        assert(!mt6880_read_pio(&m,&c,out,0,8,4096,0));
        assert(read_words==1024 && !encoding && !memcmp(out,buf,4096) && oob[0]==255);
    }
    for (int erase=0;erase<=1;erase++) for (int i=PRE;i<=NOT_READY;i++) {
        if (erase && i>=ENABLE && i<=IDLE) continue;
        setup(i);
        int ret=erase ? mtk_nfc_exec_op(&c,&op,false) :
                        mtk_nfc_write_page_hwecc(&c,buf,0,0x235c0);
        assert(ret<0 && !encoding && !con && !star && resets==1);
        assert(ncmd==(i<CMD ? 0 : i<CONFIRM ? 1 : 2));
        assert((c.options & NAND_ROM) && !priv_data.scratch && priv_data.io_failed);
        fault=OK;
        assert(mtk_nfc_exec_op(&c,&op,false)<0);
        assert(mtk_nfc_write_page_hwecc(&c,buf,0,0x235c0)<0);
    }
    /* A failed test must leave normal READ0 / READSTART sequences available. */
    op.deassert_wp=false;
    seq[0].ctx.cmd.opcode=0;
    seq[2].ctx.cmd.opcode=0x10;
    assert(mtk_nfc_exec_op(&c,&op,false)<0 && read_cycles==0);
    seq[2].ctx.cmd.opcode=0x30;
    assert(!mtk_nfc_exec_op(&c,&op,false) && read_cycles==4);
}
"""


if __name__ == "__main__":
    unittest.main()
