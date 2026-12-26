/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_MED_FE_H
#define RG500L_MED_FE_H

#include <linux/device.h>
#include <linux/io.h>
#include <linux/spinlock.h>

struct mtk_eth;

/* Identity-bearing first-use lease. Fields remain immutable after acquire.
 * Published DMA resources and clocks are retained until a full board reset;
 * this diagnostic interface does not claim a verified FDMA drain operation. */
struct rg_med_fe_handle {
	struct device *consumer;
	void __iomem *base;
	spinlock_t *lock;
};

int rg_med_fe_acquire(struct device *consumer, struct rg_med_fe_handle *handle);
int rg_med_fe_check_initial(const struct rg_med_fe_handle *handle);
int rg_med_fe_grant(const struct rg_med_fe_handle *handle);
bool rg_med_fe_stopped(const struct rg_med_fe_handle *handle);
int rg_med_fe_release_unpublished(struct rg_med_fe_handle *handle);

void mt6890_med_register(struct mtk_eth *eth);
bool mt6890_med_busy(struct mtk_eth *eth);
void mt6890_med_pse_initialized(struct mtk_eth *eth);
void mt6890_med_fe_reset(struct mtk_eth *eth);

#endif
