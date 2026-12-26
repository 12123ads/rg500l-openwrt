// SPDX-License-Identifier: GPL-2.0-only
/*
 * MT6890 MED first-start frame-engine lease.
 *
 * The Ethernet driver owns the frame-engine register window and its clocks.
 * It grants the MED transport one exclusive lease
 * per boot, only after the measured fresh-B register tuple is verified and
 * before the consumer seeds any descriptor. This file issues no FDMA write
 * or reset. It pins the boot-lifetime resources, performs the vendor's PSE
 * pulse once while no AP DMA is open, and records publication before the
 * consumer programs the FE. A published lease is retained until the board
 * resets; the driver therefore has no unbind attribute.
 */

#include <linux/clk.h>
#include <linux/errno.h>
#include <linux/rg500l_med_fe.h>
#include <linux/rg500l_med_mbox.h>
#include <linux/rtnetlink.h>

#include "mtk_eth_soc.h"

struct mt6890_med_fe {
	struct mtk_eth *eth;
	struct device *consumer;
	unsigned int pins;
	bool leased;
	bool published;
	bool pse_initialized;
};

static struct mt6890_med_fe *med_fe;

void mt6890_med_register(struct mtk_eth *eth)
{
	struct mt6890_med_fe *fe;

	if (!eth->soc->qdma_v2 || med_fe)
		return;
	fe = devm_kzalloc(eth->dev, sizeof(*fe), GFP_KERNEL);
	if (!fe)
		return;
	fe->eth = eth;
	eth->med_fe = fe;
	/* Published only here, after the whole probe succeeded. */
	smp_store_release(&med_fe, fe);
}

/* Callers hold RTNL, like every writer of ->leased. */
bool mt6890_med_busy(struct mtk_eth *eth)
{
	return eth->med_fe && READ_ONCE(eth->med_fe->leased);
}

void mt6890_med_pse_initialized(struct mtk_eth *eth)
{
	if (eth->med_fe)
		WRITE_ONCE(eth->med_fe->pse_initialized, true);
}

/* The same iteration order pinned the first ->pins clocks. */
static void med_unpin_clocks(struct mt6890_med_fe *fe)
{
	int i;

	for (i = 0; fe->pins && i < MTK_CLK_MAX; i++) {
		if (!fe->eth->clks[i])
			continue;
		clk_disable_unprepare(fe->eth->clks[i]);
		fe->pins--;
	}
}

/* On failure every reference taken so far is dropped again. */
static int med_pin_clocks(struct mt6890_med_fe *fe)
{
	int i;

	for (i = 0; i < MTK_CLK_MAX; i++) {
		if (!fe->eth->clks[i])
			continue;
		if (clk_prepare_enable(fe->eth->clks[i])) {
			med_unpin_clocks(fe);
			return -EIO;
		}
		fe->pins++;
	}
	return 0;
}

/* Called after the AP reset worker re-initialised the frame engine. PSE is
 * back in its reset state, so the next cold acquire owes the pulse again.
 * The worker is refused while a lease is held, so no lease exists here. */
void mt6890_med_fe_reset(struct mtk_eth *eth)
{
	if (eth->med_fe)
		WRITE_ONCE(eth->med_fe->pse_initialized, false);
}

static bool med_identity(const struct mt6890_med_fe *fe,
			 const struct rg_med_fe_handle *handle)
{
	return handle->base == fe->eth->base && handle->consumer == fe->consumer &&
	       handle->lock == &fe->eth->page_lock;
}

int rg_med_fe_acquire(struct device *consumer, struct rg_med_fe_handle *handle)
{
	struct mt6890_med_fe *fe = smp_load_acquire(&med_fe);
	struct mtk_eth *eth;
	unsigned long flags;
	int rc;

	/* The Ethernet supplier probes from DT; the consumer may probe first. */
	if (!fe)
		return -EPROBE_DEFER;
	if (!consumer || !handle)
		return -EINVAL;
	eth = fe->eth;
	/* Serialised against the AP open/stop paths, the reset worker and a
	 * concurrent release: dma_refcnt and ->leased are stable under RTNL. */
	rtnl_lock();
	rc = -EBUSY;
	if (mt6890_med_busy(eth) || test_bit(MTK_RESETTING, &eth->state))
		goto out;

	/* The FE window reads correctly before the extra enables below because
	 * a successful probe ran mtk_hw_init(eth, false): pm_runtime_get_sync()
	 * plus mtk_clk_enable() on every clock, and the trial driver has no
	 * unbind attribute, so mtk_hw_deinit() cannot gate them. */
	spin_lock_irqsave(&eth->page_lock, flags);
	rc = -EAGAIN;
	if (!rg_med_fe_initial(eth->base))
		goto unlock;
	/* "Reset and enable PSE", as the first AP open does (apply.py 15):
	 * once per boot, only while no AP DMA is open, and before the lease is
	 * visible so no later open repeats it under a programmed FE. */
	if (!refcount_read(&eth->dma_refcnt) && !fe->pse_initialized) {
		mtk_w32(eth, RST_GL_PSE, MTK_RST_GL);
		mtk_w32(eth, 0, MTK_RST_GL);
		fe->pse_initialized = true;
		rc = -EIO;
		if (!rg_med_fe_initial(eth->base))
			goto unlock;
	}
	spin_unlock_irqrestore(&eth->page_lock, flags);

	rc = med_pin_clocks(fe);
	if (rc)
		goto out;
	get_device(eth->dev);
	handle->consumer = consumer;
	handle->base = eth->base;
	handle->lock = &eth->page_lock;
	fe->consumer = consumer;
	fe->published = false;
	/* Handle fields above are immutable after this store. */
	WRITE_ONCE(fe->leased, true);
	rc = 0;
	goto out;

unlock:
	spin_unlock_irqrestore(&eth->page_lock, flags);
out:
	rtnl_unlock();
	return rc;
}

/* The four calls below take handle->lock themselves: call them without it. */

int rg_med_fe_check_initial(const struct rg_med_fe_handle *handle)
{
	struct mt6890_med_fe *fe = smp_load_acquire(&med_fe);
	unsigned long flags;
	int rc = -ENODEV;

	if (!fe || !handle)
		return -ENODEV;
	spin_lock_irqsave(&fe->eth->page_lock, flags);
	if (med_identity(fe, handle) && fe->leased)
		rc = rg_med_fe_initial(fe->eth->base) ? 0 : -EAGAIN;
	spin_unlock_irqrestore(&fe->eth->page_lock, flags);
	return rc;
}

/* Immediately before the consumer programs the FE under handle->lock.
 * Publication is recorded first: a partial activation can never be rearmed. */
int rg_med_fe_grant(const struct rg_med_fe_handle *handle)
{
	struct mt6890_med_fe *fe = smp_load_acquire(&med_fe);
	unsigned long flags;
	int rc = -ENODEV;

	if (!fe || !handle)
		return -ENODEV;
	spin_lock_irqsave(&fe->eth->page_lock, flags);
	if (med_identity(fe, handle) && fe->leased) {
		rc = -EBUSY;
		if (!fe->published) {
			rc = -EAGAIN;
			if (rg_med_fe_initial(fe->eth->base)) {
				fe->published = true;
				rc = 0;
			}
		}
	}
	spin_unlock_irqrestore(&fe->eth->page_lock, flags);
	return rc;
}

/* Local one-start policy only: true before publication while the fresh-B
 * tuple still reads back, never afterwards. A false publication mark says
 * nothing about the remote MCU; the platform owner tracks its startup IRQs. */
bool rg_med_fe_stopped(const struct rg_med_fe_handle *handle)
{
	struct mt6890_med_fe *fe = smp_load_acquire(&med_fe);
	unsigned long flags;
	bool stopped = false;

	if (!fe || !handle)
		return false;
	spin_lock_irqsave(&fe->eth->page_lock, flags);
	stopped = med_identity(fe, handle) && fe->leased && !fe->published &&
		  rg_med_fe_initial(fe->eth->base);
	spin_unlock_irqrestore(&fe->eth->page_lock, flags);
	return stopped;
}

/* Drops only the references the lease took, and only while the FE still
 * reads the fresh-B tuple: a lease whose FE moved on stays held. No register
 * is touched. */
int rg_med_fe_release_unpublished(struct rg_med_fe_handle *handle)
{
	struct mt6890_med_fe *fe = smp_load_acquire(&med_fe);
	unsigned long flags;
	int rc = -ENODEV;

	if (!fe || !handle)
		return -ENODEV;
	rtnl_lock();
	spin_lock_irqsave(&fe->eth->page_lock, flags);
	if (med_identity(fe, handle) && fe->leased) {
		rc = -EBUSY;
		if (!fe->published) {
			rc = -EAGAIN;
			if (rg_med_fe_initial(fe->eth->base)) {
				fe->consumer = NULL;
				WRITE_ONCE(fe->leased, false);
				rc = 0;
			}
		}
	}
	spin_unlock_irqrestore(&fe->eth->page_lock, flags);
	if (!rc) {
		med_unpin_clocks(fe);
		put_device(fe->eth->dev);
	}
	rtnl_unlock();
	return rc;
}
