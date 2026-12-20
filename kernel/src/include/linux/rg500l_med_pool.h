/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_MED_POOL_H
#define RG500L_MED_POOL_H

#include <linux/dma-mapping.h>
#include <linux/skbuff.h>
#include <linux/slab.h>
#include "rg500l_med_dma.h"
#include "rg500l_med_link.h"

/* Retain CPU pointers independently. The device may rewrite every
 * descriptor. Never use a device-supplied pointer for unmap or free. */
struct rg_med_pool {
	struct device *dev;
	void **buffers;
	u64 *addresses;
	unsigned int mapped;
};

/* Internal rollback before publication or after verified remote stop.
 * The owner and its DMA device must live at least as long as the pool. */
static inline void rg_med_pool_clear(struct rg_med_pool *pool)
{
	while (pool->mapped) {
		unsigned int i = --pool->mapped;

		dma_unmap_single(pool->dev, pool->addresses[i], RG_MED_RX_LENGTH, DMA_FROM_DEVICE);
		skb_free_frag(pool->buffers[i]);
	}
	kvfree(pool->addresses);
	kvfree(pool->buffers);
	*pool = (struct rg_med_pool) {};
}

static inline int rg_med_map_one(struct rg_med_pool *pool)
{
	void *buf = netdev_alloc_frag(RG_MED_RX_ALLOC);
	dma_addr_t dma;

	if (!buf)
		return -ENOMEM;
	dma = dma_map_single(pool->dev, buf + RG_MED_RX_OFFSET, RG_MED_RX_LENGTH,
			     DMA_FROM_DEVICE);
	if (dma_mapping_error(pool->dev, dma)) {
		skb_free_frag(buf);
		return -EIO;
	}
	pool->buffers[pool->mapped] = buf;
	pool->addresses[pool->mapped++] = dma;
	return 0;
}

/* Called only while the platform has exclusive ownership and both
 * engines are stopped. Neither ring is touched until all maps succeed. */
static inline int rg_med_pool_stage(struct rg_med_pool *pool, struct device *dev,
				    const struct rg_med_owner *owner)
{
	int rc;

	if (pool->dev)
		return -EBUSY;
	if (!dev || !dev->dma_mask || !*dev->dma_mask || !owner ||
	    IS_ERR_OR_NULL(owner->mapping) || owner->mapped != RG_MED_SIZE)
		return -EINVAL;
	pool->dev = dev;
	pool->buffers = kvcalloc(RG_MED_RX_COUNT, sizeof(*pool->buffers), GFP_KERNEL);
	pool->addresses = kvcalloc(RG_MED_RX_COUNT, sizeof(*pool->addresses), GFP_KERNEL);
	if (!pool->buffers || !pool->addresses) {
		rc = -ENOMEM;
		goto rollback;
	}
	while (pool->mapped < RG_MED_RX_COUNT) {
		rc = rg_med_map_one(pool);
		if (rc)
			goto rollback;
	}
	if (!rg_med_seed_dma(&owner->layout, owner->mapping, owner->mapped,
			     pool->addresses, pool->mapped)) {
		rc = -ERANGE;
		goto rollback;
	}
	dma_wmb();
	return 0;
rollback:
	rg_med_pool_clear(pool);
	return rc;
}
#endif
