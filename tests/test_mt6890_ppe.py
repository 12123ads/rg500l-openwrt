"""MT6890 hardware word layout and isolated OpenWrt trial selection."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import TOP, WORK, ubiprobe


class HardwareNAT(unittest.TestCase):
    def run_c(self, code):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            exe = Path(tmp) / "foe"
            inc = TOP / "kernel/src/drivers/net/ethernet/mediatek"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-I", inc,
                            "-x", "c", "-", "-o", exe], input=code, text=True,
                           env=dict(os.environ, TMPDIR=tmp), check=True)
            subprocess.run([exe], cwd=tmp, check=True)

    def test_per_flow_hardware_gate(self):
        src = (TOP / "kernel/src/drivers/net/ethernet/mediatek/mt6890_ppe.c").read_text()
        types = src[src.index("struct rg_slot {"):src.index("struct rg_ppe {")]
        gate = src[src.index("static bool rg_ready("):src.index("/* nft ingress")]
        self.run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
#define HZ 1000
#define GENMASK_ULL(h, l) ((1ULL << ((h) + 1)) - (1ULL << (l)))
#define time_before(a, b) ((long)((a)-(b)) < 0)
static unsigned long jiffies;
@TYPES@
struct rg_ppe { struct rg_slot slots[2]; struct rg_path path[2]; u64 mib[2]; };
static bool rg_packets(struct rg_ppe *p, u16 i, u64 *n) {
    *n = p->mib[i];
    return true;
}
@GATE@
int main(void) {
    struct rg_ppe p = {0};
    p.slots[0].owner = (void *)1;
    p.slots[1].owner = (void *)2;
    p.mib[0] = (1ULL << 40) - 1;
    assert(rg_ready(&p, 0, 0));
    rg_sent(&p, 0, 0);
    p.mib[0] = 0;
    p.slots[0].translated++;
    jiffies = 249;
    assert(!rg_ready(&p, 0, 0) && !rg_ready(&p, 0, 1));
    jiffies++;
    assert(rg_ready(&p, 0, 1));
    assert(p.slots[0].online && !p.slots[1].online);
    rg_sent(&p, 0, 1);
    assert(!rg_ready(&p, 0, 1) && rg_ready(&p, 0, 0));
    rg_sent(&p, 0, 0);
    p.mib[1]++;
    p.slots[0].translated++;
    jiffies += 250;
    assert(!rg_ready(&p, 0, 1) && p.path[0].failed);
    assert(!rg_ready(&p, 0, 0));
    for (int n = 0; n < 3; n++) {
        struct rg_ppe d = {0};
        d.slots[0].owner = (void *)1;
        d.mib[0] = 41;
        assert(rg_ready(&d, 1, 0));
        rg_sent(&d, 1, 0);
        d.mib[0] += n;
        jiffies += 250;
        assert(rg_ready(&d, 1, 0) == (n == 1));
    }
}
""".replace("@TYPES@", types).replace("@GATE@", gate))

    def test_retired_key_covers_other_ways(self):
        src = (TOP / "kernel/src/drivers/net/ethernet/mediatek/mt6890_ppe.c").read_text()
        slot = src[src.index("struct rg_slot {"):src.index("struct rg_path {")]
        bind = src[src.index("static int rg_bind("):src.index("void mt6890_ppe_forget(")]
        self.run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <limits.h>
#include <stdint.h>
#include <string.h>
#include "mt6890_foe.h"
typedef uint8_t u8;
typedef uint64_t u64;
static unsigned long jiffies;
#define time_after_eq(a,b) ((long)((a)-(b)) >= 0)
struct flow_offload_tuple { int iifidx; unsigned int l4proto; struct rg_tuple key; };
@SLOT@
struct rg_ppe {
    struct rg_slot slots[RG_FOE_COUNT];
    struct rg_foe table[RG_FOE_COUNT];
    u64 collisions;
};
struct mtk_eth { struct rg_ppe *rg_ppe; };
static struct rg_tuple rg_key(const struct flow_offload_tuple *t) { return t->key; }
static void rg_publish(struct mtk_eth *eth, struct rg_foe *dst, struct rg_foe e) {
    assert(eth);
    *dst = e;
}
@BIND@
int main(void)
{
    static struct rg_ppe p;
    struct mtk_eth eth = {&p};
    struct flow_offload_tuple flow = { 3, 17, {0xc0000202, 0xc6336402, (40100u<<16)|54321} };
    struct flow_offload_tuple peer = flow;
    const u8 mac[6] = {2,0,0,0,0,1};
    int bucket = rg_hash(flow.key);
    peer.key.ports = (7332u<<16)|54321;
    assert((int)rg_hash(peer.key) == bucket && !rg_same(flow.key, peer.key));
    for (int way=0; way<RG_FOE_WAYS; way++) {
        int i=bucket+way;
        memset(&p,0,sizeof(p));
        p.table[i].orig = flow.key;
        p.slots[i].submitted = 1;
        /* The expiration itself can wrap to zero. */
        p.slots[i].reuse_after = 0;
        jiffies=ULONG_MAX;
        assert(rg_bind(&eth,&flow,&peer,0,mac,mac) < 0);
        int other=rg_bind(&eth,&peer,&flow,0,mac,mac);
        assert(other >= bucket && other < bucket+RG_FOE_WAYS && other != i);
        assert(rg_bind(&eth,&flow,&peer,0,mac,mac) < 0);
        jiffies=0;
        int current=rg_bind(&eth,&flow,&peer,0,mac,mac);
        assert(current >= bucket && current != other);
        assert(rg_bind(&eth,&flow,&peer,0,mac,mac) == current);
    }
}
""".replace("@SLOT@", slot).replace("@BIND@", bind))

    def test_return_descriptor(self):
        self.run_c(r"""
#include <assert.h>
#include "mt6890_foe.h"

int main(void)
{
    /* Synthetic RXD4 values. The old trial did not capture descriptors. */
    for (unsigned int i = 0; i < RG_FOE_COUNT; i++) {
        unsigned int reason = i % 32, port = (i / 32) % 16;
        unsigned int raw = 0xdf800000U | (port << 19) | (reason << 14) |
                           ((i & 0x4000) << 15) | (i & 0x3fff);
        assert(rg_index(raw) == i);
        assert(rg_reason(raw) == reason);
        assert(rg_source(raw) == port);
    }
    return 0;
}
""")

    def test_bridge_ingress(self):
        # Exercise the driver predicate with the same route and changing L2
        # metadata. Device lookups are stand-ins for an RCU ingress callback.
        driver = TOP / "kernel/src/drivers/net/ethernet/mediatek/mt6890_ppe.c"
        source = driver.read_text()
        start = source.index("static bool rg_ingress_ok(")
        gate = source[start:source.index("\n}", start) + 2]
        self.run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <string.h>
#include <linux/if_packet.h>
#define FLOW_OFFLOAD_DIR_ORIGINAL 0
#define IS_REACHABLE(x) 1
#define eth_hdr(skb) (&(skb)->frame)
#define ether_addr_equal(a, b) (!memcmp((a), (b), 6))
#define netif_is_bridge_port(d) ((d)->port)
#define netdev_master_upper_dev_get_rcu(d) ((d)->master)
#define netif_is_bridge_master(d) ((d)->bridge)
#define netif_running(d) ((d)->up)
#define br_vlan_enabled(d) ((d)->vlan)
#define br_port_flag_is_set(d, flag) ((d)->locked)
#define rcu_dereference(p) (p)
struct net_device {
    struct net_device *master;
    const char *dev_addr;
    bool port, bridge, up, vlan, locked;
};
struct mac_pair { const char *h_source, *h_dest; };
struct flow_offload_tuple { struct mac_pair out; bool bridge_path; };
struct sk_buff { struct mac_pair frame; struct net_device *dev; int pkt_type; };
struct nf_br_utils { bool (*fdb_valid_dst)(struct net_device *, const char *, int); };
static const struct nf_br_utils *nf_br_utils_hook;
static struct net_device *peer_port;
static bool fdb_ok(struct net_device *dev, const char *mac, int vid)
{
    return dev == peer_port && ether_addr_equal(mac, "client") && !vid;
}
@GATE@
int main(void)
{
    struct net_device br = { .dev_addr = "bridge", .bridge = true, .up = true };
    struct net_device lan = { .port = true, .master = &br };
    struct flow_offload_tuple down = { { "bridge", "client" }, true };
    struct sk_buff skb = { { "client", "bridge" }, &lan, PACKET_OTHERHOST };
    const struct nf_br_utils utils = { fdb_ok };
#define UP() rg_ingress_ok(&skb, 0, &down)
    assert(!UP());
    nf_br_utils_hook = &utils;
    assert(!UP());
    peer_port = &lan;
    assert(UP() && !rg_ingress_ok(&skb, 1, &down));
#define DENY(field, bad, good) do { field = bad; assert(!UP()); field = good; } while (0)
    DENY(skb.frame.h_dest, "others", "bridge");
    DENY(skb.frame.h_source, "others", "client");
    DENY(down.bridge_path, false, true);
    DENY(lan.port, false, true);
    DENY(lan.master, NULL, &br);
    DENY(lan.locked, true, false);
    DENY(br.dev_addr, "stale!", "bridge");
    DENY(br.bridge, false, true);
    DENY(br.up, false, true);
    DENY(br.vlan, true, false);
    DENY(skb.pkt_type, PACKET_MULTICAST, PACKET_OTHERHOST);
    DENY(skb.pkt_type, PACKET_BROADCAST, PACKET_OTHERHOST);
    skb.pkt_type = PACKET_HOST;
    assert(UP() && rg_ingress_ok(&skb, 1, &down));
    return 0;
}
""".replace("@GATE@", gate))

    def test_foe(self):
        # Fixed vectors use the original module's get_hash_ipv4 and the
        # independent raw word offsets in ppe_fill_L2_info/foe_format_create.
        code = r"""
#include <assert.h>
#include <string.h>
#include "mt6890_foe.h"

int main(void)
{
    const unsigned char lan[] = {0x02, 0x11, 0x22, 0x33, 0x44, 0x55};
    const unsigned char host[] = {0x8a, 0xbb, 0xcc, 0xdd, 0xee, 0xff};
    struct rg_tuple up = {0xc0a84e02, 0xc6336409, 0xc35001bb};
    struct rg_tuple down = {0xc6336409, 0x0a400102, 0x01bb9c40};
    struct rg_foe foe;
    unsigned int words[24];

    unsigned int reset[] = {0x20d, 0xe, 0x2f000, 0, 0, 0, 0x20710000, 0x20710000};
#define IDLE() rg_idle_reset(reset[0], reset[1], reset[2], reset[3], reset[4], reset[5], reset[6], reset[7])
    assert(IDLE());
    for (int i = 0; i < 8; i++) {
        unsigned int old = reset[i];
        reset[i] ^= i == 0 ? 0x80000000U : 1;
        assert(!IDLE());
        reset[i] = old;
    }
#undef IDLE
    assert(rg_hash(up) == 32732 && rg_hash(down) == 29844);
    assert(rg_index(0x20000000 | (0x16 << 14) | (5 << 19) | 0x3fdc) == 32732);
    assert(rg_index(0x1fffC123) == 0x123 && rg_index(0xffffffff) == 32767);

    assert(rg_encode(&foe, up, down, 6, 0, lan, host));
    memcpy(words, &foe, sizeof(words));
    assert(words[0] == 0x21400000 && words[4] == 0x400);
    assert(words[1] == up.src && words[2] == up.dst && words[3] == up.ports);
    assert(words[5] == 0x0a400102 && words[6] == 0xc6336409 && words[7] == 0x9c4001bb);
    assert(words[11] == 0x08000000 && words[12] == 0x02112233);
    assert(words[13] == 0x44550000 && words[14] == 0x8abbccdd && words[15] == 0xeeff0000);
    assert(words[16] == 0 && words[23] == 0);
    assert(rg_encode(&foe, down, up, 17, 1, host, lan));
    assert(foe.ib1 == 0x61400000 && foe.ib2 == 0x40420);
    assert(foe.translated.src == 0xc6336409 && foe.translated.dst == 0xc0a84e02);
    assert(foe.translated.ports == 0x01bbc350 && foe.dmac_hi == 0x8abbccdd);
    assert(rg_encode(&foe, down, up, 6, 2, host, lan));
    assert(foe.ib2 == 0x80440);
    assert(!rg_encode(&foe, down, up, 6, 10, host, lan));
    assert(!rg_encode(&foe, up, down, 47, 0, lan, host));
    return 0;
}
"""
        self.run_c(code)

    def test_trial_rejected_for_resident(self):
        with patch.object(ubiprobe.image, "check_kernel"), self.assertRaisesRegex(
                ValueError, "RAM-only PPE"):
            ubiprobe.check_kernel(b"Linux\0mt6890_ppe_xmit\0", b"ramdisk", policy=[])

    def test_radio_trial_forbidden_on_nand(self):
        with patch.object(ubiprobe.image, "check_kernel"), self.assertRaisesRegex(
                ValueError, "RAM-only MD thermal"):
            ubiprobe.check_kernel(b"rg500l,radio-thermal-lab", b"rd", policy=[])

    def test_board_switch(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            root = Path(tmp)
            for name in ("kernel", "firmware"):
                shutil.copytree(TOP / name, root / name)
            tree = root / "work/firmware/openwrt"
            platform = tree / "target/linux/mediatek"
            (platform / "image").mkdir(parents=True)
            (platform / "Makefile").write_text("SUBTARGETS:=filogic other\n$(eval $(call BuildTarget))\n")
            defaults = tree / "files/etc/uci-defaults/99-rg500l-ppe"
            modes = ((True, True, False, False), (True, False, True, False),
                     (True, False, False, False), (False, False, False, True),
                     (False, False, False, False))
            for trial, probe, radio, restart in modes:
                env = dict(os.environ, RG_TRIAL_PPE=str(int(trial)), PYTHONDONTWRITEBYTECODE="1")
                env["RG_TRIAL_PPE_PROBE"] = str(int(probe))
                env["RG_TRIAL_RADIO_THERMAL"] = str(int(radio))
                env["RG_TRIAL_RESTART"] = str(int(restart))
                subprocess.run(["bash", "firmware/board.sh"], cwd=root, env=env, check=True)
                board = platform / "mt6890"
                make = board / "files/drivers/misc/mediatek/eccci/Makefile"
                self.assertEqual(make.read_text().count("rg500l_radio.o"), int(radio))
                dtb = subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb",
                                               board / "dts/rg500l.dts"])
                self.assertEqual(b"rg500l,radio-thermal-lab" in dtb, radio)
                self.assertEqual(b"rg500l,ppe-learn-lab" in dtb, probe)
                self.assertEqual(b"rg500l,ppe-forward-lab" in dtb, trial and not (probe or radio))
                self.assertEqual(b"rg500l,normal-restart-lab" in dtb, restart)
                self.assertEqual((board / "patches-6.18/987-rg500l-restart.patch").exists(), restart)
                self.assertEqual(defaults.exists(), trial and not probe)
                if trial and not probe:
                    subprocess.run(["sh", "-n", defaults], check=True)
                elif not trial:
                    self.assertEqual((platform / "mt6890/ppe-api.diff").read_bytes(),
                                     (root / "firmware/target/ppe-api.diff").read_bytes())

            mixed = dict(env, RG_TRIAL_PPE="1", RG_TRIAL_RESTART="1")
            rejected = subprocess.run(["bash", "firmware/board.sh"], cwd=root, env=mixed, capture_output=True)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn(b"separate RAM build", rejected.stderr)
            env["RG_TRIAL_PPE_PROBE"] = "1"
            rejected = subprocess.run(["bash", "firmware/board.sh"], cwd=root, env=env, capture_output=True)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn(b"PPE probe needs", rejected.stderr)

    def test_fixed_learning_probe(self):
        self.run_c(r"""
#include <assert.h>
#include "mt6890_probe.h"
static unsigned int sum(const __u8 *p, int len) {
    unsigned int value = 0;
    for (int i=0; i<len; i+=2) value += p[i]*256 + p[i+1];
    return value;
}
static unsigned int fold(unsigned int value) {
    while (value >> 16) value = (value & 65535) + (value >> 16);
    return value;
}
static unsigned int word(const __u8 *p) {
    return ((__u32)p[0]<<24) | (p[1]<<16) | (p[2]<<8) | p[3];
}
int main(void) {
    const __u8 *ip = rg_probe_frame+14;
    struct rg_foe hw = {.ib1=0x50012345, .ib2=0x33445566, .orig=rg_probe_key};
    struct rg_scan scan = {0};
    assert(sizeof(rg_probe_frame)==66 && sizeof(hw)==96);
    __u8 tagged[70];
    __builtin_memcpy(tagged, rg_probe_frame, 12);
    __builtin_memcpy(tagged+12, "\x81\x00\x00\x07", 4);
    __builtin_memcpy(tagged+16, rg_probe_frame+12, 54);
    assert(rg_probe_matches(rg_probe_frame, 0, rg_probe_frame, 66));
    assert(rg_probe_matches(rg_probe_frame, 1, tagged, 70));
    assert(!rg_probe_matches(rg_probe_frame, 1, rg_probe_frame, 66));
    assert(!rg_probe_matches(rg_probe_frame, 0, tagged, 70));
    assert(!rg_probe_matches(rg_probe_frame, 1, tagged, 69));
    assert(!rg_probe_matches(rg_probe_frame, 1, tagged, 71));
    for (unsigned int i=0; i<sizeof(tagged); i++) {
        tagged[i] ^= 1;
        assert(!rg_probe_matches(rg_probe_frame, 1, tagged, sizeof(tagged)));
        tagged[i] ^= 1;
    }
    assert(ip[3]==52 && ip[9]==17 && ip[25]==32);
    assert(fold(sum(ip,20))==65535);
    assert(fold(sum(ip+12,8)+17+32+sum(ip+20,32))==65535);
    assert(word(ip+12)==rg_probe_key.src && word(ip+16)==rg_probe_key.dst);
    assert(word(ip+20)==rg_probe_key.ports);
    for (int i=25;i<=30;i++) {
        hw.ib1 ^= 1U<<i;
        rg_inspect(&scan,0,&hw);
        hw.ib1 ^= 1U<<i;
    }
    for (int i=0;i<32;i++) {
        hw.orig.ports ^= 1U<<i;
        rg_inspect(&scan,0,&hw);
        hw.orig.ports ^= 1U<<i;
    }
    assert(!scan.matches);
    rg_inspect(&scan,32767,&hw);
    assert(scan.matches==1 && scan.slot==32767 && scan.ib2==hw.ib2 && scan.ib1==hw.ib1);
    rg_inspect(&scan,0,&hw);
    assert(scan.matches==2);
    unsigned miss = (5U << 19) | (13U << 14);
    unsigned hit = (1U << 29) | (5U << 19) | (22U << 14) | (18658 & 0x3fff);
    assert(!rg_can_translate(&scan, miss));
    scan = (struct rg_scan){0};
    rg_inspect(&scan, 18658, &hw);
    assert(rg_can_translate(&scan, miss) && !rg_can_translate(&scan, hit));
    assert(!rg_can_translate(&scan, (1U << 19) | (13U << 14)));
    ++scan.occupied;
    assert(!rg_can_translate(&scan, miss));
    assert(rg_probe_entry(&hw) && rg_same(hw.orig, rg_probe_key));
    assert(hw.ib2 == 0x400 && rg_bind_word(hw.ib1, 0xffffffff) == 0xe1403fff);
    ip = rg_probe_result + 14;
    assert(fold(sum(ip,20)) == 65535 && fold(sum(ip+12,8)+17+32+sum(ip+20,32)) == 65535);
    assert(word(ip+12) == hw.translated.src && word(ip+16) == hw.translated.dst);
    assert(word(ip+20) == hw.translated.ports && ip[8]+1 == rg_probe_frame[22]);
    assert(rg_probe_hit(18658,hit,0,rg_probe_result,66));
    assert(!rg_probe_hit(18658,miss,0,rg_probe_result,66));
    assert(!rg_probe_hit(18659,hit,0,rg_probe_result,66));
    assert(!rg_probe_hit(18658,hit,0,rg_probe_frame,66));
    assert(!rg_probe_hit(18658,hit,0,rg_probe_result,65));
    for (unsigned i=0; i<66; i++) {
        __u8 frame[66];
        __builtin_memcpy(frame,rg_probe_result,66);
        frame[i] ^= 1;
        assert(!rg_probe_hit(18658,hit,0,frame,66));
    }
    unsigned first = rg_hash(rg_probe_key);
    assert(first == 18656 && first % RG_FOE_WAYS == 0);
    hit = (1U<<29) | (5U<<19) | (22U<<14) | (first & 0x3fff);
    assert(!rg_probe_hit(first,hit,1,tagged,sizeof(tagged)));
    __builtin_memcpy(tagged+16, rg_probe_result+12, 54);
    assert(rg_probe_hit(first,hit,1,tagged,sizeof(tagged)));
    assert(!rg_probe_hit(first,0x202b48e3U,1,tagged,sizeof(tagged)));
    assert(!rg_probe_hit(first,0x202b48e0U,1,tagged,sizeof(tagged)));
    assert(!rg_probe_hit(first,hit+1,1,tagged,sizeof(tagged)));
    assert(!rg_probe_hit(first,hit^(4U<<19),1,tagged,sizeof(tagged)));
    for (unsigned int i=0; i<sizeof(tagged); i++) {
        tagged[i] ^= 1;
        assert(!rg_probe_hit(first,hit,1,tagged,sizeof(tagged)));
        tagged[i] ^= 1;
    }
}
""")
