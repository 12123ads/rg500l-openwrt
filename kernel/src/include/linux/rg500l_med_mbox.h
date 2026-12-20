/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_MED_MBOX_H
#define RG500L_MED_MBOX_H

#include <linux/interrupt.h>
#include <linux/io.h>
#include <linux/irq.h>
#include <linux/of_irq.h>
#include <linux/platform_device.h>
#include <linux/workqueue.h>
#include "rg500l_med_link.h"
#include "rg500l_med_pool.h"

/* MBOX2 only. A permanent platform owner provides the exclusive mappings
 * after bringing up the remote and transport clock. claim_idle() must
 * independently prove exclusive ownership of both quiescent engines.
 * grant_fe() checks the exclusive lease again before FE programming.
 * This interface has no userspace entry and never starts or resets the MCU. */
struct rg_med_mailbox {
	struct rg_med_owner owner;
	struct rg_med_pool pool;
	struct device *dma_dev;
	int (*claim_idle)(void);
	int (*grant_fe)(void);
	spinlock_t *fe_lock;
	void __iomem *base, *set, *clr, *fe;
	int irq;
	spinlock_t lock;
	struct work_struct fault;
	bool failed, stop_posted;
};

static inline bool rg_med_fe_ready(const struct rg_med_mailbox *box)
{
	const struct rg_med_dma_state state = {
		.tx = readl(box->fe + 0x4000), .ntx = readl(box->fe + 0x4004),
		.rx = readl(box->fe + 0x4100), .nrx = readl(box->fe + 0x4104),
		.fd = readl(box->fe + 0x4500), .nfd = readl(box->fe + 0x4504),
		.mdma_cfg = readl(box->fe + 0x4204), .fdma_cfg = readl(box->fe + 0x4604),
		.route = readl(box->fe + 0x124),
	};

	return rg_med_dma_matches(&box->owner.layout, &state);
}

/* The network owner holds the dedicated FE lease for the full lifetime
 * of the channel. Serialize the shared route update with its register lock.
 * Never take over either engine from a running firmware instance. */
static inline int rg_med_fe_start(struct rg_med_mailbox *box)
{
	const struct rg_med_layout *layout = &box->owner.layout;
	void __iomem *fe = box->fe;
	unsigned long flags;
	u32 route;
	int rc = -EBUSY;

	if (box->pool.mapped != RG_MED_RX_COUNT || !box->fe_lock ||
	    !box->pool.dev || box->pool.dev != box->dma_dev)
		return -EINVAL;
	spin_lock_irqsave(box->fe_lock, flags);
	if (READ_ONCE(box->failed) || readl(fe + 0x4204) || readl(fe + 0x4604) ||
	    readl(fe + 0x4000) || readl(fe + 0x4100) || readl(fe + 0x4500) ||
	    readl(box->set) || readl(box->clr))
		goto out;
	route = readl(fe + 0x124);
	if (route == U32_MAX)
		goto out;

	/* fdma_init: block 4 consists of eight-byte records. */
	dma_wmb();
	writel(layout->block[4].base, fe + 0x4500);
	writel(RG_MED_FD_COUNT, fe + 0x4504);
	writel(0x40002004, fe + 0x4604);
	writel(RG_MED_FD_COUNT - 1, fe + 0x4508);
	writel(BIT(31), fe + 0x4628);
	writel(route | 0x1ac81004, fe + 0x124);

	/* fe_pdma_rx_dma_init, fe_pdma_tx_dma_init and set_fe_pdma_glo_cfg.
	 * The reset index register is a command, not a read-modify-write. */
	writel(layout->block[2].base, fe + 0x4100);
	writel(RG_MED_RX_COUNT, fe + 0x4104);
	writel(RG_MED_RX_COUNT - 1, fe + 0x4108);
	writel(BIT(16), fe + 0x4208);
	writel(BIT(16), fe + 0x4250);
	writel(BIT(16), fe + 0x4228);
	writel(layout->block[1].base, fe + 0x4000);
	writel(RG_MED_TX_COUNT, fe + 0x4004);
	writel(0, fe + 0x4008);
	writel(BIT(0), fe + 0x4208);
	rc = -EIO;
	if (readl(fe + 0x4000) != layout->block[1].base ||
	    readl(fe + 0x4100) != layout->block[2].base ||
	    readl(fe + 0x4004) != RG_MED_TX_COUNT || readl(fe + 0x4104) != RG_MED_RX_COUNT)
		goto out;
	writel(0x10804825, fe + 0x4204);
	if (rg_med_fe_ready(box))
		rc = 0;
out:
	spin_unlock_irqrestore(box->fe_lock, flags);
	return rc;
}

static inline int rg_med_post(struct rg_med_mailbox *box,
			      const struct rg_med_pin *pin, const u32 *data)
{
	unsigned long flags;
	unsigned int i;
	int rc = 0;

	if (!data || (pin != &rg_med_ready_pin && pin != &rg_med_stop_pin))
		return -EINVAL;
	spin_lock_irqsave(&box->lock, flags);
	if (box->failed)
		rc = -EIO;
	else if (readl(box->set) || (readl(box->clr) & BIT(rg_med_reply_pin.bit)))
		rc = -EBUSY;
	else if (pin == &rg_med_ready_pin &&
		 (box->pool.mapped != RG_MED_RX_COUNT || !rg_med_fe_ready(box)))
		rc = -ENODEV;
	else {
		for (i = 0; i < pin->length; i++)
			writel_relaxed(data[i], box->base + 4 * (pin->word + i));
		/* The original mtk_mbox_send orders the entire transmission
		 * before raising exactly one notification bit. */
		mb();
		writel(BIT(pin->bit), box->set);
		box->stop_posted = pin == &rg_med_stop_pin;
	}
	spin_unlock_irqrestore(&box->lock, flags);
	return rc;
}

static inline void rg_med_box_failure(struct work_struct *work)
{
	struct rg_med_mailbox *box = container_of(work, struct rg_med_mailbox, fault);

	rg_med_watchdog(&box->owner);
}

static inline irqreturn_t rg_med_box_interrupt(int irq, void *data)
{
	struct rg_med_mailbox *box = data;
	const struct rg_med_pin *rx = &rg_med_rx_pin, *reply = &rg_med_reply_pin;
	unsigned long flags;
	u32 status, packet[2], ack[2];

	if (irq != box->irq)
		return IRQ_NONE;
	spin_lock_irqsave(&box->lock, flags);
	if (box->failed) {
		spin_unlock_irqrestore(&box->lock, flags);
		return IRQ_HANDLED;
	}
	status = readl(box->clr);
	if (!status) {
		spin_unlock_irqrestore(&box->lock, flags);
		return IRQ_NONE;
	}
	if (status & ~(BIT(rx->bit) | BIT(reply->bit))) {
		/* A foreign pin invalidates the ownership assumption. Do not
		 * clear it or accept even a simultaneous stop response. */
		box->failed = true;
		spin_unlock_irqrestore(&box->lock, flags);
		disable_irq_nosync(irq);
		schedule_work(&box->fault);
		return IRQ_HANDLED;
	}
	if (status & BIT(rx->bit)) {
		packet[0] = readl(box->base + 4 * rx->word);
		packet[1] = readl(box->base + 4 * (rx->word + 1));
	}
	if (status & BIT(reply->bit)) {
		ack[0] = readl(box->base + 4 * reply->word);
		ack[1] = readl(box->base + 4 * (reply->word + 1));
	}
	/* Copy before clearing. Serialize dispatch against a new STOP so
	 * a reply latched before its doorbell cannot acknowledge it. */
	writel(status, box->clr);
	if (status & BIT(rx->bit))
		rg_med_irq(&box->owner, RG_MED_MBOX, rx->bit, packet, ARRAY_SIZE(packet));
	if ((status & BIT(reply->bit)) && box->stop_posted) {
		box->stop_posted = false;
		rg_med_irq(&box->owner, RG_MED_MBOX, reply->bit, ack, ARRAY_SIZE(ack));
	}
	spin_unlock_irqrestore(&box->lock, flags);
	return IRQ_HANDLED;
}

static inline bool rg_med_box_resources(struct platform_device *pdev, int irq)
{
	static const struct {
		const char *name;
		u32 base, size;
	} expected[] = {
		{ "mbox2_base", 0x15ffd000, 0x100 },
		{ "mbox2_set", 0x15ffd100, 4 },
		{ "mbox2_clr", 0x15ffd10c, 4 },
	};
	struct of_phandle_args spec;
	struct device_node *node = pdev->dev.of_node;
	unsigned int i;
	bool ok;
	struct device_node *expected_node = of_find_node_by_path("/medmcu@15f00000");

	ok = node && node == expected_node;
	of_node_put(expected_node);
	if (!ok)
		return false;
	expected_node = of_find_node_by_path("/ethernet@15100000");
	if (!expected_node)
		return false;
	{
		u64 regs[2];

		ok = of_device_is_available(expected_node) &&
		     of_device_is_compatible(expected_node, "mediatek,mt6890-eth") &&
		     of_property_count_u32_elems(expected_node, "reg") == 4 &&
		     !of_property_read_u64_array(expected_node, "reg", regs, 2) &&
		     regs[0] == 0x15100000 && regs[1] == 0x20000;
	}
	of_node_put(expected_node);
	if (!ok || !of_device_is_available(node) ||
	    !of_device_is_compatible(node, "mediatek,medmcu") ||
	    of_property_match_string(node, "interrupt-names", "mbox2") != RG_MED_MBOX)
		return false;
	for (i = 0; i < ARRAY_SIZE(expected); i++) {
		struct resource *res = platform_get_resource_byname(pdev, IORESOURCE_MEM,
								   expected[i].name);

		if (!res || res->start != expected[i].base || resource_size(res) != expected[i].size)
			return false;
	}
	if (of_irq_parse_one(node, RG_MED_MBOX, &spec))
		return false;
	ok = of_device_is_compatible(spec.np, "arm,gic-v3") && spec.args_count == 3 &&
	     !spec.args[0] && spec.args[1] == 422 && spec.args[2] == IRQ_TYPE_LEVEL_HIGH &&
	     irq > 0 && platform_get_irq_byname(pdev, "mbox2") == irq;
	of_node_put(spec.np);
	return ok;
}

int rg_med_register_mbox(struct platform_device *pdev, struct rg_med_mailbox *box);
#endif
