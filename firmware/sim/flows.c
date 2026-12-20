// SPDX-License-Identifier: GPL-2.0-only
/* QEMU-only. No DMA, registers, hardware drivers, sockets or external links.
 * Wire fixtures supply a single request and a reply on two test adapters.
 * Only the emulated PPE and the two ends of the wire live in this file.
 */
#include <linux/etherdevice.h>
#include <linux/if_bridge.h>
#include <linux/if_arp.h>
#include <linux/mt6890_ppe.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/rtnetlink.h>
#include <linux/tcp.h>
#include <linux/udp.h>
#include <linux/unaligned.h>
#include <net/ip.h>
#include <net/tcp.h>
#include <net/netfilter/nf_conntrack.h>
#include <net/netfilter/nf_flow_table.h>
#include "mtk_ppe.h"
#include "mt6890_probe.h"
#include "types.h"

struct mtk_eth {
	struct rg_ppe *rg_ppe;
	spinlock_t page_lock;
	unsigned long state;
	struct bpf_prog __rcu *prog;
};
struct mtk_mac {
	struct mtk_eth *hw;
	int id;
};
enum { MTK_RESETTING };
static struct rg_ppe ppe;
static struct mtk_eth eth;
static struct mtk_mac mac = { .hw = &eth, .id = 0 };
static struct net_device *lan, *raw[2];
static u64 *mib;
static struct sk_buff_head pending;
static bool miss, tcp, withdraw;
static struct sk_buff *held;
static atomic_t out, in, errors, up_count, down_count;

/* Freeze one validated miss between the real RX handler and ingress.
 * No owner, skb or net_device from outside this guest can reach here. */
static int receive_or_hold(struct sk_buff *skb)
{
	if (READ_ONCE(withdraw) && (skb->dev == lan) != tcp) {
		if (!skb->rg_ppe_accounted || cmpxchg(&held, NULL, skb)) {
			atomic_inc(&errors);
			kfree_skb(skb);
			return NET_RX_DROP;
		}
		return NET_RX_SUCCESS;
	}
	return netif_receive_skb(skb);
}
static void simulate(struct work_struct *work);
static DECLARE_WORK(engine, simulate);

static struct mtk_mac *mt6890_ppe_mac(const struct net_device *dev)
{
	return dev && dev == lan ? &mac : NULL;
}

bool mt6890_ccmni_rawip(const struct net_device *dev)
{
	return dev && (dev == raw[0] || dev == raw[1]);
}

static bool rg_packets(struct rg_ppe *p, u16 idx, u64 *counter)
{
	if (idx >= RG_FOE_COUNT)
		return false;
	*counter = mib[idx];
	return true;
}

static u32 mtk_r32(struct mtk_eth *e, u32 offset)
{
	return offset == 0x10 ? 0x1234 : 0;
}

static bool mt6890_ppe_queue(struct net_device *dev, struct sk_buff *skb)
{
	if (dev != lan || skb_queue_len(&pending) >= 4)
		return false;
	skb_push(skb, ETH_HLEN);
	skb_queue_tail(&pending, skb);
	schedule_work(&engine);
	return true;
}

void mt6890_ppe_rx(struct mtk_eth *eth, struct sk_buff *skb, u32 rxd4);
static void rg_cache_clear(struct rg_ppe *p)
{
	(void)p;
}
#define netif_receive_skb receive_or_hold
#include "path.h"
#undef netif_receive_skb

#define CLIENT 0xc0000202
#define SERVER 0xc6336402
#define PUBLIC(n) (0xcb007101U + 2 * (n))
#define CPORT 40100
#define SPORT 54321
#define NPORT 41001
#define LEN 76
static const u8 client_mac[] = { 2, 0, 0, 0, 0, 2 };
static const u8 bridge_mac[] = { 2, 0, 0, 0, 0, 1 };
static const u8 member_mac[] = { 2, 0, 0, 0, 0, 3 };

static void sums(struct iphdr *ip)
{
	unsigned int len = ntohs(ip->tot_len) - sizeof(*ip);
	struct udphdr *udp = (void *)(ip + 1);
	struct tcphdr *th = (void *)(ip + 1);
	__sum16 *check = tcp ? &th->check : &udp->check;

	ip_send_check(ip);
	*check = 0;
	*check = csum_tcpudp_magic(ip->saddr, ip->daddr, len, ip->protocol, csum_partial(ip + 1, len, 0));
	if (!tcp && !*check)
		*check = CSUM_MANGLED_0;
}

/* The client starts the same tuple again after the first five exchanges.
 * TCP uses SYN/SYN-ACK, then ACKs carrying 36 bytes in both directions. */
static unsigned int sequence(bool reply, unsigned int phase)
{
	return (reply ? 30000 : 10000) + (phase ? 1 + (phase - 1) * (LEN - 40) : 0);
}

static unsigned int phase_number(bool reply)
{
	unsigned int n = atomic_read(reply ? &in : &out);

	return n < 5 ? n : n - 5;
}

static void inject(struct net_device *dev, bool reply)
{
	unsigned int phase = phase_number(reply);
	unsigned int len = tcp && !phase ? 40 : LEN;
	struct sk_buff *skb = netdev_alloc_skb_ip_align(dev, ETH_HLEN + len);
	struct ethhdr *h;
	struct iphdr *ip;
	struct udphdr *u;

	if (!skb) {
		atomic_inc(&errors);
		return;
	}
	h = skb_put_zero(skb, ETH_HLEN + len);
	ether_addr_copy(h->h_source, reply ? member_mac : client_mac);
	ether_addr_copy(h->h_dest, reply ? dev->dev_addr : bridge_mac);
	h->h_proto = htons(ETH_P_IP);
	ip = (void *)(h + 1);
	ip->ihl = 5;
	ip->version = 4;
	ip->tot_len = htons(len);
	ip->id = htons(0x6890);
	ip->frag_off = htons(IP_DF);
	ip->ttl = 64;
	ip->protocol = tcp ? IPPROTO_TCP : IPPROTO_UDP;
	ip->saddr = htonl(reply ? SERVER : CLIENT);
	ip->daddr = htonl(reply ? PUBLIC(dev == raw[1]) : SERVER);
	u = (void *)(ip + 1);
	u->source = htons(reply ? SPORT : CPORT);
	u->dest = htons(reply ? NPORT : SPORT);
	if (tcp) {
		struct tcphdr *th = (void *)u;

		th->doff = 5;
		th->syn = !phase;
		th->ack = reply || phase;
		th->psh = !!phase;
		th->window = htons(32768);
		th->seq = htonl(sequence(reply, phase));
		if (th->ack)
			th->ack_seq = htonl(sequence(!reply, phase + reply));
		memset(th + 1, reply ? 0x5a : 0xa5, len - 40);
	} else {
		u->len = htons(len - 20);
		memset(u + 1, reply ? 0x5a : 0xa5, len - 28);
	}
	sums(ip);
	if (reply) {
		/* Mirror ccmni_rx_callback's synthetic header on ARPHRD_RAWIP. */
		skb_pull(skb, ETH_HLEN);
		skb_set_mac_header(skb, -ETH_HLEN);
		skb->protocol = htons(ETH_P_IP);
		skb->dev = dev;
	} else {
		skb->protocol = eth_type_trans(skb, dev);
	}
	skb_reset_network_header(skb);
	skb->ip_summed = CHECKSUM_NONE;
	netif_rx(skb);
}

static netdev_tx_t receive(struct sk_buff *skb, struct net_device *dev)
{
	bool reply = dev == lan;
	unsigned int phase = phase_number(reply);
	unsigned int len = tcp && !phase ? 40 : LEN;
	unsigned int offset = reply ? ETH_HLEN : 0;
	struct iphdr *ip;
	struct udphdr *u;

	if (skb->protocol != htons(ETH_P_IP) || !pskb_may_pull(skb, offset + len))
		goto done;
	ip = (void *)(skb->data + offset);
	if (ip->id != htons(0x6890))
		goto done;
	if (reply) {
		const struct ethhdr *h = (void *)skb->data;

		if (h->h_proto != htons(ETH_P_IP) ||
		    !ether_addr_equal(h->h_dest, client_mac) ||
		    !ether_addr_equal(h->h_source, bridge_mac))
			goto bad;
	}
	u = (void *)(ip + 1);
	if (skb->rg_ppe_accounted)
		pr_err("RG-FLOW unexpected accounting flag on %s\n", dev->name);
	if (ip->ihl != 5 || ip->ttl != 63 || ip->tot_len != htons(len) ||
	    ip->protocol != (tcp ? IPPROTO_TCP : IPPROTO_UDP) ||
	    ip->saddr != htonl(reply ? SERVER : PUBLIC(dev == raw[1])) ||
	    ip->daddr != htonl(reply ? CLIENT : SERVER) ||
	    u->source != htons(reply ? SPORT : NPORT) ||
	    u->dest != htons(reply ? CPORT : SPORT) ||
	    ip_fast_csum(ip, 5) ||
	    csum_tcpudp_magic(ip->saddr, ip->daddr, len - 20, ip->protocol,
			      csum_partial(u, len - 20, 0)))
		goto bad;
	if (tcp) {
		struct tcphdr *th = (void *)u;

		if (th->doff != 5 || th->syn != !phase || th->ack != (reply || phase) ||
		    th->seq != htonl(sequence(reply, phase)) ||
		    (th->ack && th->ack_seq != htonl(sequence(!reply, phase + reply))) ||
		    memchr_inv(th + 1, reply ? 0x5a : 0xa5, len - 40))
			goto bad;
	} else if (u->len != htons(len - 20) || !u->check ||
		   memchr_inv(u + 1, reply ? 0x5a : 0xa5, len - 28)) {
		goto bad;
	}
	if (reply)
		atomic_inc(&in);
	else {
		atomic_inc(&out);
		inject(dev, true);
	}
	goto done;
bad:
	atomic_inc(&errors);
	pr_err("RG-FLOW unexpected frame on %s len=%u phase=%u\n", dev->name, skb->len, phase);
done:
	dev_kfree_skb_any(skb);
	return NETDEV_TX_OK;
}

static void emulate_one(struct sk_buff *orig)
{
	struct sk_buff *skb = netdev_alloc_skb_ip_align(lan, VLAN_ETH_HLEN + LEN);
	struct iphdr *ip;
	struct ethhdr *h;
	u32 words[24], desc;
	int i, found = -1;
	bool fallback = READ_ONCE(miss);

	if (!skb || orig->len != VLAN_ETH_HLEN + LEN ||
	    get_unaligned_be32(orig->data + 2 * ETH_ALEN) != 0x81000007)
		goto bad;
	if (fallback) {
		h = skb_put_data(skb, orig->data, orig->len);
		ip = (void *)(skb->data + VLAN_ETH_HLEN);
	} else {
		h = skb_put_data(skb, orig->data, 2 * ETH_ALEN);
		skb_put_data(skb, orig->data + 2 * ETH_ALEN + VLAN_HLEN,
			     orig->len - 2 * ETH_ALEN - VLAN_HLEN);
		ip = (void *)(h + 1);
	}
	/* Search the wire fields independently of the production hash and
	 * C struct layout. Bucket placement is covered by the factory test. */
	spin_lock_bh(&eth.page_lock);
	for (i = 0; i < RG_FOE_COUNT; i++) {
		const u32 *row = (const u32 *)&ppe.table[i];

		if ((row[0] & 0xfe000000) == (tcp ? 0xa0000000 : 0xe0000000) &&
		    row[1] == ntohl(ip->saddr) && row[2] == ntohl(ip->daddr) &&
		    row[3] == get_unaligned_be32(ip + 1)) {
			found = i;
			memcpy(words, row, sizeof(words));
			break;
		}
	}
	if (found >= 0 && !fallback)
		mib[found]++;
	spin_unlock_bh(&eth.page_lock);
	if (found < 0)
		goto bad;
	if (fallback) {
		desc = (5 << 19) | (13 << 14) | 3;
	} else {
		ip->saddr = htonl(words[5]);
		ip->daddr = htonl(words[6]);
		put_unaligned_be32(words[7], ip + 1);
		ip->ttl--;
		sums(ip);
		put_unaligned_be32(words[12], h->h_dest);
		put_unaligned_be16(words[13] >> 16, h->h_dest + 4);
		put_unaligned_be32(words[14], h->h_source);
		put_unaligned_be16(words[15] >> 16, h->h_source + 4);
		if (((words[4] >> 5) & 7) == 1) {
			atomic_inc(&down_count);
			skb->protocol = htons(ETH_P_IP);
			skb_reset_mac_header(skb);
			skb_set_network_header(skb, ETH_HLEN);
			dev_queue_xmit(skb);
			return;
		}
		if ((words[4] >> 5) & 7)
			goto bad;
		atomic_inc(&up_count);
		desc = (5 << 19) | (22 << 14) | (found & 0x3fff) | ((found & 0x4000) << 15);
	}
	local_bh_disable();
	mt6890_ppe_rx(&eth, skb, desc);
	local_bh_enable();
	return;
bad:
	atomic_inc(&errors);
	kfree_skb(skb);
}

static void simulate(struct work_struct *work)
{
	struct sk_buff *skb;

	while ((skb = skb_dequeue(&pending))) {
		emulate_one(skb);
		consume_skb(skb);
	}
}

/* With the nft table gone, synthesize a second, delayed RX descriptor
 * from the same frame. The legitimate return is still held. Keep the
 * quarantine clock deterministic despite slow userspace in QEMU. */
static int late_miss(const struct sk_buff *original)
{
	const struct iphdr *ip = ip_hdr(original);
	struct flow_offload_tuple key = {
		.src_v4.s_addr = ip->saddr, .dst_v4.s_addr = ip->daddr,
		.src_port = ((const struct udphdr *)(ip + 1))->source,
		.dst_port = ((const struct udphdr *)(ip + 1))->dest,
		.l4proto = ip->protocol,
	};
	struct flow_offload_tuple other = key;
	struct rg_path *path = &ppe.path[tcp ? 1 : 0];
	unsigned int first = rg_hash(rg_key(&key)), slot = path->matched_slot;
	struct sk_buff *copy;
	u64 fallback;
	int n, alternative, rc = -EINVAL;

	if (skb_headroom(original) < ETH_HLEN || original->len != LEN ||
	    slot < first || slot >= first + RG_FOE_WAYS)
		return -EINVAL;
	/* Find an unrelated tuple in the same bucket. */
	for (n = 1; n <= 65535; n++) {
		other.src_port = htons(n);
		if (other.src_port != key.src_port && rg_hash(rg_key(&other)) == first)
			break;
	}
	if (n > 65535)
		return -ENOENT;
	copy = netdev_alloc_skb_ip_align(lan, ETH_HLEN + LEN);
	if (!copy)
		return -ENOMEM;
	skb_put_data(copy, original->data - ETH_HLEN, ETH_HLEN + LEN);
	spin_lock_bh(&eth.page_lock);
	if (ppe.slots[slot].owner || !ppe.slots[slot].submitted || ppe.discarded ||
	    !rg_same(ppe.table[slot].orig, rg_key(&key)))
		goto out;
	ppe.slots[slot].reuse_after = jiffies + HZ;
	if (rg_bind(&eth, &key, &other, 0, member_mac, bridge_mac) >= 0)
		goto out;
	alternative = rg_bind(&eth, &other, &key, 0, member_mac, bridge_mac);
	if (alternative < 0 || alternative == slot)
		goto out;
	fallback = path->fallback;
	spin_unlock_bh(&eth.page_lock);
	local_bh_disable();
	mt6890_ppe_rx(&eth, copy, (5 << 19) | (13 << 14) | 3);
	local_bh_enable();
	copy = NULL;
	spin_lock_bh(&eth.page_lock);
	if (ppe.discarded != 1 || path->fallback != fallback)
		goto out;
	/* A replacement connection must get a fresh probe even when its
	 * predecessor retired this hardware slot on an explicit miss. */
	ppe.slots[slot].missed = true;
	ppe.slots[slot].reuse_after = jiffies;
	if (rg_bind(&eth, &key, &other, 0, member_mac, bridge_mac) != slot ||
	    ppe.slots[slot].missed || ppe.slots[slot].online || ppe.slots[slot].submitted)
		goto out;
	rc = 0;
out:
	/* No test tuple may survive on the stack. All real owners were
	 * withdrawn before this test command. */
	for (n = first; n < first + RG_FOE_WAYS; n++) {
		if (ppe.slots[n].owner == &key || ppe.slots[n].owner == &other) {
			ppe.slots[n].owner = NULL;
			ppe.table[n].ib1 = 0;
		}
	}
	spin_unlock_bh(&eth.page_lock);
	kfree_skb(copy);
	return rc;
}

static ssize_t frame_store(struct device *dev, struct device_attribute *attr,
			   const char *buf, size_t count)
{
	if (sysfs_streq(buf, "request"))
		inject(lan, false);
	else if (sysfs_streq(buf, "normal"))
		WRITE_ONCE(miss, false);
	else if (sysfs_streq(buf, "miss") || sysfs_streq(buf, "hold")) {
		WRITE_ONCE(withdraw, sysfs_streq(buf, "hold"));
		WRITE_ONCE(miss, true);
	} else if (sysfs_streq(buf, "release")) {
		struct sk_buff *skb = xchg(&held, NULL);

		if (!skb)
			return -ENOENT;
		if (late_miss(skb)) {
			kfree_skb(skb);
			return -EIO;
		}
		WRITE_ONCE(withdraw, false);
		netif_rx(skb);
	} else
		return -EINVAL;
	return count;
}
static DEVICE_ATTR_WO(frame);

static ssize_t proof_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	int i, owned = 0;

	spin_lock_bh(&eth.page_lock);
	for (i = 0; i < RG_FOE_COUNT; i++)
		owned += !!ppe.slots[i].owner;
	spin_unlock_bh(&eth.page_lock);
	return sysfs_emit(buf, "server=%d client=%d invalid=%d up=%d down=%d held=%d owned=%d\n",
			  atomic_read(&out), atomic_read(&in), atomic_read(&errors),
			  atomic_read(&up_count), atomic_read(&down_count), !!READ_ONCE(held), owned);
}
static DEVICE_ATTR_RO(proof);

static const struct net_device_ops operations = { .ndo_start_xmit = receive };

static struct net_device *make_link(const char *name, bool modem)
{
	struct net_device *dev = alloc_netdev(0, name, NET_NAME_USER, ether_setup);

	if (!dev)
		return NULL;
	dev->netdev_ops = &operations;
	eth_hw_addr_set(dev, member_mac);
	if (modem) {
		dev->type = ARPHRD_RAWIP;
		dev->flags = IFF_NOARP;
		dev->header_ops = NULL;
	}
	if (register_netdev(dev)) {
		free_netdev(dev);
		return NULL;
	}
	return dev;
}

static int __init lab_start(void)
{
	if (!of_machine_is_compatible("linux,dummy-virt") ||
	    !of_property_present(of_chosen, "rg500l,flow-simulation"))
		return -ENODEV;
	tcp = of_property_present(of_chosen, "rg500l,flow-tcp");
	ppe.slots = kvcalloc(RG_FOE_COUNT, sizeof(*ppe.slots), GFP_KERNEL);
	ppe.table = kvcalloc(RG_FOE_COUNT, sizeof(*ppe.table), GFP_KERNEL);
	mib = kvcalloc(RG_FOE_COUNT, sizeof(*mib), GFP_KERNEL);
	if (!ppe.slots || !ppe.table || !mib)
		return -ENOMEM;
	eth.rg_ppe = &ppe;
	spin_lock_init(&eth.page_lock);
	skb_queue_head_init(&pending);
	ppe.running = true;
	/* A disposable guest is the only lifetime of these test adapters. */
	__module_get(THIS_MODULE);
	lan = make_link("labeth", false);
	raw[0] = make_link("labraw0", true);
	raw[1] = make_link("labraw1", true);
	if (!lan || !raw[0] || !raw[1])
		goto unavailable;
	dev_set_drvdata(&lan->dev, &eth);
	if (device_create_file(&lan->dev, &dev_attr_frame) ||
	    device_create_file(&lan->dev, &dev_attr_proof) ||
	    device_create_file(&lan->dev, &dev_attr_rg_ppe))
		goto unavailable;
	pr_notice("RG-FLOW virtual adapters ready\n");
	return 0;
unavailable:
	pr_err("RG-FLOW failed to register virtual adapters\n");
	return 0;
}
module_init(lab_start);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("RG500L virtual LAN, RAWIP and PPE fixture");
