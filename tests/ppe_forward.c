/* Host fixture for the real nft submission, sysfs, return and teardown paths.
 * The QDMA queue and the serialized MIB window are hardware boundaries.
 */
#define _DEFAULT_SOURCE
#include <arpa/inet.h>
#include <assert.h>
#include <errno.h>
#include <linux/if_packet.h>
#include <linux/ipv6.h>
#include <netinet/ip.h>
#include <netinet/tcp.h>
#include <netinet/udp.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "mt6890_probe.h"

#pragma GCC diagnostic ignored "-Wunused-parameter"
typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef uintptr_t dma_addr_t;
#define __iomem
#define BIT(n) (1U << (n))
#define READ_ONCE(n) (n)
#define WRITE_ONCE(n,v) ((n) = (v))
#define HZ 1000
#define time_after_eq(a,b) ((long)((a) - (b)) >= 0)
#define time_before(a,b) ((long)((a) - (b)) < 0)
#define GENMASK_ULL(h,l) ((1ULL << ((h)+1)) - (1ULL << (l)))
#define test_bit(n,p) (!!(*(p) & BIT(n)))
#define NF_FLOW_SNAT 0
#define NF_FLOW_DNAT 1
#define NF_FLOW_TEARDOWN 2
#define NF_FLOW_CLOSING 3
#define NF_FLOW_OFFLOAD_ROUTE 0
#define FLOW_OFFLOAD_DIR_ORIGINAL 0
#define FLOW_OFFLOAD_XMIT_NEIGH 1
#define FLOW_OFFLOAD_XMIT_DIRECT 2
#define MTK_RESETTING 0
#define MTK_PPE_CPU_REASON_HIT_BIND_FORCE_CPU 22
#define MTK_PPE_CPU_REASON_UN_HIT 13
#define MTK_FOE_IB2_DEST_PORT (7U << 5)
#define CHECKSUM_PARTIAL 3
#define IS_ENABLED(x) 1
#define VLAN_HLEN 4
#define VLAN_ETH_HLEN (ETH_HLEN + VLAN_HLEN)
#define pr_info_once(...) ((void)0)
#define dma_wmb() ((void)0)
#define rcu_read_lock() ((void)0)
#define rcu_read_unlock() ((void)0)
#define rcu_access_pointer(v) (v)
#define spin_lock(p) assert((*(p))++ == 0)
#define spin_unlock(p) assert(--(*(p)) == 0)
#define spin_lock_bh(p) spin_lock(p)
#define spin_unlock_bh(p) spin_unlock(p)

struct flow_offload_tuple {
    int iifidx, ifidx, l3proto, l4proto, xmit_type, bridge_path, encap_num, in_vlan_ingress, bridge_vlan;
    struct in_addr src_v4, dst_v4;
    struct in6_addr src_v6, dst_v6;
    u16 src_port, dst_port;
    struct { int ifidx, hw_ifidx; u8 h_dest[6], h_source[6]; } out;
};
struct flow_offload {
    struct { struct flow_offload_tuple tuple; } tuplehash[2];
    unsigned int type, flags, priority;
    unsigned int ct;
};
@TYPES@
struct net_device { unsigned int mtu; };
struct net { int ns; };
static struct net init_net;
static struct net_device lan = {1500}, wan = {1500};
struct mtk_eth { struct rg_ppe *rg_ppe; int page_lock, state, prog; };
struct mtk_mac { struct mtk_eth *hw; unsigned int id; };
struct device { struct mtk_eth *eth; };
struct device_attribute { int attr; };
static struct rg_ppe p;
static struct mtk_eth eth = { .rg_ppe = &p };
static struct mtk_mac mac = { .hw = &eth };
struct sk_buff {
    u8 *data, *head, *mac, *network;
    unsigned int len, protocol, pkt_type, mark, priority, ip_summed;
    struct net_device *dev;
    bool rg_ppe_accounted, allocated, gso;
};

#define nf_ct_net(ct) (&init_net)
#define dev_net(dev) (&init_net)
#define net_eq(a,b) ((a) == (b))
#define dev_get_drvdata(d) ((d)->eth)
#define sysfs_emit(buf,...) sprintf(buf,__VA_ARGS__)
#define is_valid_ether_addr(a) (!((a)[0] & 1))
static bool netif_running(struct net_device *d) { return d == &lan || d == &wan; }
static bool mt6890_ccmni_rawip(struct net_device *d) { return d == &wan; }
#define netif_carrier_ok(d) netif_running(d)
#define skb_is_nonlinear(s) false
#define skb_is_gso(s) ((s)->gso)
#define skb_vlan_tag_present(s) false
#define skb_headroom(s) ((size_t)((s)->data - (s)->head))
#define skb_headlen(s) ((s)->len)
#define skb_mac_header(s) ((s)->mac)
#define skb_network_offset(s) ((s)->network - (s)->data)
#define skb_reset_mac_header(s) ((s)->mac = (s)->data)
#define skb_reset_network_header(s) ((s)->network = (s)->data)
#define skb_set_transport_header(s,n) ((void)0)
#define eth_hdr(s) ((struct ethhdr *)(s)->mac)
#define ip_hdr(s) ((struct iphdr *)(s)->network)
#define ip_is_fragment(ip) (ntohs((ip)->frag_off) & 0x3fff)
#define skb_pull(s,n) ((s)->len -= (n), (s)->data += (n))
#define skb_push(s,n) ((s)->len += (n), (s)->data -= (n))
#define skb_header_cloned(s) false
#define skb_shared(s) false
#define GFP_ATOMIC 0
#define ipv6_hdr(s) ((struct ipv6hdr *)(s)->network)
static u8 ipv6_get_dsfield(const struct ipv6hdr *ip)
{
    const u8 *octets = (const u8 *)ip;
    return (octets[0] << 4) | (octets[1] >> 4);
}
#define eth_skb_pkt_type(s,d) ((void)0)
#define rg_ingress_ok(s,d,t) ((s)->pkt_type == PACKET_HOST)

static struct net_device *dev_get_by_index_rcu(struct net *net, int idx)
{
    return idx == 1 ? &lan : idx == 2 ? &wan : NULL;
}
static struct mtk_mac *mt6890_ppe_mac(struct net_device *d) { return d == &lan ? &mac : NULL; }
static u32 get_unaligned_be32(const void *data) { u32 n; memcpy(&n, data, 4); return ntohl(n); }
static int kstrtobool(const char *buf, bool *v)
{
    if (strcmp(buf, "0") && strcmp(buf, "1"))
        return -EINVAL;
    *v = *buf == '1';
    return 0;
}
static unsigned long jiffies;
static u64 mib[RG_FOE_COUNT];
static unsigned int queued, delivered, reinjected, dropped, published;
static bool rg_packets(struct rg_ppe *ppe, u16 index, u64 *n) { *n = mib[index]; return true; }
static void rg_publish(struct mtk_eth *hw, struct rg_foe *dst, struct rg_foe row)
{
    assert(hw->page_lock);
    *dst = row;
    published++;
}
static void rg_cache_clear(struct rg_ppe *ppe) { assert(eth.page_lock); }
static struct sk_buff *skb_copy_expand(struct sk_buff *skb, int room, int tail, int gfp)
{
    struct sk_buff *out = malloc(sizeof(*out) + room + skb->len);
    assert(out && !tail);
    *out = *skb;
    out->head = (u8 *)(out + 1);
    out->data = out->network = out->head + room;
    out->mac = out->data - ETH_HLEN;
    memcpy(out->mac, skb->data - ETH_HLEN, ETH_HLEN + skb->len);
    out->allocated = true;
    return out;
}
static void consume_skb(struct sk_buff *skb) { if (skb->allocated) free(skb); }
#define kfree_skb(skb) consume_skb(skb)
static bool qdma_available = true;
static u8 submitted_frame[ETH_FRAME_LEN + VLAN_HLEN];
static unsigned int submitted_len;
static bool mt6890_ppe_queue(struct net_device *dev, struct sk_buff *skb)
{
    assert(eth.page_lock && dev == &lan);
    if (!qdma_available)
        return false;
    submitted_len = skb->len + ETH_HLEN;
    assert(submitted_len <= sizeof(submitted_frame));
    memcpy(submitted_frame, skb->data - ETH_HLEN, submitted_len);
    assert(!memcmp(submitted_frame + 2 * ETH_ALEN, rg_probe_tag, VLAN_HLEN));
    queued++;
    consume_skb(skb);
    return true;
}
static u8 delivered6[ETH_DATA_LEN];
static unsigned int delivered6_len;
static void dev_queue_xmit(struct sk_buff *skb)
{
    assert(!eth.page_lock && skb->dev == &wan);
    if (skb->protocol == htons(ETH_P_IPV6)) {
        assert(skb->len <= sizeof(delivered6));
        memcpy(delivered6, skb->data, skb->len);
        delivered6_len = skb->len;
    } else {
        assert(skb->len == sizeof(rg_probe_result) - ETH_HLEN);
        assert(!memcmp(skb->data, rg_probe_result + ETH_HLEN, skb->len));
    }
    delivered++;
}
static void netif_receive_skb(struct sk_buff *skb) { reinjected++; }
static void dev_kfree_skb_any(struct sk_buff *skb) { dropped++; }

enum flow_offload_tuple_dir { ORIGINAL, REPLY };
struct nf_flowtable { unsigned int flags; };
struct nf_flowtable_ctx { unsigned int offset; };
#define NF_FLOWTABLE_COUNTER 1
#define nf_flowtable_hw_offload(t) true
static unsigned int charged[2];
static void nf_ct_acct_update(unsigned int ct, int dir, unsigned int len) { charged[dir] += len; }

@FUNCTIONS@

/* Both directions use the same global addresses before and after PPE routing. */
static struct sk_buff input6(const struct flow_offload *f, int dir, u8 *storage)
{
    const struct flow_offload_tuple *t = &f->tuplehash[dir].tuple;
    u8 *frame = storage + 6; /* room for an in-place tag, aligned IP header */
    struct ethhdr *ethhdr = (void *)frame;
    struct ipv6hdr *ip = (void *)(frame + ETH_HLEN);
    u8 *l4 = (u8 *)(ip + 1);
    unsigned int bytes = 24;

    memset(frame, 0, ETH_HLEN + sizeof(*ip) + bytes);
    memcpy(ethhdr->h_dest, rg_probe_frame, 2 * ETH_ALEN);
    ethhdr->h_proto = htons(ETH_P_IPV6);
    ip->version = 6;
    ip->flow_lbl[1] = 0xab;
    ip->flow_lbl[2] = 0x32;
    ip->payload_len = htons(bytes);
    ip->nexthdr = t->l4proto;
    ip->hop_limit = 61 + dir;
    ip->saddr = t->src_v6;
    ip->daddr = t->dst_v6;
    if (ip->nexthdr == IPPROTO_TCP) {
        struct tcphdr *tcp = (void *)l4;
        tcp->source = t->src_port;
        tcp->dest = t->dst_port;
        tcp->ack = 1;
        tcp->doff = 5;
    } else {
        struct udphdr *udp = (void *)l4;
        udp->source = t->src_port;
        udp->dest = t->dst_port;
        udp->len = htons(bytes);
        udp->check = htons(0x53ce);
    }
    memcpy(l4 + bytes - 4, "PPE6", 4);
    return (struct sk_buff) {
        .head = storage, .mac = frame, .data = (u8 *)ip, .network = (u8 *)ip,
        .len = sizeof(*ip) + bytes, .protocol = ethhdr->h_proto,
        .pkt_type = PACKET_HOST, .dev = dir ? &wan : &lan,
    };
}

static u32 descriptor6(int slot, int reason)
{
    return (5U << 19) | ((u32)reason << 14) | ((u32)(slot & 0x4000) << 15) | (slot & 0x3fff);
}

static void route6(struct flow_offload *f, int proto)
{
    struct nf_flowtable table = { NF_FLOWTABLE_COUNTER };
    struct nf_flowtable_ctx ctx = {};
    struct sk_buff skb, rx;
    u8 storage[128], original[100], returned[128];
    unsigned int slot[2], charged_before, len;

    f->tuplehash[0].tuple.l4proto = f->tuplehash[1].tuple.l4proto = proto;
    for (int dir = 0; dir < 2; dir++) {
        skb = input6(f, dir, storage);
        len = skb.len;
        memcpy(original, skb.mac, ETH_HLEN + len);
        charged_before = charged[dir];

        qdma_available = false;
        assert(!nf_flow_ppe_forward(&ctx, &table, f, dir, &skb));
        assert(skb.data == skb.network && skb.len == len && charged[dir] == charged_before);
        assert(!memcmp(original, skb.mac, ETH_HLEN + len));
        qdma_available = true;
        assert(nf_flow_ppe_forward(&ctx, &table, f, dir, &skb));
        assert(charged[dir] == charged_before + len);
        assert(!memcmp(submitted_frame + VLAN_ETH_HLEN, original + ETH_HLEN, len));
        slot[dir] = p.path[1][dir].pending;
        assert(p.slots[slot[dir]].owner == &f->tuplehash[dir].tuple);
        assert(p.table[slot[dir]].v6.ib2 == (dir ? 0x40420U : 0x400U));
        mib[slot[dir]]++;

        if (!dir) {
            /* The hardware boundary supplies the routed, untagged frame. */
            memcpy(returned, original, ETH_HLEN + len);
            returned[ETH_HLEN + 7]--;
            rx = (struct sk_buff){ .head = returned, .data = returned, .len = ETH_HLEN + len };
            mt6890_ppe_rx(&eth, &rx, descriptor6(slot[dir], 22));
            assert(delivered6_len == len && !memcmp(delivered6, returned + ETH_HLEN, len));
            assert(p.slots[slot[dir]].probe_hop_limit == 61 &&
                   p.slots[slot[dir]].return_hop_limit == 60);
        }
    }
    assert(slot[0] != slot[1]);
    jiffies += HZ / 4;
    for (int dir = 0; dir < 2; dir++) {
        skb = input6(f, dir, storage);
        len = skb.len;
        memcpy(original, skb.mac, ETH_HLEN + len);
        charged_before = charged[dir];
        assert(nf_flow_ppe_forward(&ctx, &table, f, dir, &skb));
        assert(p.slots[slot[dir]].online && charged[dir] == charged_before + len);
        memcpy(returned, submitted_frame, submitted_len);
        rx = (struct sk_buff){ .head = returned, .data = returned, .len = submitted_len };
        unsigned int before = reinjected;
        /* A miss carries the original packet and an unusable RX index. */
        mt6890_ppe_rx(&eth, &rx, descriptor6(slot[dir] ^ 0x1800, 13));
        assert(reinjected == before + 1 && rx.dev == (dir ? &wan : &lan));
        assert(rx.protocol == htons(ETH_P_IPV6) && rx.rg_ppe_accounted);
        assert(rx.len == len && !memcmp(original, rx.mac, ETH_HLEN + len));
        assert(!nf_flow_ppe_forward(&ctx, &table, f, dir, &rx));
        nf_flow_ppe_account(&table, f, dir, &rx);
        assert(!rx.rg_ppe_accounted && charged[dir] == charged_before + len);
    }
    mt6890_ppe_forget(f);
    for (int dir = 0; dir < 2; dir++) {
        assert(!p.slots[slot[dir]].owner && !p.table[slot[dir]].ib1);
        skb = input6(f, dir, storage);
        assert(!nf_flow_ppe_forward(&ctx, &table, f, dir, &skb));
    }
    unsigned int before = dropped;
    memcpy(returned, submitted_frame, submitted_len);
    rx = (struct sk_buff){ .head = returned, .data = returned, .len = submitted_len };
    mt6890_ppe_rx(&eth, &rx, descriptor6(slot[1], 13));
    assert(dropped == before + 1);
    jiffies += HZ;
}

static int bind_up(struct flow_offload *f)
{
    const u8 mac6[6] = {2};
    int index;

    spin_lock_bh(&eth.page_lock);
    index = rg_bind(&eth, &f->tuplehash[0].tuple, &f->tuplehash[1].tuple, 0, mac6, mac6);
    spin_unlock_bh(&eth.page_lock);
    return index;
}

static void ipv6_forward(struct flow_offload *f)
{
    struct flow_offload_tuple *up = &f->tuplehash[0].tuple, *down = &f->tuplehash[1].tuple;
    struct flow_offload other;
    u8 storage[128];
    struct sk_buff skb;
    int a, b;

    f->flags = 0;
    up->l3proto = down->l3proto = AF_INET6;
    up->src_port = down->dst_port = htons(50000);
    up->dst_port = down->src_port = htons(53);
    assert(inet_pton(AF_INET6, "2001:db8:10::1234", &up->src_v6) == 1);
    assert(inet_pton(AF_INET6, "2001:db8:20::5678", &up->dst_v6) == 1);
    down->src_v6 = up->dst_v6;
    down->dst_v6 = up->src_v6;
    skb = input6(f, 0, storage);
    u8 rejected[] = { IPPROTO_FRAGMENT, IPPROTO_HOPOPTS, IPPROTO_ROUTING, IPPROTO_ICMPV6 };
    for (unsigned int i = 0; i < sizeof(rejected); i++) {
        ipv6_hdr(&skb)->nexthdr = rejected[i];
        assert(!mt6890_ppe_xmit(f, 0, &skb, true));
    }
    skb = input6(f, 0, storage);
    ipv6_hdr(&skb)->hop_limit = 1;
    assert(!mt6890_ppe_xmit(f, 0, &skb, true));
    ipv6_hdr(&skb)->hop_limit = 61;
    skb.gso = true;
    assert(!mt6890_ppe_xmit(f, 0, &skb, true));
    skb.gso = false;
    wan.mtu = skb.len - 1;
    assert(!mt6890_ppe_xmit(f, 0, &skb, true));
    wan.mtu = 1500;
    f->flags = BIT(NF_FLOW_SNAT);
    assert(!mt6890_ppe_xmit(f, 0, &skb, true));
    f->flags = 0;

    route6(f, IPPROTO_TCP);
    route6(f, IPPROTO_UDP);
    a = bind_up(f);
    assert(a == 30928);
    other = *f;
    other.tuplehash[0].tuple.l4proto = IPPROTO_TCP;
    b = bind_up(&other);
    assert(b == a + 1 && (p.table[a].ib1 ^ p.table[b].ib1) == BIT(30));
    mt6890_ppe_forget(&other);
    other = *f;
    other.tuplehash[0].tuple.src_v6.s6_addr32[0] ^= htonl(0x100);
    other.tuplehash[0].tuple.src_v6.s6_addr32[1] ^= htonl(0x100);
    b = bind_up(&other);
    assert(b == a + 1);
    mt6890_ppe_forget(&other);
    other = *f;
    other.tuplehash[0].tuple.src_port = htons(50001);
    b = bind_up(&other);
    assert(b >= 0 && b != a && p.table[b].v6.orig.ports == (50001U << 16 | 53));
    mt6890_ppe_forget(&other);
    mt6890_ppe_forget(f);

    /* The first three words of this IPv6 key spell the fixed IPv4 key
     * and both map to bucket 18656. Their owners still bind independently. */
    up->src_v6.s6_addr32[0] = htonl(rg_probe_key.src);
    up->src_v6.s6_addr32[1] = htonl(rg_probe_key.dst);
    up->src_v6.s6_addr32[2] = htonl(rg_probe_key.ports);
    up->src_v6.s6_addr32[3] = htonl(0x11aae);
    a = bind_up(f);
    other = *f;
    other.tuplehash[0].tuple.l3proto = AF_INET;
    other.tuplehash[0].tuple.dst_port = htons(33434);
    b = bind_up(&other);
    assert(a == 18656 && b == a + 1);
}

int main(void)
{
    static struct rg_foe table[RG_FOE_COUNT];
    static struct rg_slot slots[RG_FOE_COUNT];
    struct device dev = {&eth};
    struct flow_offload flow = { .flags = BIT(NF_FLOW_SNAT) };
    struct flow_offload_tuple *up = &flow.tuplehash[0].tuple;
    struct flow_offload_tuple *down = &flow.tuplehash[1].tuple;
    u8 orig[sizeof(rg_probe_frame)], result[sizeof(rg_probe_result)];
    char state[8];
    struct sk_buff input = { .head = orig, .mac = orig, .data = orig + ETH_HLEN,
        .network = orig + ETH_HLEN, .len = sizeof(orig) - ETH_HLEN,
        .protocol = htons(ETH_P_IP), .pkt_type = PACKET_HOST, .dev = &lan };
    struct sk_buff rx = { .head = result, .data = result, .len = sizeof(result) };
    unsigned int index = rg_hash(rg_probe_key);
    u32 desc = (5U << 19) | (22U << 14) | ((index & 0x4000) << 15) | (index & 0x3fff);

    memcpy(orig, rg_probe_frame, sizeof(orig));
    memcpy(result, rg_probe_result, sizeof(result));
    p.table = table;
    p.slots = slots;
    p.running = p.enabled = true;
    *up = (struct flow_offload_tuple){ .iifidx = 1, .ifidx = 2, .xmit_type = FLOW_OFFLOAD_XMIT_NEIGH,
        .l3proto = AF_INET, .l4proto = IPPROTO_UDP, .src_port = htons(50000), .dst_port = htons(33434) };
    up->src_v4.s_addr = htonl(0xc0000201);
    up->dst_v4.s_addr = htonl(0xc6336402);
    *down = (struct flow_offload_tuple){ .iifidx = 2, .xmit_type = FLOW_OFFLOAD_XMIT_DIRECT,
        .l3proto = AF_INET, .l4proto = IPPROTO_UDP, .src_port = htons(33434), .dst_port = htons(40000),
        .out = { .ifidx = 1, .hw_ifidx = 1 } };
    down->src_v4 = up->dst_v4;
    down->dst_v4.s_addr = htonl(0xcb007109);
    memcpy(down->out.h_source, orig, ETH_ALEN);
    memcpy(down->out.h_dest, orig + ETH_ALEN, ETH_ALEN);

    assert(mt6890_ppe_xmit(&flow, 0, &input, true));
    assert(published == 1 && queued == 1 && p.path[0][0].pending == index);
    assert(rg_ppe_enable_store(&dev, NULL, "0", 1) == 1);
    assert(rg_ppe_enable_show(&dev, NULL, state) == 2 && !strcmp(state, "0\n"));
    assert(!mt6890_ppe_xmit(&flow, 0, &input, true));
    mib[index]++;
    mt6890_ppe_rx(&eth, &rx, desc);
    assert(delivered == 1 && p.returned == 1 && !dropped && !reinjected);
    jiffies += HZ / 4;
    assert(rg_ppe_enable_store(&dev, NULL, "1", 1) == 1);
    assert(mt6890_ppe_xmit(&flow, 0, &input, true));
    assert(slots[index].online && queued == 2 && published == 1);
    assert(rg_ppe_enable_store(&dev, NULL, "0", 1) == 1);
    mt6890_ppe_forget(&flow);
    assert(!slots[index].owner && !table[index].ib1 && !p.path[0][0].active);
    assert(p.returned == 1 && p.path[0][0].submitted == 2);
    p.enabled = true;
    ipv6_forward(&flow);
}
