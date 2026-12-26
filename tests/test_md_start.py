"""Exercise real CCCI start sequencing; the SMC implementation is never invoked."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from firmware import TOP, WORK
from tests.test_dpmaif_tx import definition


class ModemStart(unittest.TestCase):
    def test_remap_after_ccif_reset_before_power_on(self):
        source = (TOP / "kernel/src/drivers/misc/mediatek/eccci/modem_sys1.c").read_text()
        header = (TOP / "kernel/src/drivers/misc/mediatek/eccci/mt6890/modem_secure_base.h").read_text()
        selectors = re.search(r"enum CCCI_SECURE_REQ_ID \{.*?\};", header, re.S)[0]
        code = r"""
#include <assert.h>
#define MD_SETTING_FIRST_BOOT 1
#define IMG_MD 0
#define MD_DBG_DUMP_AP_REG 2
#define MTK_SIP_KERNEL_CCCI_CONTROL 0xc2000505UL
#define TAG ""
#define CCCI_BOOTUP_LOG(...) ((void)0)
#define atomic_set(p,v) (*(p)=(v))
struct arm_smccc_res { unsigned long a0,a1,a2,a3; };
struct ccci_modem {
    int index,hif_flag,reset_on_going,is_force_asserted;
    struct {
        struct { unsigned setting; } config;
        int img_info[1],md_dbg_dump_flag,is_in_ee_dump;
        char img_post_fix[16];
    } per_md_data;
};
@SELECTORS@
static int stage, syncs, late_inits, security_inits, first_error, power_error;
static void md_cd_io_remap_md_side_register(struct ccci_modem *md) { (void)md; }
static void md_sys1_sw_init(struct ccci_modem *md) { (void)md; }
static void ccci_md_clear_smem(int index,int first) { (void)index; (void)first; stage=0; }
static void ccci_hif_late_init(int index,int flag) { (void)index; (void)flag; late_inits++; }
static void ccci_init_security(void) { security_inits++; }
static int md_start_platform(struct ccci_modem *md) { (void)md; return first_error; }
static int ccci_get_md_check_hdr_inf(int index,int *info,char *post)
{ (void)index; (void)info; (void)post; return 0; }
static void ccci_md_hif_start(struct ccci_modem *md,int step)
{
    (void)md;
    if(step==1){assert(stage==0);stage=1;}
    else {assert(step==2&&stage==5);stage=6;}
}
static void arm_smccc_smc(unsigned long id,unsigned long selector,
                         unsigned long a2,unsigned long a3,unsigned long a4,
                         unsigned long a5,unsigned long a6,unsigned long a7,
                         struct arm_smccc_res *res)
{
    assert(id==0xc2000505UL&&selector==8);
    assert(!(a2|a3|a4|a5|a6|a7));
    assert(stage==1); stage=2; syncs++;
    res->a0=0;
}
static int md_cd_power_on(struct ccci_modem *md)
{ (void)md; assert(stage==2);stage=3;return power_error; }
static int md_cd_let_md_go(struct ccci_modem *md)
{ assert(stage==3&&md->reset_on_going==0);stage=4;return 0; }
static void wdt_enable_irq(struct ccci_modem *md)
{ (void)md;assert(stage==4);stage=5; }
@START@
int main(void)
{
    struct ccci_modem md={.reset_on_going=1,
                         .per_md_data.config.setting=MD_SETTING_FIRST_BOOT};
    assert(md_cd_start(&md)==0&&stage==6&&syncs==1);
    assert(late_inits==1&&security_inits==1);
    assert(!(md.per_md_data.config.setting&MD_SETTING_FIRST_BOOT));
    md.reset_on_going=1;
    assert(md_cd_start(&md)==0&&stage==6&&syncs==2);
    assert(late_inits==1&&security_inits==1);

    md.per_md_data.config.setting=MD_SETTING_FIRST_BOOT;
    first_error=-7;
    assert(md_cd_start(&md)==-7&&stage==0&&syncs==2);
    assert(md.per_md_data.config.setting&MD_SETTING_FIRST_BOOT);
    first_error=0; power_error=-9; md.reset_on_going=1;
    assert(md_cd_start(&md)==-9&&stage==3&&syncs==3);
    assert(md.reset_on_going==1);
    assert(md_cd_start(&md)==-9&&stage==3&&syncs==4);
    assert(md.reset_on_going==1);
    power_error=0;
    assert(md_cd_start(&md)==0&&stage==6&&syncs==5);
}
"""
        code = code.replace("@SELECTORS@", selectors).replace("@START@", definition(source, "md_cd_start"))
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            exe = Path(folder) / "md-start"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            "-fsanitize=address,undefined", "-x", "c", "-", "-o", str(exe)],
                           input=code, text=True, check=True, timeout=10)
            subprocess.run([exe], check=True, timeout=3)
