// SPDX-License-Identifier: GPL-2.0-only
/* No device or MMIO. Validate the trial's actual sysfs and skb handling. */
#include <linux/etherdevice.h>
#include <linux/if_vlan.h>
#include <linux/ip.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/rtnetlink.h>
#include "mt6890_probe.h"
#include "ppe-types.h"

struct mtk_eth {
	struct rg_ppe *rg_ppe;
	struct net_device *netdev[1];
	spinlock_t page_lock;
	struct bpf_prog __rcu *prog;
	unsigned long state;
};

enum { MTK_RESETTING };
static struct mtk_eth test;
static struct rg_ppe p;
static struct sk_buff *queued;
static u64 packets;
static bool counter_ok = true;
static bool accept = true;
/* The simulated MIB window is bound independently of the driver's choice. */
static unsigned int slot = 18658;

static bool rg_packets(struct rg_ppe *ppe, u16 index, u64 *count)
{
	if (ppe != &p || index != slot || !counter_ok)
		return false;
	*count = packets;
	return true;
}

static u32 mtk_r32(struct mtk_eth *eth, u32 offset)
{
	return eth == &test && offset == 0x10 ? 0xdec01234 : 0;
}

static bool mt6890_ppe_queue(struct net_device *dev, struct sk_buff *skb)
{
	unsigned int tag_len = skb->protocol == htons(ETH_P_8021Q) ? VLAN_HLEN : 0;

	if (queued || !accept || dev != test.netdev[0] || skb_vlan_tag_present(skb) ||
	    (!tag_len && skb->protocol != htons(ETH_P_IP)) ||
	    skb->len + ETH_HLEN != sizeof(rg_probe_frame) + tag_len ||
	    skb_network_offset(skb) != tag_len || ip_hdr(skb)->ihl != 5 ||
	    skb_transport_offset(skb) != tag_len + sizeof(struct iphdr))
		return false;
	skb_push(skb, ETH_HLEN);
	queued = skb;
	return true;
}

static void rg_cache_clear(struct rg_ppe *p)
{
	(void)p;
}

#include "ppe-handlers.h"

#define CHECK(ok) do { if (!(ok)) { pr_err("RG-PPE-FAIL line %d\n", __LINE__); return -EINVAL; } } while (0)
static void deliver(u32 desc)
{
	local_bh_disable();
	test_rx(&test, queued, desc);
	local_bh_enable();
	queued = NULL;
}

#define SEND(s) rg_ppe_probe_store(dev, NULL, s, strlen(s))

static int exercise_static(struct device *dev, char *buf, const char *mode)
{
	const u32 hit = 0x202d88e0; /* source 5, bound to CPU, slot 18656 */
	struct sk_buff *duplicate = NULL;
	struct rg_foe *entry;
	int i;

	slot = 18656; /* independent result from the factory get_hash_ipv4 */
	entry = &p.table[slot];
	CHECK(SEND("bind-vlan\n") == -EPERM);
	p.diagnostic = true;
	p.running = true;
	CHECK(SEND("bind-vlan 18659\n") == -EINVAL);
	p.table[RG_FOE_COUNT-1].ib1 = 1U << 28;
	CHECK(SEND("bind-vlan\n") == -EBUSY && !entry->ib1 && !queued);
	p.table[RG_FOE_COUNT-1].ib1 = 0;
	counter_ok = false;
	CHECK(SEND("bind-vlan\n") < 0 && !p.bound && !queued);
	counter_ok = true;
	packets = (1ULL << 40) - 1;
	if (!strcmp(mode, "noqueue")) {
		accept = false;
		CHECK(SEND("bind-vlan\n") == -EIO && !entry->ib1 && !queued);
		accept = true;
		CHECK(SEND("bind-vlan\n") == -EBUSY && SEND("learn\n") == -EBUSY);
		CHECK(rg_ppe_verify_show(dev, NULL, buf) < 0);
		pr_notice("RG-STATIC-ROLLBACK\n");
		return 0;
	}
	CHECK(SEND("bind-vlan\n") == 10 && queued && queued->len == 70);
	CHECK(rg_probe_matches(rg_probe_frame, 1, queued->data, queued->len));
	CHECK(entry->ib1 == 0xe1401234 && entry->ib2 == 0x400 && rg_same(entry->orig, rg_probe_key));
	CHECK(entry->translated.src == 0xcb007109 && entry->translated.ports == 0x9c40829a);
	for (i = 1; i < RG_FOE_WAYS; i++)
		CHECK(!p.table[slot+i].ib1);
	CHECK(SEND("learn\n") < 0 && SEND("learn-vlan\n") < 0 &&
	      SEND("translate\n") < 0 && SEND("bind-vlan\n") < 0);
	CHECK(rg_ppe_probe_show(dev, NULL, buf) == -ENODATA);
	CHECK(rg_ppe_verify_show(dev, NULL, buf) > 0);
	pr_notice("RG-STATIC-WAIT %s", buf);

	/* Inject translated bytes even for the miss. Bytes and a counter
	 * advance must never compensate for a non-bound descriptor. */
	memcpy(queued->data + VLAN_ETH_HLEN, rg_probe_result + ETH_HLEN,
	       sizeof(rg_probe_result) - ETH_HLEN);
	if (!strcmp(mode, "strip")) {
		memmove(queued->data + VLAN_HLEN, queued->data, 2 * ETH_ALEN);
		skb_pull(queued, VLAN_HLEN);
	}
	if (!strcmp(mode, "keep")) {
		duplicate = skb_copy(queued, GFP_KERNEL);
		CHECK(duplicate);
	}
	deliver(!strcmp(mode, "miss") ? 0x202b48e3 : hit);
	CHECK(rg_ppe_verify_show(dev, NULL, buf) > 0);
	pr_notice("RG-STATIC-STILL %s", buf);
	packets = 0; /* 40-bit wrap, exactly one packet in the selected way */
	CHECK(rg_ppe_verify_show(dev, NULL, buf) > 0);
	pr_notice("RG-STATIC-RESULT %s", buf);
	if (duplicate) {
		queued = duplicate;
		deliver(hit);
		CHECK(rg_ppe_verify_show(dev, NULL, buf) > 0);
		pr_notice("RG-STATIC-EXTRA %s", buf);
	}
	return 0;
}

static int exercise(struct device *dev, char *buf)
{
	const u32 miss = 5U << 19 | 13U << 14 | 3;
	const u32 hit = 5U << 19 | 22U << 14 | 1U << 29 | (slot & 0x3fff);
	struct rg_foe *e = p.table + slot;
	bool vlan = of_property_present(of_chosen, "rg500l,test-probe-vlan");
	bool stripped = of_property_present(of_chosen, "rg500l,test-strip-vlan");
	const char *learn = vlan ? "learn-vlan\n" : "learn\n";
	const char *mode;

	if (!of_property_read_string(of_chosen, "rg500l,test-static-probe", &mode))
		return exercise_static(dev, buf, mode);

	CHECK(SEND(learn) == -EPERM);
	p.diagnostic = true;
	p.running = true;
	CHECK(SEND("translate\n") < 0 && SEND("learn X") < 0 && SEND("learn-vlan 8\n") < 0);
	e->orig = rg_probe_key;
	e->ib1 = 0x5000000a;
	CHECK(SEND(learn) == -EBUSY && !p.probed && !queued);
	memset(e, 0, sizeof(*e));
	accept = false;
	CHECK(SEND(learn) < 0 && !p.probed && !queued);
	accept = true;
	CHECK(SEND(learn) == strlen(learn) && queued);
	CHECK(SEND("learn\n") < 0 && SEND("learn-vlan\n") < 0 &&
	      SEND("translate\n") < 0 && SEND("bind-vlan\n") < 0);
	if (vlan) {
		CHECK(queued->len == 70 && !memcmp(queued->data, rg_probe_frame, 12) &&
		      !memcmp(queued->data + 12, "\x81\x00\x00\x07", 4) &&
		      !memcmp(queued->data + 16, rg_probe_frame + 12, 54));
		if (stripped) {
			memmove(queued->data + VLAN_HLEN, queued->data, 2 * ETH_ALEN);
			skb_pull(queued, VLAN_HLEN);
		}
	} else {
		CHECK(queued->len == sizeof(rg_probe_frame) &&
		      !memcmp(queued->data, rg_probe_frame, sizeof(rg_probe_frame)));
	}
	deliver(miss);
	if (stripped) {
		CHECK(!p.probe_rx && p.discarded == 1 && SEND("translate\n") < 0);
		CHECK(rg_ppe_probe_show(dev, NULL, buf) > 0);
		pr_notice("RG-STRIPPED %s", buf);
		return 0;
	}
	CHECK(p.probe_rx && !p.discarded && SEND("translate\n") < 0);
	e->orig = rg_probe_key;
	e->ib1 = 0x5000000a;
	p.table[0] = *e;
	CHECK(SEND("translate\n") < 0 && !p.bound);
	p.table[0].ib1 = 0;
	CHECK(rg_ppe_probe_show(dev, NULL, buf) > 0);
	pr_notice("RG-LEARN %s", buf);
	if (vlan) {
		CHECK(SEND("translate\n") < 0 && !p.bound && !queued);
		CHECK(SEND("learn\n") < 0 && SEND("learn-vlan\n") < 0);
		return 0;
	}
	counter_ok = false;
	CHECK(SEND("translate\n") < 0 && !p.bound);
	counter_ok = true;
	packets = 51;
	CHECK(SEND("translate\n") == 10 && queued && !memcmp(queued->data, rg_probe_frame, 66));
	CHECK(e->ib1 == 0xe1401234 && e->ib2 == 0x400);
	CHECK(e->translated.src == 0xcb007109 && e->translated.ports == 0x9c40829a);
	CHECK(SEND("translate\n") < 0 && SEND("learn\n") < 0);
	CHECK(rg_ppe_verify_show(dev, NULL, buf) > 0);
	pr_notice("RG-WAIT %s", buf);
	memcpy(queued->data, rg_probe_result, sizeof(rg_probe_result));
	deliver(hit);
	CHECK(p.translated && !p.discarded);
	CHECK(rg_ppe_verify_show(dev, NULL, buf) > 0);
	pr_notice("RG-STILL %s", buf);
	packets++;
	CHECK(rg_ppe_verify_show(dev, NULL, buf) > 0);
	pr_notice("RG-RESULT %s", buf);
	/* A fresh fixture with a failed enqueue may not rebind the same row. */
	p.bound = p.queued = false;
	e->ib1 = 0x5000000a;
	accept = false;
	CHECK(SEND("translate\n") == -EIO && !e->ib1 && !p.queued && !queued);
	CHECK(SEND("translate\n") < 0 && rg_ppe_verify_show(dev, NULL, buf) < 0);
	return 0;
}

static int __init run(void)
{
	struct net_device *dev;
	char *buf;
	int result;

	if (!of_machine_is_compatible("linux,dummy-virt"))
		return -ENODEV;
	dev = alloc_etherdev(0);
	p.table = kvcalloc(RG_FOE_COUNT, sizeof(*p.table), GFP_KERNEL);
	buf = (char *)get_zeroed_page(GFP_KERNEL);
	CHECK(dev && p.table && buf);
	test.netdev[0] = dev;
	test.rg_ppe = &p;
	spin_lock_init(&test.page_lock);
	dev_set_drvdata(&dev->dev, &test);
	set_bit(__LINK_STATE_START, &dev->state);
	set_bit(__LINK_STATE_PRESENT, &dev->state);
	result = exercise(&dev->dev, buf);
	clear_bit(__LINK_STATE_START, &dev->state);
	kfree_skb(queued);
	free_netdev(dev);
	free_page((unsigned long)buf);
	kvfree(p.table);
	if (!result)
		pr_notice("RG-PPE-PASS\n");
	return result;
}
module_init(run);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Isolated PPE trial protocol check");
