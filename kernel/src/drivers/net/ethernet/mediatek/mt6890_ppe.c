// SPDX-License-Identifier: GPL-2.0-only
/*
 * Use the external-interface QDMA -> PPE0 path only.
 * GDMA still defaults to PDMA. Only a packet already accepted by the nft
 * flowtable can reach these entries. No MED-MCU or DPMAIF queue changes.
 */
#include <linux/etherdevice.h>
#include <linux/if_bridge.h>
#include <linux/iopoll.h>
#include <linux/mt6890_ppe.h>
#include <linux/netfilter.h>
#include <linux/of.h>
#include <linux/rtnetlink.h>
#include <linux/tcp.h>
#include <linux/udp.h>
#include <linux/unaligned.h>
#include <net/ip.h>
#include <net/ipv6.h>
#include <net/dsfield.h>
#include <net/netfilter/nf_conntrack.h>
#include <net/netfilter/nf_flow_table.h>
#include "mtk_eth_soc.h"
#include "mtk_ppe_regs.h"
#include "mt6890_probe.h"

struct rg_slot {
	const struct flow_offload_tuple *owner; /* identity only, never dereference */
	int ingress, egress;
	u8 l4proto; /* retained with orig during return quarantine */
	u8 probe_hop_limit, return_hop_limit;
	bool accounted, ipv6;
	unsigned long reuse_after;
	u64 submitted, base, translated;
	bool online, missed;
};

struct rg_path {
	u64 submitted, fallback, misses;
	unsigned long probe;
	u32 rxd4;
	u16 index, matched_slot, pending;
	bool failed, rx_valid, active, testing;
};

struct rg_ppe {
	void __iomem *base;
	struct rg_foe *table;
	dma_addr_t phys, mib_phys;
	void *mib;
	struct rg_slot *slots;
	struct rg_path path[2][2]; /* IPv4/IPv6, original/reply */
	u64 returned, discarded, collisions, bridge_submitted;
	u32 drop_rxd4;
	bool running, enabled, diagnostic, probed, probe_vlan, probe_rx, other_rx;
	u32 probe_rxd4, other_rxd4;
	struct rg_scan learned;
	u64 probe_base;
	u32 translate_rxd4;
	u16 bound_slot;
	bool bound, prebound, queued, translated, translate_rx, translate_vlan;
};

/* Every software table write must invalidate the PPE flow cache. The
 * original module clears and re-enables it after each add and delete.
 */
static void rg_cache_clear(struct rg_ppe *p)
{
	writel(MTK_PPE_CACHE_CTL_EN | MTK_PPE_CACHE_CTL_CLEAR,
	       p->base + MTK_PPE_CACHE_CTL);
	writel(MTK_PPE_CACHE_CTL_EN, p->base + MTK_PPE_CACHE_CTL);
}

/* page_lock serializes the shared QDMA ring, ownership and MIB window. */
static bool rg_packets(struct rg_ppe *p, u16 index, u64 *count)
{
	u32 val, lo, hi;

	writel(MTK_PPE_MIB_SER_CR_ST | index, p->base + MTK_PPE_MIB_SER_CR);
	if (readl_poll_timeout_atomic(p->base + MTK_PPE_MIB_SER_CR, val,
				      !(val & MTK_PPE_MIB_SER_CR_ST), 1, 100))
		return false;
	lo = readl(p->base + MTK_PPE_MIB_SER_R1);
	hi = readl(p->base + MTK_PPE_MIB_SER_R2);
	*count = ((u64)(hi & 0xffffff) << 16) | (lo >> 16);
	return true;
}

static bool rg_same_flow(struct rg_ppe *p, bool ipv6)
{
	struct rg_path *path = p->path[ipv6];
	const struct flow_offload_tuple *up, *down;

	if (!p->running || !path[0].active || !path[1].active)
		return false;
	up = p->slots[path[0].index].owner;
	down = p->slots[path[1].index].owner;
	return up && down &&
		container_of(up, struct flow_offload, tuplehash[0].tuple) ==
		container_of(down, struct flow_offload, tuplehash[1].tuple);
}

static ssize_t rg_ppe_show(struct device *dev, struct device_attribute *attr,
			   char *buf)
{
	struct mtk_eth *eth = dev_get_drvdata(dev);
	struct rg_ppe *p = eth->rg_ppe;
	static const char * const names[] = { "up", "down", "up6", "down6" };
	int n, i;

	spin_lock_bh(&eth->page_lock);
	n = sysfs_emit(buf, "running=%u returned=%llu discarded=%llu collisions=%llu bridge_submitted=%llu same_flow=%u same_flow6=%u\n",
		       p->running, p->returned, p->discarded, p->collisions, p->bridge_submitted,
		       rg_same_flow(p, false), rg_same_flow(p, true));
	if (p->discarded)
		n += sysfs_emit_at(buf, n, "last_drop_rxd4=0x%08x\n", p->drop_rxd4);
	for (i = 0; i < ARRAY_SIZE(names); i++) {
		bool ipv6 = i >= 2;
		struct rg_path *d = &p->path[ipv6][i % 2];
		u64 hits = 0;
		struct rg_slot *s = &p->slots[d->index];
		bool valid = p->running && d->active && rg_packets(p, d->index, &hits);

		n += sysfs_emit_at(buf, n,
			"%s submitted=%llu misses=%llu failed=%u slot=%u mib_valid=%u packets=%llu "
			"fallback=%llu rx_valid=%u",
			names[i], d->submitted, d->misses, d->failed || (d->active && s->missed),
			d->index, valid, hits, d->fallback, d->rx_valid);
		if (d->active)
			n += sysfs_emit_at(buf, n, " flow_packets=%llu before=%llu translated=%llu ready=%u",
					   s->submitted, s->base, s->translated, s->online);
		if (ipv6 && d->active) {
			const struct rg_tuple6 *key = &p->table[d->index].v6.orig;
			struct in6_addr src, dst;
			int j;

			for (j = 0; j < 4; j++) {
				src.s6_addr32[j] = htonl(key->src[j]);
				dst.s6_addr32[j] = htonl(key->dst[j]);
			}
			n += sysfs_emit_at(buf, n, " proto=%u src=%pI6c src_port=%u dst=%pI6c dst_port=%u probe_hlim=%u return_hlim=%u",
					   s->l4proto, &src, key->ports >> 16, &dst, key->ports & 0xffff,
					   s->probe_hop_limit, s->return_hop_limit);
		}
		if (d->rx_valid)
			n += sysfs_emit_at(buf, n,
				" rxd4=0x%08x reason=0x%02x sport=%u rx_index=%u matched_slot=%u",
				d->rxd4, rg_reason(d->rxd4), rg_source(d->rxd4),
				rg_index(d->rxd4), d->matched_slot);
		n += sysfs_emit_at(buf, n, "\n");
	}
	spin_unlock_bh(&eth->page_lock);
	return n;
}
static DEVICE_ATTR_RO(rg_ppe);

static ssize_t rg_ppe_enable_show(struct device *dev, struct device_attribute *attr,
				  char *buf)
{
	struct mtk_eth *eth = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%u\n", READ_ONCE(eth->rg_ppe->enabled));
}

static ssize_t rg_ppe_enable_store(struct device *dev, struct device_attribute *attr,
				   const char *buf, size_t count)
{
	struct mtk_eth *eth = dev_get_drvdata(dev);
	bool enable;
	int err = kstrtobool(buf, &enable);

	if (err)
		return err;
	/* Serialize with submission only. In-flight returns and nft teardown
	 * still use the existing table when new traffic takes the software path.
	 */
	spin_lock_bh(&eth->page_lock);
	WRITE_ONCE(eth->rg_ppe->enabled, enable);
	spin_unlock_bh(&eth->page_lock);
	return count;
}
static DEVICE_ATTR_RW(rg_ppe_enable);

/* Publish the control word last. The diagnostic uses either an empty
 * table before transmission or the single learned row after its return. */
static void rg_publish(struct mtk_eth *eth, struct rg_foe *hw, struct rg_foe entry)
{
	u32 ib1 = rg_bind_word(entry.ib1, mtk_r32(eth, 0x10));

	WRITE_ONCE(hw->ib1, 0);
	dma_wmb();
	entry.ib1 = 0;
	*hw = entry;
	dma_wmb();
	WRITE_ONCE(hw->ib1, ib1);
	dma_wmb();
	rg_cache_clear(eth->rg_ppe);
}

/* Caller holds RTNL, not page_lock. */
#ifndef RG500L_PPE_RESIDENT
static void rg_scan_table(struct rg_ppe *p, struct rg_scan *scan)
{
	unsigned int i;

	for (i = 0; i < RG_FOE_COUNT; i++) {
		const struct rg_foe *hw = p->table + i;
		struct rg_foe copy;

		copy.ib1 = READ_ONCE(hw->ib1);
		if (!(copy.ib1 & (3U << 28)))
			continue;
		dma_rmb();
		copy.orig.src = READ_ONCE(hw->orig.src);
		copy.orig.dst = READ_ONCE(hw->orig.dst);
		copy.orig.ports = READ_ONCE(hw->orig.ports);
		copy.ib2 = READ_ONCE(hw->ib2);
		dma_rmb();
		if (READ_ONCE(hw->ib1) == copy.ib1)
			rg_inspect(scan, i, &copy);
	}
}

/* First submissions require an empty table. Check the state directly even
 * if the rest of a row is changing. Only translate consumes a learned row. */
static bool rg_table_empty(struct rg_ppe *p)
{
	unsigned int i;

	for (i = 0; i < RG_FOE_COUNT; i++)
		if (READ_ONCE(p->table[i].ib1) & (3U << 28))
			return false;
	return true;
}

static ssize_t rg_ppe_probe_store(struct device *dev, struct device_attribute *attr,
				  const char *buf, size_t count)
{
	struct mtk_eth *eth = dev_get_drvdata(dev);
	struct rg_ppe *p = eth->rg_ppe;
	struct sk_buff *skb;
	struct net_device *ndev;
	ssize_t ret = -EBUSY;
	struct rg_scan scan = {};
	struct rg_foe entry;
	bool translate = count == 10 && !memcmp(buf, "translate\n", 10);
	bool prebind = count == 10 && !memcmp(buf, "bind-vlan\n", 10);
	bool vlan = prebind || (count == 11 && !memcmp(buf, "learn-vlan\n", 11));
	bool bind = translate || prebind;
	unsigned int tag_len = vlan ? sizeof(rg_probe_tag) : 0;
	unsigned int slot = 0;

	if (!p->diagnostic || !capable(CAP_NET_ADMIN))
		return -EPERM;
	if (!translate && !vlan && (count != 6 || memcmp(buf, "learn\n", 6)))
		return -EINVAL;
	if (!rtnl_trylock())
		return -EBUSY;
	ndev = eth->netdev[0];
	if (!ndev || !netif_running(ndev) || !netif_device_present(ndev) ||
	    rcu_access_pointer(eth->prog))
		goto unlock;
	spin_lock_bh(&eth->page_lock);
	if (!p->running || p->probed != translate || p->bound || p->discarded ||
	    test_bit(MTK_RESETTING, &eth->state) ||
	    (translate && (!p->probe_rx || p->probe_vlan))) {
		spin_unlock_bh(&eth->page_lock);
		goto unlock;
	}
	spin_unlock_bh(&eth->page_lock);
	if (translate) {
		rg_scan_table(p, &scan);
		if (!rg_can_translate(&scan, p->probe_rxd4))
			goto unlock;
		slot = scan.slot;
	} else if (!rg_table_empty(p)) {
		goto unlock;
	} else if (prebind) {
		/* First of the four empty ways. No RX descriptor selects this slot. */
		slot = rg_hash(rg_probe_key);
	}
	if (bind && !rg_probe_entry(&entry))
		goto unlock;
	skb = netdev_alloc_skb_ip_align(ndev, sizeof(rg_probe_frame) + tag_len);
	if (!skb) {
		ret = -ENOMEM;
		goto unlock;
	}
	skb_put_data(skb, rg_probe_frame, 2 * ETH_ALEN);
	if (vlan)
		skb_put_data(skb, rg_probe_tag, tag_len);
	skb_put_data(skb, rg_probe_frame + 2 * ETH_ALEN, sizeof(rg_probe_frame) - 2 * ETH_ALEN);
	skb_reset_mac_header(skb);
	/* The shared TX queue pushes precisely ETH_HLEN before DMA mapping. */
	skb_pull(skb, ETH_HLEN);
	skb_set_network_header(skb, tag_len);
	skb_set_transport_header(skb, tag_len + sizeof(struct iphdr));
	skb->protocol = htons(vlan ? ETH_P_8021Q : ETH_P_IP);
	spin_lock_bh(&eth->page_lock);
	if (!p->running || p->bound || p->probed != translate || p->discarded ||
	    test_bit(MTK_RESETTING, &eth->state))
		goto release;
	if (bind) {
		struct rg_foe *hw = &p->table[slot];

		if (translate) {
			if (READ_ONCE(hw->ib1) != scan.ib1 || !rg_same(hw->orig, rg_probe_key))
				goto release;
		} else if (READ_ONCE(hw->ib1) & (3U << 28)) {
			goto release;
		}
		if (!rg_packets(p, slot, &p->probe_base))
			goto release;
		if (translate)
			p->learned = scan;
		p->bound_slot = slot;
		p->bound = true;
		p->prebound = prebind;
		rg_publish(eth, hw, entry);
	}
	if (mt6890_ppe_queue(ndev, skb)) {
		p->probed = true;
		p->probe_vlan = vlan;
		p->queued = bind;
		skb = NULL;
		ret = count;
	} else if (bind) {
		/* Withdraw the row and keep the one-shot latch after a failed enqueue. */
		WRITE_ONCE(p->table[slot].ib1, 0);
		dma_wmb();
		rg_cache_clear(p);
		ret = -EIO;
	}
release:
	spin_unlock_bh(&eth->page_lock);
	kfree_skb(skb);
unlock:
	rtnl_unlock();
	return ret;
}

static ssize_t rg_ppe_probe_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct mtk_eth *eth = dev_get_drvdata(dev);
	struct rg_ppe *p = eth->rg_ppe;
	struct rg_scan scan = {};
	unsigned int predicted = rg_hash(rg_probe_key);
	u32 rxd4, other_rxd4;
	u64 discarded;
	bool received, vlan, other_rx;
	int n;

	if (!p->diagnostic)
		return -EOPNOTSUPP;
	/* Preserve the first scan after binding. RTNL serializes stop and probe. */
	if (!rtnl_trylock())
		return -EBUSY;
	spin_lock_bh(&eth->page_lock);
	if (p->prebound) {
		spin_unlock_bh(&eth->page_lock);
		rtnl_unlock();
		return -ENODATA;
	}
	received = p->probe_rx;
	rxd4 = p->probe_rxd4;
	vlan = p->probe_vlan;
	discarded = p->discarded;
	other_rx = p->other_rx;
	other_rxd4 = p->other_rxd4;
	if (!p->running || !p->probed || test_bit(MTK_RESETTING, &eth->state)) {
		spin_unlock_bh(&eth->page_lock);
		rtnl_unlock();
		return -EAGAIN;
	}
	spin_unlock_bh(&eth->page_lock);
	if (p->bound)
		scan = p->learned;
	else
		rg_scan_table(p, &scan);
	rtnl_unlock();
	n = sysfs_emit(buf, "predicted=%u occupied=%u matches=%u rx=%u",
		       predicted, scan.occupied, scan.matches, received);
	if (received)
		n += sysfs_emit_at(buf, n, " rxd4=0x%08x reason=0x%02x rx_index=%u",
				   rxd4, rg_reason(rxd4), rg_index(rxd4));
	if (scan.matches == 1)
		n += sysfs_emit_at(buf, n, " learned=%u same_bucket=%u ib1=0x%08x ib2=0x%08x",
				   scan.slot, scan.slot / RG_FOE_WAYS == predicted / RG_FOE_WAYS,
				   scan.ib1, scan.ib2);
	n += sysfs_emit_at(buf, n, " tx_vid=%u discarded=%llu", vlan ? RG_PROBE_VID : 0, discarded);
	if (other_rx)
		n += sysfs_emit_at(buf, n, " other_vid=%u other_rxd4=0x%08x",
				   vlan ? 0 : RG_PROBE_VID, other_rxd4);
	return n + sysfs_emit_at(buf, n, "\n");
}
static DEVICE_ATTR_RW(rg_ppe_probe);

static ssize_t rg_ppe_verify_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct mtk_eth *eth = dev_get_drvdata(dev);
	struct rg_ppe *p = eth->rg_ppe;
	u64 packets = 0;
	bool valid;
	int n;

	spin_lock_bh(&eth->page_lock);
	if (!p->diagnostic || !p->running || !p->queued || test_bit(MTK_RESETTING, &eth->state)) {
		spin_unlock_bh(&eth->page_lock);
		return -EAGAIN;
	}
	valid = rg_packets(p, p->bound_slot, &packets);
	n = sysfs_emit(buf, "bound_slot=%u rx=%u translated=%u rxd4=0x%08x mib_valid=%u "
		       "before=%llu packets=%llu discarded=%llu", p->bound_slot,
		       p->translate_rx, p->translated, p->translate_rxd4, valid,
		       p->probe_base, packets, p->discarded);
	if (p->prebound) {
		n += sysfs_emit_at(buf, n, " prebind_vid=%u", RG_PROBE_VID);
		if (p->translated)
			n += sysfs_emit_at(buf, n, " rx_vid=%u", p->translate_vlan ? RG_PROBE_VID : 0);
	}
	spin_unlock_bh(&eth->page_lock);
	return n + sysfs_emit_at(buf, n, "\n");
}
static DEVICE_ATTR_RO(rg_ppe_verify);
#endif

static struct attribute *rg_attrs[] = {
	&dev_attr_rg_ppe.attr,
	&dev_attr_rg_ppe_enable.attr,
#ifndef RG500L_PPE_RESIDENT
	&dev_attr_rg_ppe_probe.attr, &dev_attr_rg_ppe_verify.attr,
#endif
	NULL
};
static const struct attribute_group rg_group = { .attrs = rg_attrs };

static void rg_free_slots(void *ptr)
{
	kvfree(ptr);
}

void mt6890_ppe_init(struct mtk_eth *eth)
{
	struct device *dev = eth->dev;
	struct rg_ppe *p;

	if (!eth->soc->qdma_v2 || eth->soc->offload_version ||
	    (IS_ENABLED(RG500L_PPE_RESIDENT) &&
	     !of_property_present(dev->of_node, "rg500l,ppe-forward")))
		return;
	p = devm_kzalloc(dev, sizeof(*p), GFP_KERNEL);
	if (!p)
		goto unavailable;
	p->diagnostic = !IS_ENABLED(RG500L_PPE_RESIDENT) &&
			of_property_present(of_chosen, "rg500l,ppe-learn-lab") &&
			!of_property_present(of_chosen, "rg500l,action");
	p->base = eth->base + eth->soc->reg_map->ppe_base;
	p->slots = kvcalloc(RG_FOE_COUNT, sizeof(*p->slots), GFP_KERNEL);
	if (!p->slots || devm_add_action_or_reset(dev, rg_free_slots, p->slots))
		goto unavailable;
	p->table = dmam_alloc_coherent(dev, RG_FOE_COUNT * sizeof(*p->table),
				       &p->phys, GFP_KERNEL);
	p->mib = dmam_alloc_coherent(dev, RG_FOE_COUNT * 16, &p->mib_phys, GFP_KERNEL);
	if (!p->table || !p->mib || upper_32_bits(p->phys) || upper_32_bits(p->mib_phys))
		goto unavailable;
	p->enabled = true;
	eth->rg_ppe = p;
	if (devm_device_add_group(dev, &rg_group))
		dev_warn(dev, "PPE statistics unavailable\n");
	return;

unavailable:
	dev_warn(dev, "PPE0 unavailable, using software forwarding\n");
}

/* Called after PSE reset, before NAPI and TX start. In forwarding mode
 * nft owns each cached entry from binding through withdrawal.
 */
void mt6890_ppe_start(struct mtk_eth *eth)
{
	struct rg_ppe *p = eth->rg_ppe;
	void __iomem *base;
	u32 cfg;

	if (!p || (p->diagnostic && p->probed))
		return;
	base = p->base;
	cfg = readl(base + MTK_PPE_GLO_CFG);
	if (cfg & (MTK_PPE_GLO_CFG_EN | MTK_PPE_GLO_CFG_BUSY)) {
		if (!rg_idle_reset(cfg, readl(base + MTK_PPE_FLOW_CFG),
				   readl(base + MTK_PPE_TB_CFG), readl(base + MTK_PPE_TB_BASE),
				   readl(base + MTK_PPE_MIB_CFG), readl(base + MTK_PPE_MIB_TB_BASE),
				   mtk_r32(eth, MTK_GDMA_FWD_CFG(0)),
				   mtk_r32(eth, MTK_GDMA_FWD_CFG(1)))) {
			dev_warn(eth->dev, "PPE0 occupied or busy, keeping software forwarding\n");
			return;
		}
		writel(cfg & ~MTK_PPE_GLO_CFG_EN, base + MTK_PPE_GLO_CFG);
		if (readl_poll_timeout(base + MTK_PPE_GLO_CFG, cfg,
				       !(cfg & (MTK_PPE_GLO_CFG_BUSY | MTK_PPE_GLO_CFG_EN)),
				       10, 10000)) {
			dev_warn(eth->dev, "PPE0 did not quiesce\n");
			return;
		}
	}
	memset(p->table, 0, RG_FOE_COUNT * sizeof(*p->table));
	memset(p->slots, 0, RG_FOE_COUNT * sizeof(*p->slots));
	memset(p->mib, 0, RG_FOE_COUNT * 16);
	dma_wmb();
	cfg = FIELD_PREP(MTK_PPE_TB_CFG_ENTRY_NUM, 5) |
	      FIELD_PREP(MTK_PPE_TB_CFG_HASH_MODE, 1) |
	      FIELD_PREP(MTK_PPE_TB_CFG_SEARCH_MISS, p->diagnostic ?
			 MTK_PPE_SEARCH_MISS_ACTION_FORWARD_BUILD : MTK_PPE_SEARCH_MISS_ACTION_FORWARD);
	writel(MTK_PPE_CACHE_CTL_CLEAR, base + MTK_PPE_CACHE_CTL);
	writel(0, base + MTK_PPE_CACHE_CTL);
	writel(lower_32_bits(p->phys), base + MTK_PPE_TB_BASE);
	writel(cfg, base + MTK_PPE_TB_CFG);
	writel(0x12345678, base + MTK_PPE_HASH_SEED);
	writel(~0U, base + MTK_PPE_IP_PROTO_CHK);
	/* Factory ppe_setfoe_ebl includes bit 9 at FE+0xe04. Only enable
	 * IPv6 five-tuple routing for the resident path; diagnostics use IPv4. */
	writel(MTK_PPE_FLOW_CFG_IP4_NAPT | (p->diagnostic ? 0 : MTK_PPE_FLOW_CFG_IP6_5T_ROUTE) |
	       MTK_PPE_MD_TOAP_BYP_CRSN0 |
	       MTK_PPE_MD_TOAP_BYP_CRSN1 | MTK_PPE_MD_TOAP_BYP_CRSN2,
	       base + MTK_PPE_FLOW_CFG);
	writel(0, base + MTK_PPE_DEFAULT_CPU_PORT);
	writel(0xcb777, base + MTK_PPE_DEFAULT_CPU_PORT1);
	writel(0x7f, base + MTK_PPE_SBW_CTRL);
	writel(lower_32_bits(p->mib_phys), base + MTK_PPE_MIB_TB_BASE);
	writel(0, base + MTK_PPE_MIB_CACHE_CTL);
	writel(MTK_PPE_MIB_CFG_EN, base + MTK_PPE_MIB_CFG);
	if (readl(base + MTK_PPE_TB_BASE) != lower_32_bits(p->phys) ||
	    readl(base + MTK_PPE_TB_CFG) != cfg ||
	    readl(base + MTK_PPE_MIB_TB_BASE) != lower_32_bits(p->mib_phys)) {
		writel(0, base + MTK_PPE_MIB_CFG);
		dev_warn(eth->dev, "PPE0 register mismatch, using software forwarding\n");
		return;
	}
	writel(MTK_PPE_CACHE_CTL_EN, base + MTK_PPE_CACHE_CTL);
	writel(MTK_PPE_GLO_CFG_EN | MTK_PPE_GLO_CFG_TSID_EN | BIT(20) |
	       MTK_PPE_GLO_CFG_IP4_L4_CS_DROP | MTK_PPE_GLO_CFG_IP4_CS_DROP |
	       MTK_PPE_GLO_CFG_FLOW_DROP_UPDATE,
	       base + MTK_PPE_GLO_CFG);
	spin_lock_bh(&eth->page_lock);
	memset(p->path, 0, sizeof(p->path));
	p->returned = p->collisions = p->discarded = 0;
	p->bridge_submitted = 0;
	p->probe_rx = false;
	p->probe_rxd4 = 0;
	p->running = !!(readl(base + MTK_PPE_GLO_CFG) & MTK_PPE_GLO_CFG_EN);
	spin_unlock_bh(&eth->page_lock);
}

void mt6890_ppe_stop(struct mtk_eth *eth)
{
	struct rg_ppe *p = eth->rg_ppe;
	u32 val;

	if (!p || !p->running)
		return;
	spin_lock_bh(&eth->page_lock);
	p->running = false;
	spin_unlock_bh(&eth->page_lock);
	writel(0, p->base + MTK_PPE_GLO_CFG);
	if (readl_poll_timeout(p->base + MTK_PPE_GLO_CFG, val,
			       !(val & MTK_PPE_GLO_CFG_BUSY), 20, 100000))
		dev_warn(eth->dev, "PPE0 stop timeout\n");
	writel(MTK_PPE_CACHE_CTL_CLEAR, p->base + MTK_PPE_CACHE_CTL);
	writel(0, p->base + MTK_PPE_CACHE_CTL);
	writel(0, p->base + MTK_PPE_MIB_CFG);
}

static struct rg_tuple rg_key4(const struct flow_offload_tuple *t)
{
	return (struct rg_tuple) {
		.src = ntohl(t->src_v4.s_addr), .dst = ntohl(t->dst_v4.s_addr),
		.ports = (u32)ntohs(t->src_port) << 16 | ntohs(t->dst_port),
	};
}

static void rg_key6(struct rg_tuple6 *key, const struct in6_addr *src,
		    const struct in6_addr *dst, u32 ports)
{
	int i;

	for (i = 0; i < 4; i++) {
		key->src[i] = ntohl(src->s6_addr32[i]);
		key->dst[i] = ntohl(dst->s6_addr32[i]);
	}
	key->ports = ports;
}

static unsigned int rg_flow_key(const struct flow_offload_tuple *t, union rg_key *key)
{
	if (t->l3proto == AF_INET6) {
		rg_key6(&key->v6, &t->src_v6, &t->dst_v6,
			(u32)ntohs(t->src_port) << 16 | ntohs(t->dst_port));
		return rg_hash6(&key->v6);
	}
	key->v4 = rg_key4(t);
	return rg_hash(key->v4);
}

static bool rg_key_matches(const struct rg_foe *row, const union rg_key *key,
			   bool ipv6, bool hit)
{
	if (ipv6)
		return !memcmp(&row->v6.orig, &key->v6, sizeof(key->v6));
	return rg_same(hit ? row->translated : row->orig, key->v4);
}

static int rg_bind(struct mtk_eth *eth, const struct flow_offload_tuple *t,
		   const struct flow_offload_tuple *other, unsigned int port,
		   const u8 *dest, const u8 *src)
{
	struct rg_ppe *p = eth->rg_ppe;
	bool ipv6 = t->l3proto == AF_INET6;
	unsigned int ways = ipv6 ? RG_FOE_IPV6_WAYS : RG_FOE_WAYS;
	union rg_key key;
	unsigned int index = rg_flow_key(t, &key), i;
	struct rg_foe entry;
	int free = -1;

	for (i = index; i < index + ways; i++) {
		struct rg_slot *s = &p->slots[i];

		if (s->owner == t)
			return i;
		/* Misses identify their owner by key, not by RX index. The
		 * quarantine must therefore cover every way for that key.
		 * An unsubmitted entry cannot have a return in flight. */
		if (!s->owner && (!s->submitted || time_after_eq(jiffies, s->reuse_after))) {
			if (free < 0)
				free = i;
			continue;
		}
		/* A hardware key has no input ifindex. Never alias two sessions. */
		if (s->ipv6 == ipv6 && s->l4proto == t->l4proto &&
		    rg_key_matches(&p->table[i], &key, ipv6, false))
			return -1;
	}
	/* Existing owners can keep forwarding. A new owner cannot submit a
	 * probe yet, so avoid occupying a way and flushing the entire cache.
	 */
	if (p->path[ipv6][!!port].testing)
		return -1;
	if (free < 0) {
		p->collisions++;
		return -1;
	}
	if (ipv6) {
		if (!rg_encode6(&entry, &key.v6, t->l4proto, port, dest, src))
			return -1;
	} else if (!rg_encode(&entry, key.v4, rg_key4(other), t->l4proto, port, dest, src)) {
		return -1;
	}
	rg_publish(eth, &p->table[free], entry);
	p->slots[free] = (struct rg_slot) {
		.owner = t, .ingress = t->iifidx, .egress = other->iifidx,
		.l4proto = t->l4proto, .ipv6 = ipv6,
	};
	return free;
}

void mt6890_ppe_forget(struct flow_offload *flow)
{
	struct mtk_mac *mac;
	struct mtk_eth *eth;
	struct rg_ppe *p;
	bool ipv6 = flow->tuplehash[0].tuple.l3proto == AF_INET6;
	bool cleared = false;
	int dir;

	if (flow->type != NF_FLOW_OFFLOAD_ROUTE ||
	    (!ipv6 && flow->tuplehash[0].tuple.l3proto != AF_INET))
		return;
	rcu_read_lock();
	mac = mt6890_ppe_mac(dev_get_by_index_rcu(nf_ct_net(flow->ct),
						flow->tuplehash[0].tuple.iifidx));
	if (!mac || !mac->hw->rg_ppe)
		goto out;
	eth = mac->hw;
	p = eth->rg_ppe;
	spin_lock_bh(&eth->page_lock);
	for (dir = 0; p->running && dir < 2; dir++) {
		const struct flow_offload_tuple *t = &flow->tuplehash[dir].tuple;
		union rg_key key;
		unsigned int first = rg_flow_key(t, &key), i;
		unsigned int ways = ipv6 ? RG_FOE_IPV6_WAYS : RG_FOE_WAYS;
		struct rg_path *d = &p->path[ipv6][dir];

		for (i = first; i < first + ways; i++) {
			if (p->slots[i].owner != t)
				continue;
			WRITE_ONCE(p->table[i].ib1, 0);
			dma_wmb();
			if (d->index == i)
				d->active = false;
			if (d->pending == i)
				d->testing = false;
			p->slots[i].owner = NULL;
			p->slots[i].reuse_after = jiffies + HZ;
			cleared = true;
		}
	}
	if (cleared)
		rg_cache_clear(p);
	spin_unlock_bh(&eth->page_lock);
out:
	rcu_read_unlock();
}
EXPORT_SYMBOL_GPL(mt6890_ppe_forget);

/* One outstanding probe per direction. A different flow must not inherit
 * another slot's MIB delta or a translated return from a previous dial. */
static bool rg_probe_ok(struct rg_ppe *p, bool ipv6, int dir)
{
	struct rg_path *d = &p->path[ipv6][dir];
	struct rg_slot *pending;
	u64 hits;

	if (d->failed)
		return false;
	if (!d->testing || time_before(jiffies, d->probe))
		return true;
	pending = &p->slots[d->pending];
	d->testing = false;
	if (!pending->owner || pending->submitted != 1 ||
	    !rg_packets(p, d->pending, &hits) ||
	    hits != ((pending->base + 1) & GENMASK_ULL(39, 0)) ||
	    pending->translated != (dir ? 0 : 1)) {
		d->failed = true;
		return false;
	}
	pending->online = true;
	return true;
}

static bool rg_ready(struct rg_ppe *p, bool ipv6, int dir, int index)
{
	struct rg_path *d = &p->path[ipv6][dir];
	struct rg_slot *s = &p->slots[index];

	if (s->missed)
		return false;
	if (s->online)
		return true;
	if (d->testing || s->submitted)
		return false;
	if (!rg_packets(p, index, &s->base))
		d->failed = true;
	return !d->failed;
}

static void rg_sent(struct rg_ppe *p, bool ipv6, int dir, int index)
{
	struct rg_path *d = &p->path[ipv6][dir];

	if (!p->slots[index].submitted++) {
		d->testing = true;
		d->pending = index;
		d->probe = jiffies + HZ / 4;
	}
	d->submitted++;
	d->active = true;
	d->index = index;
}

/* nft ingress runs under RCU, before br_handle_frame turns a unicast
 * addressed to the bridge into PACKET_HOST. Only admit that exact peer
 * and master pair from the reverse route on the current LAN member.
 */
static bool rg_ingress_ok(const struct sk_buff *skb, int dir,
			  const struct flow_offload_tuple *down)
{
	const struct nf_br_utils *utils;
	struct net_device *br;

	if (skb->pkt_type == PACKET_HOST)
		return true;
	if (!IS_REACHABLE(CONFIG_BRIDGE) || dir != FLOW_OFFLOAD_DIR_ORIGINAL ||
	    skb->pkt_type != PACKET_OTHERHOST || !down->bridge_path ||
	    !netif_is_bridge_port(skb->dev) ||
	    !ether_addr_equal(eth_hdr(skb)->h_source, down->out.h_dest) ||
	    !ether_addr_equal(eth_hdr(skb)->h_dest, down->out.h_source))
		return false;

	br = netdev_master_upper_dev_get_rcu(skb->dev);
	if (!br || !netif_is_bridge_master(br) || !netif_running(br) ||
	    !ether_addr_equal(br->dev_addr, down->out.h_source) ||
	    br_vlan_enabled(br) || br_port_flag_is_set(skb->dev, BR_PORT_LOCKED))
		return false;
	utils = rcu_dereference(nf_br_utils_hook);
	return utils && utils->fdb_valid_dst(skb->dev, down->out.h_dest, 0);
}

/* Preserve the input frame for nft if QDMA refuses submission. */
static bool rg_queue_flow(struct net_device *lan, struct sk_buff *skb)
{
	const unsigned int extra = sizeof(rg_probe_tag);
	struct sk_buff *out = skb;
	u8 *mac;

	if (skb_headroom(skb) < ETH_HLEN + extra || skb_header_cloned(skb) ||
	    skb_shared(skb)) {
		out = skb_copy_expand(skb, ETH_HLEN + extra, 0, GFP_ATOMIC);
		if (!out)
			return false;
	}
	mac = skb_push(out, extra) - ETH_HLEN;
	memmove(mac, mac + extra, 2 * ETH_ALEN);
	memcpy(mac + 2 * ETH_ALEN, rg_probe_tag, extra);
	if (mt6890_ppe_queue(lan, out)) {
		if (out != skb)
			consume_skb(skb);
		return true;
	}
	if (out == skb) {
		memmove(mac + extra, mac, 2 * ETH_ALEN);
		skb_pull(skb, extra);
	} else {
		kfree_skb(out);
	}
	return false;
}

/* Both callers have the network header at skb->data. Only complete TCP/UDP
 * headers at their fixed IP offset can be submitted or attributed to a row.
 */
static unsigned int rg_transport(const struct sk_buff *skb, __be16 ethertype, u8 *proto)
{
	unsigned int offset;

	if (ethertype == htons(ETH_P_IPV6)) {
		const struct ipv6hdr *ip = ipv6_hdr(skb);

		offset = sizeof(*ip);
		if (skb_headlen(skb) < offset || ip->version != 6 ||
		    ntohs(ip->payload_len) + offset != skb->len)
			return 0;
		*proto = ip->nexthdr;
	} else if (ethertype == htons(ETH_P_IP)) {
		const struct iphdr *ip = ip_hdr(skb);

		offset = sizeof(*ip);
		if (skb_headlen(skb) < offset || ip->version != 4 ||
		    ip->ihl != 5 || ip_is_fragment(ip) || ntohs(ip->tot_len) != skb->len)
			return 0;
		*proto = ip->protocol;
	} else {
		return 0;
	}

	if (*proto == IPPROTO_TCP && skb_headlen(skb) >= offset + sizeof(struct tcphdr))
		return offset;
	if (*proto == IPPROTO_UDP && skb_headlen(skb) >= offset + sizeof(struct udphdr))
		return offset;
	return 0;
}

bool mt6890_ppe_xmit(struct flow_offload *flow, int dir, struct sk_buff *skb, bool account)
{
	const struct flow_offload_tuple *up = &flow->tuplehash[0].tuple;
	const struct flow_offload_tuple *down = &flow->tuplehash[1].tuple;
	struct net *net = dev_net(skb->dev);
	struct net_device *wan, *lan;
	struct mtk_mac *mac;
	struct mtk_eth *eth;
	struct rg_ppe *p;
	bool bridge = skb->pkt_type == PACKET_OTHERHOST;
	bool ipv6 = up->l3proto == AF_INET6;
	unsigned int offset;
	u8 proto;
	int index;
	bool sent = false;

	if (dir == FLOW_OFFLOAD_DIR_ORIGINAL)
		pr_info_once("PPE0 nft up: xmit=%u/%u srcnat=%u dstnat=%u bridge=%u pkt_type=%u mac_len=%u flags=%u/%u/%u/%u\n",
			     up->xmit_type, down->xmit_type, !!test_bit(NF_FLOW_SNAT, &flow->flags),
			     !!test_bit(NF_FLOW_DNAT, &flow->flags), down->bridge_path,
			     skb->pkt_type, skb->mac_len,
			     skb_is_gso(skb), skb_is_nonlinear(skb), !!skb->mark, !!skb->priority);
	else
		pr_info_once("PPE0 nft down: mac_len=%u flags=%u/%u/%u/%u\n",
			     skb->mac_len, skb_is_gso(skb), skb_is_nonlinear(skb),
			     !!skb->mark, !!skb->priority);

	if (!net_eq(net, &init_net) || flow->type != NF_FLOW_OFFLOAD_ROUTE ||
	    (!ipv6 && up->l3proto != AF_INET) || down->l3proto != up->l3proto ||
	    !!test_bit(NF_FLOW_SNAT, &flow->flags) == ipv6 ||
	    test_bit(NF_FLOW_DNAT, &flow->flags) || flow->priority ||
	    up->xmit_type != FLOW_OFFLOAD_XMIT_NEIGH ||
	    down->xmit_type != FLOW_OFFLOAD_XMIT_DIRECT ||
	    up->ifidx != down->iifidx || down->out.hw_ifidx != up->iifidx ||
	    down->out.ifidx != up->iifidx || up->encap_num || down->encap_num ||
	    up->in_vlan_ingress || down->in_vlan_ingress || down->bridge_vlan ||
	    !is_valid_ether_addr(down->out.h_dest) || !is_valid_ether_addr(down->out.h_source) ||
	    skb->protocol != (ipv6 ? htons(ETH_P_IPV6) : htons(ETH_P_IP)) ||
	    skb->mark || skb->priority || skb_is_gso(skb) || skb_is_nonlinear(skb) ||
	    skb->ip_summed == CHECKSUM_PARTIAL || skb_vlan_tag_present(skb) ||
	    skb_headroom(skb) < ETH_HLEN || skb_mac_header(skb) != skb->data - ETH_HLEN ||
	    eth_hdr(skb)->h_proto != skb->protocol || skb_network_offset(skb) ||
	    skb->len > ETH_DATA_LEN || skb->len < ETH_ZLEN - ETH_HLEN)
		return false;
	offset = rg_transport(skb, skb->protocol, &proto);
	if (!offset || proto != up->l4proto ||
	    (ipv6 ? (ipv6_hdr(skb)->hop_limit <= 1 || ipv6_get_dsfield(ipv6_hdr(skb))) :
		    ip_hdr(skb)->tos))
		return false;
	if (proto == IPPROTO_TCP) {
		const struct tcphdr *th = (const void *)(skb->data + offset);

		if (th->syn || th->fin || th->rst || !th->ack)
			return false;
	} else if (!((const struct udphdr *)(skb->data + offset))->check) {
		return false;
	}
	lan = dev_get_by_index_rcu(net, up->iifidx);
	wan = dev_get_by_index_rcu(net, down->iifidx);
	mac = mt6890_ppe_mac(lan);
	if (!mac || !mt6890_ccmni_rawip(wan) || skb->dev != (dir ? wan : lan) ||
	    !netif_running(wan) || !netif_carrier_ok(wan) ||
	    !netif_running(lan) || !netif_carrier_ok(lan) ||
	    skb->len > READ_ONCE(wan->mtu) || skb->len > READ_ONCE(lan->mtu) ||
	    !rg_ingress_ok(skb, dir, down))
		return false;

	eth = mac->hw;
	p = eth->rg_ppe;
	if (!p || !READ_ONCE(p->enabled))
		return false;
	spin_lock_bh(&eth->page_lock);
	if (!p->enabled || p->diagnostic || !p->running || test_bit(MTK_RESETTING, &eth->state) ||
	    test_bit(NF_FLOW_TEARDOWN, &flow->flags) || test_bit(NF_FLOW_CLOSING, &flow->flags) ||
	    rcu_access_pointer(eth->prog) || !netif_running(lan) || !netif_running(wan) ||
	    !rg_probe_ok(p, ipv6, dir))
		goto out;
	index = rg_bind(eth, &flow->tuplehash[dir].tuple, &flow->tuplehash[!dir].tuple,
			dir ? mac->id + 1 : 0,
			dir ? down->out.h_dest : down->out.h_source,
			dir ? down->out.h_source : down->out.h_dest);
	if (index < 0 || !rg_ready(p, ipv6, dir, index))
		goto out;
	if (ipv6 && !p->slots[index].submitted)
		p->slots[index].probe_hop_limit = ipv6_hdr(skb)->hop_limit;
	if (rg_queue_flow(lan, skb)) {
		if (bridge)
			p->bridge_submitted++;
		p->slots[index].accounted = account;
		rg_sent(p, ipv6, dir, index);
		sent = true;
	}
out:
	spin_unlock_bh(&eth->page_lock);
	return sent;
}
EXPORT_SYMBOL_GPL(mt6890_ppe_xmit);

/* Only QDMA/ADMA returns reach this function. Never trust a tag on a wire
 * packet. A matched miss returns to ingress and retires this flow direction.
 */
void mt6890_ppe_rx(struct mtk_eth *eth, struct sk_buff *skb, u32 rxd4)
{
	struct rg_ppe *p = eth->rg_ppe;
	struct net_device *dev = NULL;
	unsigned int reason = rg_reason(rxd4);
	bool hit = reason == MTK_PPE_CPU_REASON_HIT_BIND_FORCE_CPU;
	struct rg_path *path;
	union rg_key key;
	__be16 ethertype;
	bool ipv6;
	u8 proto;
	u32 ports;
	unsigned int offset, i, first, end;

	rcu_read_lock();
	spin_lock(&eth->page_lock);
	if (!IS_ENABLED(RG500L_PPE_RESIDENT) && p->diagnostic) {
		bool vlan = skb->len == sizeof(rg_probe_frame) + sizeof(rg_probe_tag);
		bool echo = p->running && p->probed && !p->queued &&
			    (rg_source(rxd4) == 0 || rg_source(rxd4) == 5) &&
			    skb_headlen(skb) == skb->len && !skb_vlan_tag_present(skb) &&
			    rg_probe_matches(rg_probe_frame, vlan, skb->data, skb->len);

		if (p->running && p->queued && !p->translate_rx) {
			p->translate_rx = true;
			p->translate_rxd4 = rxd4;
			p->translated = skb->len == skb_headlen(skb) &&
				(p->prebound ? !skb_vlan_tag_present(skb) : !vlan) &&
				rg_probe_hit(p->bound_slot, rxd4, vlan, skb->data, skb->len);
			p->translate_vlan = p->translated && vlan;
		} else if (echo && vlan == p->probe_vlan && !p->probe_rx) {
			p->probe_rx = true;
			p->probe_rxd4 = rxd4;
		} else {
			/* Report an exact copy with the other framing separately. It
			 * still fails the selected sample and cannot authorize a bind. */
			if (echo && vlan != p->probe_vlan && !p->other_rx) {
				p->other_rx = true;
				p->other_rxd4 = rxd4;
			}
			p->discarded++;
			p->drop_rxd4 = rxd4;
		}
		spin_unlock(&eth->page_lock);
		rcu_read_unlock();
		dev_kfree_skb_any(skb);
		return;
	}
	if (!p->running || skb_headlen(skb) < 2 * ETH_ALEN + sizeof(rg_probe_tag))
		goto drop;
	/* A miss returns the original tagged frame. Remove our internal
	 * tag before restoring the Ethernet header for software ingress. */
	if (!memcmp(skb->data + 2 * ETH_ALEN, rg_probe_tag, sizeof(rg_probe_tag))) {
		if (skb_headlen(skb) < VLAN_ETH_HLEN)
			goto drop;
		memmove(skb->data + VLAN_HLEN, skb->data, 2 * ETH_ALEN);
		skb_pull(skb, VLAN_HLEN);
	}
	skb_reset_mac_header(skb);
	ethertype = eth_hdr(skb)->h_proto;
	skb_pull(skb, ETH_HLEN);
	skb_reset_network_header(skb);
	offset = rg_transport(skb, ethertype, &proto);
	if (!offset)
		goto drop;
	ports = get_unaligned_be32(skb->data + offset);
	ipv6 = ethertype == htons(ETH_P_IPV6);
	if (ipv6) {
		const struct ipv6hdr *ip = ipv6_hdr(skb);

		rg_key6(&key.v6, &ip->saddr, &ip->daddr, ports);
	} else {
		key.v4.src = ntohl(ip_hdr(skb)->saddr);
		key.v4.dst = ntohl(ip_hdr(skb)->daddr);
		key.v4.ports = ports;
	}
	if (hit) {
		first = rg_index(rxd4);
		end = first + 1;
	} else if (ipv6) {
		first = rg_hash6(&key.v6);
		end = first + RG_FOE_IPV6_WAYS;
	} else {
		first = rg_hash(key.v4);
		end = first + RG_FOE_WAYS;
	}
	for (i = first; i < end; i++) {
		struct rg_slot *s = &p->slots[i];
		struct rg_foe *e = &p->table[i];
		int dir;

		if (!s->owner || !s->submitted || s->ipv6 != ipv6 || s->l4proto != proto ||
		    !rg_key_matches(e, &key, ipv6, hit))
			continue;
		dir = !!((ipv6 ? e->v6.ib2 : e->ib2) & MTK_FOE_IB2_DEST_PORT);
		if (hit && dir)
			goto drop;
		dev = dev_get_by_index_rcu(&init_net, hit ? s->egress : s->ingress);
		if (!dev || !netif_running(dev) || !netif_carrier_ok(dev) ||
		    ((hit || dir) ? !mt6890_ccmni_rawip(dev) : !mt6890_ppe_mac(dev)))
			goto drop;
		/* Keep the descriptor paired with its owner, even when a later
		 * submission has already changed the MIB slot. On fallback the
		 * owner was found by key, never by trusting the RX index.
		 */
		path = &p->path[ipv6][dir];
		path->rxd4 = rxd4;
		path->matched_slot = i;
		path->rx_valid = true;
		if (hit) {
			if (ipv6 && !s->translated)
				s->return_hop_limit = ipv6_hdr(skb)->hop_limit;
			s->translated++;
			p->returned++;
		} else {
			/* Only the trusted internal return with a matching owner
			 * can mark this packet. It still follows normal routing. */
			skb->rg_ppe_accounted = s->accounted;
			path->fallback++;
			if (reason == MTK_PPE_CPU_REASON_UN_HIT) {
				path->misses++;
				s->online = false;
				s->missed = true;
				if (path->testing && path->pending == i)
					path->testing = false;
			} else {
				path->failed = true;
			}
		}
		break;
	}
	if (!dev)
		goto drop;
	spin_unlock(&eth->page_lock);
	skb->dev = dev;
	skb->protocol = ethertype;
	skb->pkt_type = PACKET_HOST;
	skb_set_transport_header(skb, offset);
	if (hit)
		dev_queue_xmit(skb);
	else {
		if (mt6890_ppe_mac(dev))
			eth_skb_pkt_type(skb, dev);
		netif_receive_skb(skb);
	}
	rcu_read_unlock();
	return;

drop:
	p->discarded++;
	p->drop_rxd4 = rxd4;
	spin_unlock(&eth->page_lock);
	rcu_read_unlock();
	dev_kfree_skb_any(skb);
}
