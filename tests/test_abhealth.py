"""Exercise the exact post-boot policy without any device or secret inputs."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK
from tests.test_nand_ubi import run_c


class ABHealth(unittest.TestCase):
    def test_policy(self):
        src = HERE / "nand/abhealth.c"
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            run_c(Path(tmp), '#define HEALTH_POLICY_ONLY\n#include "' + str(src) + '"\n' + r"""
#include <assert.h>
static image_t data, expected;
int main(void)
{
    static const unsigned char head[] = {
        0,65,66,48,255,255,255,255,15,0,1,0,14,0,1,0
    };
    for (int i=0;i<COPIES;i++) {
        memset(data[i], 17+i, BLOCK);
        memcpy(data[i]+HEADER, head, 16);
        memset(data[i]+HEADER+16, 255, 16);
    }
    memcpy(expected, data, sizeof(data));
    for (int n=0;n<256;n++) {
        for (int i=0;i<COPIES;i++) data[i][HEADER+9]=n;
        int actual = boot_count(data);
        assert(actual == (n<=6 ? n : -1));
        if (actual >= RESET_FROM) {
            for (int i=0;i<COPIES;i++) clear_count(data[i]);
            assert(!memcmp(expected,data,sizeof(data)));
        }
    }
    memcpy(data, expected, sizeof(data));
    for (int pos=0;pos<32;pos++) {
        for (int i=0;i<COPIES;i++) {
            data[i][HEADER+pos]^=1;
            assert(boot_count(data)<0);
            data[i][HEADER+pos]^=1;
        }
        if (pos<16 && pos!=9) {
            for (int i=0;i<COPIES;i++) data[i][HEADER+pos]^=1;
            assert(boot_count(data)<0);
            memcpy(data,expected,sizeof(data));
        }
    }
    for (int i=0;i<COPIES;i++) {
        data[i][HEADER+8]=14;
        data[i][HEADER+12]=15;
    }
    assert(boot_count(data)<0);
}
""")

    def test_service(self):
        service = HERE / "nand/abhealth.init"
        subprocess.run(["sh", "-n", service], check=True)
        script = service.read_text()
        self.assertIn('rg-abhealth "$id" --after-boot', script)
        self.assertNotIn("procd_set_param respawn", script)


class Visit(unittest.TestCase):
    def test_both_confirmed_only(self):
        source = HERE / "nand/abvisit.c"
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            run_c(Path(tmp), '#define VISIT_POLICY_ONLY\n#include "' + str(source) + '"\n' + r"""
#include <assert.h>
static image_t data, goal;
int main(void)
{
    for(int back=0;back<2;back++){
        unsigned char hdr[32]={0,65,66,48,255,255,255,255,15,0,1,0,14,0,1,0};
        if(back){hdr[8]=14;hdr[12]=15;}
        for(int n=0;n<=7;n++){
            hdr[13]=n;
            for(int i=0;i<4;i++){
                memset(data[i],i+53,BLOCK);
                memcpy(data[i]+HEADER,hdr,32);
            }
            assert(visit_ok(data,back)==(n<=back));
            assert(!visit_ok(data,!back));
            if(n>back) continue;
            for(int j=0;j<32;j++){
                data[3][HEADER+j]^=1;
                assert(!visit_ok(data,back));
                data[3][HEADER+j]^=1;
            }
            for(int j=0;j<16;j++){
                if(j==13 && back) continue;
                for(int i=0;i<4;i++) data[i][HEADER+j]^=1;
                assert(!visit_ok(data,back));
                for(int i=0;i<4;i++) data[i][HEADER+j]^=1;
            }
            memcpy(goal,data,sizeof(data));
            for(int i=0;i<4;i++){
                goal[i][HEADER+8]=back ? 15:14;
                goal[i][HEADER+12]=back ? 14:15;
                goal[i][HEADER+13]=0;
                exchange_confirmed(data[i]);
            }
            assert(!memcmp(goal,data,sizeof(data)));
        }
    }
}
""")

    def test_no_opaque_data_replay(self):
        from firmware import abvisit, ubi
        area = bytearray(range(256)) * 4096
        for src, values in (("a", [abvisit.A]), ("b", abvisit.B)):
            for ctrl in values:
                for off in range(2048, len(area), ubi.PEB):
                    area[off:off+16] = bytes.fromhex("00414230ffffffff" + ctrl)
                seen = abvisit.transition(area, src)
                expected = {8, 12, 13} if ctrl == abvisit.B[1] else {8, 12}
                self.assertEqual({(i - 2048) % ubi.PEB for i, (a, b)
                                  in enumerate(zip(area, seen)) if a != b}, expected)
                with self.assertRaises(ValueError):
                    abvisit.transition(area, "b" if src == "a" else "a")
                area[2064] ^= 1
                with self.assertRaises(ValueError):
                    abvisit.transition(area, src)
                area[2064] ^= 1
