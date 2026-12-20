"""Compare MT6890 static IPv4 entries with the signed original B in user-mode QEMU."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import TOP, abupdate, fullimage, ubiprobe, upgrade
from firmware.full import inputs

MODULE = "6d49fd844389b35fb0072c6b34c499c6da68aca4c851558795098dbef243ee46"

# Only the IPv4 branches. Resolve the two MAC calls locally and replace the
# FE base pointer load with an address in this process. No kernel, DMA or MMIO.
ASM = r"""
.text
.macro code lo,hi
.incbin "factory.ko", 0x40+\lo, \hi-\lo
.endm
.balign 4096
.long 0
.global factory_hash
factory_hash:
code 0x18d4,0x195c
mac_hi:
code 0x1dc0,0x1dec
.global l2
l2:
code 0x2b88,0x2bac
bl mac_hi
code 0x2bb0,0x2bc8
bl mac_hi
code 0x2bcc,0x2c00
.global l3
l3:
code 0x2d18,0x2d68
.global l4
l4:
code 0x2f08,0x2f3c
.global ib1
ib1:
code 0x2f64,0x2fd0
adrp x1, fe
code 0x2fd4,0x2fd8
add x1, x1, :lo12:fe
code 0x2fdc,0x2ff4
.global ib2
ib2:
code 0x30a8,0x3118
.section .note.GNU-stack,"",@progbits
"""

CHECK = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "mt6890_foe.h"

unsigned fe[5];
extern unsigned factory_hash(unsigned, unsigned, unsigned, unsigned);
extern void l2(void *, void *), l3(void *, void *), l4(void *, void *);
extern void ib1(void *, void *), ib2(void *, void *);
static unsigned seed = 0x6890;
static unsigned sample(void) {
    seed ^= seed << 13;
    seed ^= seed >> 17;
    return seed ^= seed << 5;
}

int main(void) {
    unsigned char seen[RG_FOE_COUNT / RG_FOE_WAYS] = {0};
    for (unsigned i = 0; i < 131072; i++) {
        struct rg_foe sw, ref = {0};
        unsigned char in[192] = {0};
        unsigned port = i % 3, udp = i & 1;
        struct rg_tuple orig, reply;
        orig.src = sample(); orig.dst = sample(); orig.ports = sample();
        reply.src = orig.dst; reply.dst = sample();
        reply.ports = ((orig.ports & 65535) << 16) | (sample() & 65535);
        unsigned h = factory_hash(orig.src, orig.dst, orig.ports >> 16, orig.ports & 65535);
        assert(h < RG_FOE_COUNT && h == rg_hash(orig));
        seen[h / RG_FOE_WAYS] = 1;
        fe[4] = sample();
        in[0x15] = 8;
        in[0x18] = udp;
        in[0x9c] = port;
        for (int k = 0x28; k < 0x34; k++) in[k] = sample();
        in[0x28] = in[0x2e] = 2;
        memcpy(in+0x3c, &orig.src, 4);
        memcpy(in+0x40, &orig.dst, 4);
        memcpy(in+0x64, &reply.dst, 4);
        memcpy(in+0x68, &reply.src, 4);
        memcpy(in+0x8e, (char *)&orig.ports+2, 2);
        memcpy(in+0x90, &orig.ports, 2);
        memcpy(in+0x92, &reply.ports, 2);
        memcpy(in+0x94, (char *)&reply.ports+2, 2);
        l2(&ref, in); l3(&ref, in); l4(&ref, in); ib1(&ref, in); ib2(&ref, in);
        assert(rg_encode(&sw, orig, reply, udp ? 17 : 6, port, in+0x28, in+0x2e));
        sw.ib1 = rg_bind_word(sw.ib1, fe[4]);
        /* The static API also requests a keepalive. The trial clears it
         * because TB_CFG keepalive is disabled; the flow-cache bit and
         * the rest of the bound word match. */
        assert((ref.ib1 ^ sw.ib1) == 0x00008000);
        ref.ib1 &= ~0x00008000U;
        assert(!memcmp(&ref, &sw, sizeof(sw)));
    }
    assert(!memchr(seen, 0, sizeof(seen)));
    puts("PASS 131072 factory IPv4 entries, 8192 buckets, 3 outputs, TCP and UDP");
}
"""


@unittest.skipUnless(os.environ.get("RG_FACTORY_B"), "set RG_FACTORY_B to the approved B bundle")
class Factory(unittest.TestCase):
    def test_entries(self):
        source = Path(os.environ["RG_FACTORY_B"]).absolute()
        bundle = abupdate.Bundle("b", *(upgrade.read(source / p, cap) for p, cap in
                                zip(abupdate.NAMES, (256 << 20, 3680, 32 << 20), strict=True)))
        with upgrade.memory(bundle.validate()) as fd:
            original = inputs._read(fd, "lib/modules/5.15.150/hw_nat.ko", 2 << 20)
        self.assertEqual(fullimage.sha(original), MODULE)
        cc, env = ubiprobe.toolchain()
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            (d / "factory.ko").write_bytes(original)
            (d / "ref.S").write_text(ASM)
            (d / "check.c").write_text(CHECK)
            subprocess.run([cc, "-Wall", "-Werror", "-O2", "-static", "-I",
                            TOP / "kernel/src/drivers/net/ethernet/mediatek", "ref.S", "check.c",
                            "-o", "check"], cwd=d, env=env, check=True, timeout=30)
            subprocess.run(["qemu-aarch64", "./check"], cwd=d, check=True, timeout=30)

    @unittest.skipUnless(os.environ.get("RG_FLOW_LINUX"), "requires MT6890 flows kernel headers")
    def test_mib_window(self):
        """Compare all indices, including the upper half, with the original MIB reader."""
        import re
        source = Path(os.environ["RG_FACTORY_B"]).absolute()
        bundle = abupdate.Bundle("b", *(upgrade.read(source / p, cap) for p, cap in
                                zip(abupdate.NAMES, (256 << 20, 3680, 32 << 20), strict=True)))
        with upgrade.memory(bundle.validate()) as fd:
            original = inputs._read(fd, "lib/modules/5.15.150/hw_nat.ko", 2 << 20)
        self.assertEqual(fullimage.sha(original), MODULE)
        relative = Path("drivers/net/ethernet/mediatek")
        driver = (TOP / "kernel/src" / relative / "mt6890_ppe.c").read_text()
        reader = driver[driver.index("static bool rg_packets("):driver.index("static ssize_t rg_ppe_show")]
        tree = Path(os.environ["RG_FLOW_LINUX"]).absolute() / relative
        mapping = (tree / "mtk_eth_soc.c").read_text().split("mt6890_reg_map = {", 1)[1].split("\n};", 1)[0]
        base, = re.findall(r"\.ppe_base\s*=\s*(0x[0-9a-f]+),", mapping)
        constants = [line for line in (tree / "mtk_ppe_regs.h").read_text().splitlines()
                     if line.startswith("#define MTK_PPE_MIB_SER_")]
        cc, env = ubiprobe.toolchain()
        with tempfile.TemporaryDirectory() as name:
            d = Path(name)
            (d / "factory.ko").write_bytes(original)
            # Use an ordinary byte array for FE and skip only the spin
            # waiting for hardware to clear the request bit. Keep the
            # original command write, result loads and count extraction.
            (d / "ref.S").write_text(r"""
.text
.global factory_mib
factory_mib:
    mov x4, x3
    .incbin "factory.ko", 0x40+0xb54, 0xb68-0xb54
    .incbin "factory.ko", 0x40+0xb70, 0xbb8-0xb70
.section .note.GNU-stack,"",@progbits
""")
            (d / "driver.h").write_text(f"#define BASE {base}\n" + "\n".join(constants) + "\n" + reader)
            (d / "check.c").write_text(r"""
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
extern void factory_mib(u32 index, u64 *packets, u64 *bytes, u32 **fe);
struct rg_ppe { unsigned char *base; };
#define BIT(n) (1U << (n))
#define writel(v, ptr) (*(u32 *)(ptr) = (v))
#define readl(ptr) (*(u32 *)(ptr))
static bool timeout;
#define readl_poll_timeout_atomic(ptr, val, cond, us, bound) \
    ((val) = readl(ptr) & (timeout ? ~0U : ~BIT(16)), !(cond))
#include "driver.h"
int main(void)
{
    u32 regs[0x1000 / 4] = {0}, *fe = regs;
    struct rg_ppe p = { .base = (unsigned char *)fe + BASE };
    for (unsigned i=0; i<32768; ++i) {
        u64 packets, bytes, ours = 0;
        regs[0xf40/4] = 0xcafebabe;
        regs[0xf44/4] = (i*0x3179U << 16) | 0xabcdU;
        regs[0xf48/4] = i ? i * 0x9e3779b9U : 0xffffffffU;
        factory_mib(i, &packets, &bytes, &fe);
        u32 request = regs[0xf3c/4];
        assert(request == (BIT(16) | i) && bytes == 0xabcdcafebabeULL);
        regs[0xf3c/4] = 0;
        assert(rg_packets(&p, i, &ours) && request == regs[0xf3c/4]);
        assert(ours == packets && ours < (1ULL << 40));
    }
    timeout = true;
    u64 untouched = 42;
    assert(!rg_packets(&p, 17188, &untouched) && untouched == 42);
    puts("PASS 32768 MIB commands, original packet extraction and trial timeout");
}
""")
            subprocess.run([cc, "-Wall", "-Werror", "-O2", "-static", "ref.S", "check.c",
                            "-o", "check"], cwd=d, env=env, check=True, timeout=30)
            subprocess.run(["qemu-aarch64", "./check"], cwd=d, check=True, timeout=15)
