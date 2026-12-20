"""Read-only MT6890 LK, DT and MED-MCU ABI checks. No USB, DMA or mailbox I/O."""
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import zlib

from firmware import TOP, WORK, abbackup, fullimage, ramcheck, ubiprobe, upgrade

BOOT = "8a183a587d25b5f37a8f637a24e345ca35b6b6b7ae3e36afc04a11cfe2adf55e"
IMAGE = "f52c1b27e94bc81ab59d2846bcbe33c2b90f6538d10764a54f45442abd2c225c"
INC = TOP / "kernel/src/include"

# Preserve relative PC loads, replace the LK allocator and FDT calls
# with stdout. Test only the arguments of the two calls, not their effects.
LK = r"""
.syntax unified
.thumb
.text
.global _start
.thumb_func
_start:
    bl allocate
    bl export_desc
    movs r0, #0
    movs r7, #1
    svc #0

.org 0xec
.thumb_func
allocate:
    .incbin "lk", 0x2f8ec, 0x2f91a - 0x2f8ec
    push {r0-r3}
    mov r1, sp
    movs r2, #32
    movs r0, #1
    movs r7, #4
    svc #0
    add sp, #80
    pop {r4,r5,r7,pc}

.org 0x20c
    .incbin "lk", 0x2fa0c, 4
.org 0x238
.thumb_func
export_desc:
    .incbin "lk", 0x2fa38, 0x2fa44 - 0x2fa38
    movs r0, #1
    nop
    .incbin "lk", 0x2fa48, 0x2fa5e - 0x2fa48
    mov r1, sp
    movs r2, #4
    movs r0, #1
    movs r7, #4
    svc #0
    add sp, #8
    pop {r4,r6,r7,pc}
.org 0x334
    .incbin "lk", 0x2fb34, 0x20
"""

# Extract only the contiguous table calculation and ready message packing.
# x5 and x0 are arbitrary integers in the first fragment, never dereferenced.
ARM64 = r"""
.text
.global populate
populate:
    mov x5, x0
    mov x0, xzr
    mov x2, xzr
    mov w3, wzr
    .incbin "Image", 0xc95f00, 0x28
    ret
.global capture
capture:
    sub sp, sp, #128
    mov x9, x1
    .incbin "Image", 0x892c28, 0x882cd0 - 0x882c28
    stp w1, w4, [x9], #8
    mov w5, #18
1:
    ldr w6, [x3], #4
    str w6, [x9], #4
    subs w5, w5, #1
    b.ne 1b
    add sp, sp, #128
    ret
// mbox_setup_pin_table on MBOX2. Redirect only the absolute references
// to the TX/RX tables, mbox metadata and counts into local test buffers.
.global pins
pins:
    mov x9, x0
    mov x3, x1
    mov x14, x1
    mov w0, #2
    mov w6, #96
    .incbin "Image", 0x49978c, 0x489828 - 0x48978c
    mov x8, x14
    mov w7, #0
    nop
    .incbin "Image", 0x499834, 0x4898b8 - 0x489834
    ret
.section .note.GNU-stack,"",@progbits
"""

CHECK = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "rg500l_med.h"

struct row { unsigned long long id, base, virt, size; };
extern void populate(unsigned long long base, struct row *table);
extern void capture(struct row *table, unsigned *words);

extern void pins(void *counts, void *tables);
static void check_pins(void)
{
    unsigned counts[12] = { [11] = 2 };
    unsigned char boxes[3][96] = { [2][25] = 1 };
    unsigned tx[2][22] = {{2, 18}, {2, 1}};
    unsigned rx[2][28] = {{2, 2}, {2, 2}};
    void *tables[] = {tx, boxes, rx};
    const struct rg_med_pin *pin[] = {
        &rg_med_ready_pin, &rg_med_stop_pin, &rg_med_rx_pin, &rg_med_reply_pin
    };
    pins(counts, tables);
    for (int i = 0; i < 4; i++) {
        const unsigned *row = i < 2 ? tx[i] : rx[i - 2];
        assert(row[0] == (unsigned)(RG_MED_MBOX | (pin[i]->word << 4)));
        assert(row[1] == pin[i]->length && row[2] == pin[i]->bit);
    }
    puts("Original MBOX2 pin offsets, lengths and bits matched");
}

int main(void)
{
    check_pins();
    struct row table[10];
    struct rg_med_layout layout;
    unsigned words[20];
    unsigned desc[4] = {0, RG_MED_SIZE >> 1, RG_MED_SIZE, 0};
    assert(fread(table, sizeof(table), 1, stdin) == 1);
    assert(!rg_med_layout((const void *)desc, 16, &layout));
    desc[1] = 0;
    for (unsigned i = 0; i < 4096; i++) {
        desc[0] = 0x60000000U + (i << 16);
        int valid = rg_med_layout((const void *)desc, 16, &layout);
        assert(valid == (i <= 4096 - 51));
        if (!valid)
            continue;
        populate(desc[0], table);
        capture(table, words);
        for (int j = 0; j < 10; j++) {
            assert(table[j].id == j && table[j].base == layout.block[j].base);
            assert(table[j].size == layout.block[j].size);
        }
        assert(words[0] == RG_MED_READY && words[1] == RG_MED_WORDS);
        assert(!memcmp(words + 2, layout.ready, sizeof(layout.ready)));
        assert(table[9].base + table[9].size == desc[0] + RG_MED_USED);
    }
    puts("Original kernel: 4046 candidate bases, 10 regions, 18 words matched");
}
"""


class MedABI(unittest.TestCase):
    def test_transport_not_publishable(self):
        from firmware import image
        for marker in (b"rg_med_register_owner", b"MED stop unconfirmed"):
            with self.assertRaisesRegex(ValueError, "unqualified MED-MCU"):
                image.check_kernel(marker)
            with self.assertRaisesRegex(ValueError, "unqualified MED-MCU"):
                ubiprobe.check_kernel(marker, b"ramdisk", policy=[])

    def test_dt(self):
        with tempfile.TemporaryDirectory() as name:
            dtb = Path(name) / "board.dtb"
            dtb.write_bytes(ramcheck.canonical_tree("ppe-forward"))
            node = "/medmcu@15f00000"

            def cells(prop):
                return list(map(int, subprocess.check_output(
                    ["fdtget", "-t", "u", dtb, node, prop], timeout=5).split()))

            self.assertEqual(cells("mbox_count"), [5])
            for prop, width, want in (
                ("send_table", 3, [(11, 2, 18), (13, 2, 1)]),
                ("recv_table", 4, [(12, 2, 2, 0), (14, 2, 2, 0)]),
            ):
                data = cells(prop)
                rows = list(zip(*[iter(data)] * width, strict=True))
                self.assertEqual([row for row in rows if row[1] == 2 or 11 <= row[0] <= 14], want)
            self.assertNotIn(b"reserve_memory_medmcu_desc", dtb.read_bytes())

    def test_descriptor(self):
        with tempfile.TemporaryDirectory() as name:
            exe = Path(name) / "layout"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-I", INC / "linux",
                            "-x", "c", "-", "-o", exe], input=r"""
#include <assert.h>
#include <string.h>
#include "rg500l_med.h"
int main(void)
{
    unsigned char bytes[17] = {0};
    unsigned char *d = bytes + 1;
    struct rg_med_layout layout = {0}, blank = {0};
    for (int i=0; i<=17; ++i) assert(!rg_med_layout(d, i, &layout));
    d[3]=0x60; d[10]=0x33;
    for (int i=0; i<=17; ++i)
        if (i!=16) assert(!rg_med_layout(d, i, &layout));
    for (int i=0; i<16; ++i) {
        if (i==2 || i==3) continue;
        d[i] ^= 1;
        assert(!rg_med_layout(d, 16, &layout));
        d[i] ^= 1;
    }
    d[3]=0x5f; assert(!rg_med_layout(d,16,&layout));
    d[3]=0x6f; d[2]=0xce; assert(!rg_med_layout(d,16,&layout));
    assert(!memcmp(&layout, &blank, sizeof(layout)));
    d[2]=0xcd; assert(rg_med_layout(d,16,&layout));
    assert(layout.ready[0]==0 && layout.ready[17]==1500);
    assert(layout.ready[14]==0x189c0 && layout.ready[15]==layout.block[3].base);
    assert(layout.block[6].size/16==10900 && layout.block[7].size/16==33016);
    assert(layout.block[8].size/8==8400 && layout.block[9].size/8==4200);
}
""", text=True, check=True, timeout=15)
            subprocess.run([exe], check=True, timeout=5)

    @unittest.skipUnless(os.environ.get("RG_AB_BACKUP"), "requires the approved AB256 LK")
    def test_lk(self):
        path = Path(os.environ["RG_AB_BACKUP"]).absolute()
        raw = upgrade.read(path / "mtd25", 2 << 20)
        self.assertEqual(raw, upgrade.read(path / "mtd38", 2 << 20))
        payload = abbackup.segments(raw, abbackup._LK)[0][1]
        self.assertEqual(fullimage.sha(payload), abbackup._LK_SHA)

        def ref(pc, literal):
            return pc + 4 + struct.unpack_from("<I", payload, literal)[0]

        self.assertEqual(ref(0x2f928, 0x2fa14), ref(0x2fa5a, 0x2fb4c))
        self.assertTrue(payload.startswith(b"/medmcu\0", ref(0x2fa42, 0x2fb34)))
        self.assertTrue(payload.startswith(b"reserve_memory_medmcu_desc\0", ref(0x2fa56, 0x2fb48)))
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            d = Path(name)
            (d / "lk").write_bytes(payload)
            (d / "check.S").write_text(LK)
            subprocess.run(["clang", "--target=armv7a-linux-gnueabi", "-fuse-ld=lld",
                            "-nostdlib", "-static", "-Wl,--build-id=none", "check.S", "-o", "check"],
                           cwd=d, timeout=15, check=True)
            buf = subprocess.check_output(["qemu-arm", "./check"], cwd=d, timeout=5)
            self.assertEqual(struct.unpack("<4QI", buf),
                             (0x330000, 0x10000, 0x60000000, 0x6fffffff, 16))

    @unittest.skipUnless(os.environ.get("RG_MED_BOOT"), "requires original 5.15.150 mtd40")
    def test_factory_message(self):
        raw = upgrade.read(Path(os.environ["RG_MED_BOOT"]).absolute(), 32 << 20)
        self.assertEqual(fullimage.sha(raw), BOOT)
        page = struct.unpack_from("<I", raw, 36)[0]
        data = zlib.decompress(raw[page:], 31)
        self.assertEqual(fullimage.sha(data), IMAGE)
        cc, env = ubiprobe.toolchain()
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            d = Path(name)
            (d / "Image").write_bytes(data)
            (d / "ref.S").write_text(ARM64)
            (d / "check.c").write_text(CHECK)
            subprocess.run([cc, "-Os", "-static", "-Wall", "-Werror", "-I", INC / "linux",
                            "ref.S", "check.c", "-o", "check"], env=env, cwd=d, check=True, timeout=25)
            subprocess.run(["qemu-aarch64", "./check"], cwd=d, check=True, timeout=10,
                           input=data[0x10a1260:0x10a13a0])

    @unittest.skipUnless(os.environ.get("RG_MED_BOOT"), "requires original 5.15.150 mtd40")
    def test_factory_ready(self):
        from kernel import mtk
        raw = upgrade.read(Path(os.environ["RG_MED_BOOT"]).absolute(), 32 << 20)
        self.assertEqual(fullimage.sha(raw), BOOT)
        data = zlib.decompress(raw[mtk.u32(raw, 36):], 31)
        self.assertEqual(fullimage.sha(data), IMAGE)
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            d = Path(name)
            (d / "factory").write_bytes(mtk.boot_tree(raw))
            (d / "trial").write_bytes(ramcheck.canonical_tree("ppe-forward"))

            def prop(which, field, kind):
                return subprocess.check_output(["fdtget", "-t", kind, d / which,
                                                "/medmcu@15f00000", field], timeout=5).split()

            for key in ("mbox_count", "reg", "reg-names", "send_table", "recv_table",
                        "interrupts", "interrupt-names", "scp_sramSize", "core_0"):
                kind = "s" if key.endswith("-names") or key == "core_0" else "u"
                self.assertEqual(prop("trial", key, kind), prop("factory", key, kind), key)
            names = prop("factory", "reg-names", "s")
            regs = list(map(int, prop("factory", "reg", "u")))
            for unit, address, size in ((b"base", 0x15ffd000, 256),
                                        (b"set", 0x15ffd100, 4), (b"clr", 0x15ffd10c, 4)):
                index = 4 * names.index(b"mbox2_" + unit)
                self.assertEqual(regs[index:index+4], [0, address, 0, size])
            self.assertEqual(prop("factory", "interrupts", "u")[6:9], [b"0", b"422", b"4"])
            self.assertEqual(prop("factory", "scp_sramSize", "u"), [b"131072"])
            self.assertEqual(data[0xb82035:0xb82042], b"scp_sramSize\0")
            # Preserve the original MOV instructions for IPI registration,
            # SRAM size load and equality branch. Never run the printk,
            # kernel trap, workqueue calls or secure monitor instructions.
            (d/"Image").write_bytes(data)
            (d/"ready.S").write_text(r"""
.text
.global ready
ready:
    stp x19, x20, [sp, #-16]!
    mov x19, x0
    .incbin "Image", 0xc96160, 4
    str w1, [x3]
    .incbin "Image", 0xc96174, 4
    str w1, [x3, #4]
    .incbin "Image", 0x4947ec, 4
    .incbin "Image", 0x494820, 12
    mov w0, #0
    b 1f
    .space 12
    mov w0, #1
1:
    ldp x19, x20, [sp], #16
    ret
.section .note.GNU-stack,"",@progbits
""")
            (d/"check.c").write_text(r"""
#include <assert.h>
#include <stdio.h>
#include "rg500l_med.h"
extern int ready(unsigned *ctx, unsigned unused, unsigned *word, unsigned *ids);
int main(void)
{
    unsigned ctx[128] = {0}, ids[2] = {0};
    unsigned values[] = {0, RG_MED_SRAM-1, RG_MED_SRAM, RG_MED_SRAM+1, RG_MED_SIZE, ~0U};
    ctx[0x174/4] = RG_MED_SRAM;
    for (unsigned n=0; n<sizeof(values)/sizeof(*values); ++n) {
        assert(ready(ctx, 0, &values[n], ids) == (values[n] == RG_MED_SRAM));
        assert(ids[0] == RG_MED_FW_A && ids[1] == RG_MED_FW_B);
    }
    puts("PASS factory ready IPI 9/29 and 128 KiB SRAM comparison");
}
""")
            cc, env = ubiprobe.toolchain()
            subprocess.run([cc, "-static", "-Os", "-Wall", "-Werror", "-I", INC/"linux",
                            "ready.S", "check.c", "-o", "check"], env=env, cwd=d, check=True, timeout=20)
            subprocess.run(["qemu-aarch64", "./check"], cwd=d, check=True, timeout=10)

    @unittest.skipUnless(os.environ.get("RG_MED_BOOT"), "requires original 5.15.150 mtd40")
    def test_factory_dma(self):
        """Run original MDMA/FDMA ring initializers on arrays, without MMIO or a kernel."""
        raw = upgrade.read(Path(os.environ["RG_MED_BOOT"]).absolute(), 32 << 20)
        self.assertEqual(fullimage.sha(raw), BOOT)
        data = zlib.decompress(raw[struct.unpack_from("<I", raw, 36)[0]:], 31)
        self.assertEqual(fullimage.sha(data), IMAGE)
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            d = Path(name)
            (d / "Image").write_bytes(data)
            (d / "dma.S").write_text(r"""
.text
.macro fragment lo, hi
    .incbin "Image", 0x10000+\lo, \hi-\lo
.endm
.global init_dma
init_dma:
    stp x19, x20, [sp, #-32]!
    str x25, [sp, #16]
    mov x9, x2
    mov x7, x3
    mov x8, x0
    // fe_pdma_tx_dma_init: descriptor region 1, all TX descriptors
    fragment 0x883334,0x883344
    fragment 0x883350,0x8833b8
    mov x0, x9
    fragment 0x8833bc,0x8833c0
    fragment 0x8833c4,0x8833f8
    // fe_pdma_rx_dma_init: substitute a vector of synthetic bus
    // addresses for allocation and mapping. Keep the actual field writes.
    mov x0, x8
    fragment 0x88311c,0x88312c
    mov x20, xzr
1:
    fragment 0x8831b8,0x883204
    ldr x0, [x7, x20]
    fragment 0x88325c,0x883270
    b.ne 1b
    mov x0, x9
    fragment 0x883278,0x88327c
    fragment 0x883280,0x8832d4
    // set_fe_pdma_glo_cfg and fdma_init. FE points into a zeroed array.
    mov x0, x9
    fragment 0x483dd0,0x483dd4
    fragment 0x483ddc,0x483dec
    mov x0, x9
    mov x2, x8
    fragment 0x483cd4,0x483cd8
    fragment 0x483ce0,0x483d4c
    ldr x25, [sp, #16]
    ldp x19, x20, [sp], #32
    ret
.section .note.GNU-stack,"",@progbits
""")
            (d/"dma.c").write_text(r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "rg500l_med_dma.h"
struct row { __u64 id, base, virtual, bytes; };
extern void init_dma(struct row *, void *, unsigned *, __u64 *);
static unsigned char reference[RG_MED_SIZE] __attribute__((aligned(32)));
static unsigned char generated[RG_MED_SIZE] __attribute__((aligned(32)));
static __u64 dma[RG_MED_RX_COUNT];
int main(void)
{
    unsigned fe[0x4700/4] = {[0x124/4] = 0x21};
    struct row table[10];
    struct rg_med_layout layout;
    __u64 ctx[32] = {0};
    __u64 desc[] = {0x61000000, RG_MED_SIZE};
    assert(rg_med_layout((void *)desc, sizeof(desc), &layout));
    for (unsigned n=0; n<10; n++)
        table[n] = (struct row){n,layout.block[n].base,
            (uintptr_t)reference + (layout.block[n].base - desc[0]), layout.block[n].size};
    memset(reference, 0x5a, sizeof(reference));
    memset(generated, 0x5a, sizeof(generated));
    for (unsigned n=0; n<RG_MED_RX_COUNT; n++)
        dma[n]=0x48000080ULL+n*2048;
    assert(!rg_med_seed_dma(&layout, generated, RG_MED_SIZE, dma, RG_MED_RX_COUNT-1));
    assert(!rg_med_seed_dma(&layout, generated+1, RG_MED_SIZE, dma, RG_MED_RX_COUNT));
    assert(!rg_med_seed_dma(&layout, generated, RG_MED_SIZE-1, dma, RG_MED_RX_COUNT));
    __u64 saved = dma[4199];
    __u64 bad[] = {0, desc[0]-1, desc[0]+RG_MED_SIZE-1, 0xfffffff0, 0x100000000ULL, ~0ULL};
    for (unsigned i=0; i<sizeof(bad)/sizeof(*bad); i++) {
        dma[4199]=bad[i];
        assert(!rg_med_seed_dma(&layout, generated, RG_MED_SIZE, dma, RG_MED_RX_COUNT));
        assert(!memcmp(reference, generated, sizeof(reference)));
    }
    dma[4199]=saved;
    init_dma(table,ctx,fe,dma);
    assert(rg_med_seed_dma(&layout, generated, sizeof(generated), dma, RG_MED_RX_COUNT));
    assert(!memcmp(reference, generated, sizeof(reference)));
    struct rg_med_dma_state state={
        fe[0x4000/4],fe[0x4004/4],fe[0x4100/4],fe[0x4104/4],fe[0x4500/4],
        fe[0x4504/4],fe[0x4204/4],fe[0x4604/4],fe[0x124/4]
    };
    assert(rg_med_dma_matches(&layout,&state));
    assert(fe[0x4008/4]==0 && fe[0x4108/4]==4199 && fe[0x4508/4]==state.nfd-1);
    assert(fe[0x4208/4]==65536 && fe[0x4250/4]==65536 && fe[0x4228/4]==65536);
    assert(fe[0x4628/4]==0x80000000 && fe[0x124/4]==0x1ac81025);
    printf("PASS original FE rings: TX=%u RX=%u FDMA=%u, 9 fields and all descriptor bytes matched\n",
           state.ntx, state.nrx, state.nfd);
}
""")
            cc, env = ubiprobe.toolchain()
            subprocess.run([cc, "-static", "-Os", "-Wall", "-Werror", "-I", INC/"linux",
                            "dma.S", "dma.c", "-o", "check"], env=env, cwd=d, check=True, timeout=25)
            subprocess.run(["qemu-aarch64", "./check"], cwd=d, check=True, timeout=10)

    def test_ports_no_address_disclosure(self):
        script = (TOP / "firmware/files/usr/sbin/rg-ports").read_text()
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            script = script.replace("/sys/", f"{root}/sys/").replace("/proc/", f"{root}/proc/")
            script = "ubus() { return 1; }\njsonfilter() { return 1; }\npidof() { return 1; }\n" + script
            dt = root / "sys/firmware/devicetree/base"
            node = dt / "medmcu@15f00000"
            desc = node / "reserve_memory_medmcu_desc"
            mem = dt / "reserved-memory"
            block = mem / "mblock-24-lk_medmcu_reserved_desc"

            def check(expected):
                data = subprocess.check_output(["sh", "-c", script], text=True, timeout=10)
                rows = [line for line in data.splitlines() if line.startswith("MEDMCU ")]
                self.assertEqual(rows, [f"MEDMCU descriptor={expected} mailbox=unverified forwarding=unverified"])

            node.mkdir(parents=True)
            (node / "compatible").write_bytes(b"mediatek,medmcu\0")
            (node / "status").write_bytes(b"okay\0")
            check("absent")
            raw = struct.pack("<QII", 0x61ab0000, 0x330000, 0)
            for bad in (raw[:-1], raw + b"\0", bytes(16), raw[::-1],
                        struct.pack("<QII", 0x6fce0000, 0x330000, 0)):
                desc.write_bytes(bad)
                check("invalid")
            desc.write_bytes(raw)
            check("unverified")
            block.mkdir(parents=True)
            (mem / "ranges").touch()
            for attr in ("#address-cells", "#size-cells"):
                (mem / attr).write_bytes(struct.pack(">I", 2))
            (block / "no-map").touch()
            (block / "reg").write_bytes(struct.pack(">QQ", 0x61ab0000, 0x330000))
            check("matched")
            (block / "reusable").touch()
            check("conflict")
            (block / "reusable").unlink()
            (block / "reg").write_bytes(struct.pack(">QQ", 0x61ab0000, 0x40000))
            check("conflict")
            self.assertEqual(desc.read_bytes(), raw)
