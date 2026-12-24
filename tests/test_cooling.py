from pathlib import Path
import tempfile
import unittest


class Endpoints(unittest.TestCase):
    def test_shared_modem_and_pa_messages(self):
        from tests.test_nand_ubi import run_c
        from firmware import TOP, WORK
        header = TOP / "kernel/src/drivers/misc/mediatek/eccci/rg500l_radio.h"
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            run_c(Path(tmp), '#include "' + str(header) + '"\n' + r"""
#include <assert.h>
static unsigned last, count;
static int result;
static int send(unsigned word)
{
    last=word; count++;
    return result;
}
int main(void)
{
    struct rg_requests s = {0};
    int temp;
    assert(!rg_rf_mc(0x4620,&temp) && temp==32000);
    assert(!rg_rf_mc(0xf6,&temp) && temp==-10000);
    assert(rg_rf_mc(0x80,&temp)==-ENODATA);
    assert(rg_rf_mc(0x7f,&temp)==-ENODATA);
    assert(rg_request(&s,4,0,send)==-EINVAL);
    assert(rg_request(&s,RG_MD5,7,send)==-EINVAL);
    assert(rg_request(&s,RG_NR_PA,4,send)==-EINVAL && !count);
    assert(!rg_request(&s,RG_MD4,5,send) && last==0x1040003);
    assert(!rg_request(&s,RG_MD5,2,send) && count==1);
    assert(!rg_request(&s,RG_MD5,0,send) && count==1);
    assert(!rg_request(&s,RG_MD5,3,send) && count==1);
    result=-EIO;
    assert(rg_request(&s,RG_MD4,0,send)==-EIO && s.level[RG_MD4]==5);
    result=0;
    assert(!rg_request(&s,RG_MD4,0,send) && last==0x20003);
    assert(!rg_request(&s,RG_MD5,0,send) && last==0x103);
    assert(!rg_request(&s,RG_NR_PA,3,send) && last==0x804000a);
    assert(!rg_request(&s,RG_LTE_PA,2,send) && last==0x603000a);
    result=1;
    assert(rg_request(&s,RG_LTE_PA,0,send)==-EIO && s.level[RG_LTE_PA]==2);
    result=0;
    assert(!rg_request(&s,RG_LTE_PA,0,send) && last==0x3000a);
    assert(!rg_request(&s,RG_NR_PA,0,send) && last==0x4000a);
}
""")
