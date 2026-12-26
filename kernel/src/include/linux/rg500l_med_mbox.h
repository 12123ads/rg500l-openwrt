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
	bool failed, stop_posted, fe_started;
	u32 rx_notifications;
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

static inline bool rg_med_fe_initial(void __iomem *fe)
{
	const struct rg_med_dma_state state = {
		.tx = readl(fe + 0x4000), .ntx = readl(fe + 0x4004),
		.rx = readl(fe + 0x4100), .nrx = readl(fe + 0x4104),
		.fd = readl(fe + 0x4500), .nfd = readl(fe + 0x4504),
		.mdma_cfg = readl(fe + 0x4204), .fdma_cfg = readl(fe + 0x4604),
		.route = readl(fe + 0x124),
	};

	return rg_med_dma_initial(&state, readl(fe + 0x4508));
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
	if (READ_ONCE(box->failed) || !rg_med_fe_initial(fe) ||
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

	/* Stock mdma_init checks both live busy bits after fdma_init and
	 * before writing either MDMA ring. A timeout here is post-publication. */
	for (unsigned int poll = 0; ; poll++) {
		if (!(readl(fe + 0x4204) & (BIT(3) | BIT(1))))
			break;
		if (poll == 1000) {
			rc = -ETIMEDOUT;
			goto out;
		}
		cpu_relax();
	}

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

/* Physical provider calls once while the MCU is held in reset. After
 * grant, a failed readback may still leave DMA active: retain the pool. */
static inline int rg_med_activate(struct rg_med_mailbox *box)
{
	int rc;

	if (READ_ONCE(box->failed) || box->pool.dev || box->fe_started)
		return -EBUSY;
	rc = box->claim_idle();
	if (rc)
		return rc;
	if (!rg_med_fe_initial(box->fe))
		return -EBUSY;
	rc = rg_med_pool_stage(&box->pool, box->dma_dev, &box->owner);
	if (rc)
		return rc;
	rc = box->grant_fe();
	if (rc) {
		if (box->owner.stopped())
			rg_med_pool_clear(&box->pool);
		return rc;
	}
	rc = rg_med_fe_start(box);
	if (!rc)
		smp_store_release(&box->fe_started, true);
	return rc;
}

/* The 500L STOP notifier tries IPI 13 up to eleven times when that
 * outbound pin is still busy. All probes precede the payload and doorbell.
 * A pending reply must be dispatched before another STOP can be paired. */
static inline bool rg_med_pin_idle(struct rg_med_mailbox *box, const struct rg_med_pin *pin)
{
	unsigned int tries = pin == &rg_med_stop_pin ? 11 : 1;
	u32 pending;

	do {
		pending = readl(box->set);
		if (readl(box->clr) & BIT(rg_med_reply_pin.bit))
			return false;
		if (!pending)
			return true;
		if (pending != BIT(pin->bit))
			return false;
	} while (--tries);
	return false;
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
	else if (box->stop_posted || !rg_med_pin_idle(box, pin))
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
	bool request_md_assert = false;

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
		goto fault;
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
	if ((status & BIT(reply->bit)) && (box->stop_posted || rg_med_reset_request(ack))) {
		int rc = rg_med_irq(&box->owner, RG_MED_MBOX, reply->bit, ack, ARRAY_SIZE(ack));

		/* An unsolicited 5/5 takes precedence over simultaneous RX.
		 * Only a valid reply consumes the outstanding STOP. */
		if (rc == -EIO) {
			request_md_assert = !box->stop_posted && rg_med_reset_request(ack);
			goto fault;
		}
		if (!rc)
			box->stop_posted = false;
	}
	if (status & BIT(rx->bit)) {
		WRITE_ONCE(box->rx_notifications, box->rx_notifications + 1);
		rg_med_irq(&box->owner, RG_MED_MBOX, rx->bit, packet, ARRAY_SIZE(packet));
	}
	spin_unlock_irqrestore(&box->lock, flags);
	return IRQ_HANDLED;

fault:
	box->failed = true;
	box->stop_posted = false;
	spin_unlock_irqrestore(&box->lock, flags);
	disable_irq_nosync(irq);
	if (request_md_assert)
		rg_med_request_md_assert();
	schedule_work(&box->fault);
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
