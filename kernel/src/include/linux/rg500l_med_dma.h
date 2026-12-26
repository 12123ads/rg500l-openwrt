/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_MED_DMA_H
#define RG500L_MED_DMA_H

#include "rg500l_med.h"

#define RG_MED_TX_COUNT 12150U
#define RG_MED_RX_COUNT 4200U
#define RG_MED_RX_LENGTH 1536U
#define RG_MED_RX_OFFSET 128U
#define RG_MED_RX_ALLOC 1984U
#define RG_MED_FD_COUNT (0x38720U / 8)

struct rg_med_dma_desc {
	__u32 word[8];
};

_Static_assert(sizeof(struct rg_med_dma_desc) == 32, "MED descriptor");
_Static_assert(RG_MED_TX_COUNT * 32 == 0x5eec0, "MDMA TX geometry");
_Static_assert(RG_MED_RX_COUNT * 32 == 0x20d00, "MDMA RX geometry");
_Static_assert(RG_MED_RX_OFFSET + RG_MED_RX_LENGTH <= RG_MED_RX_ALLOC, "RX span");

/* Only an exclusive owner of quiescent rings may call this function.
 * Input addresses point to DMA-mapped data (after the headroom), never
 * CPU pointers. Do not publish partial output on an invalid mapping. */
static inline int rg_med_seed_dma(const struct rg_med_layout *layout, void *area,
				  unsigned int bytes, const __u64 *dma, unsigned int count)
{
	struct rg_med_dma_desc *tx, *rx;
	unsigned int i, base;

	if (!layout || !area || !dma || count != RG_MED_RX_COUNT ||
	    bytes != RG_MED_SIZE || ((unsigned long)area & 31))
		return 0;
	base = layout->block[0].base;
	if (base < 0x60000000 || base > 0x70000000 - RG_MED_SIZE || (base & 0xffff) ||
	    layout->block[1].base != base + 0x180000 ||
	    layout->block[1].size != RG_MED_TX_COUNT * sizeof(*tx) ||
	    layout->block[2].base != layout->block[1].base + layout->block[1].size ||
	    layout->block[2].size != RG_MED_RX_COUNT * sizeof(*rx))
		return 0;

	for (i = 0; i < count; i++)
		if (!dma[i] || dma[i] > 0x100000000ULL - RG_MED_RX_LENGTH ||
		    (dma[i] < base + bytes && dma[i] + RG_MED_RX_LENGTH > base))
			return 0;
	tx = (void *)((__u8 *)area + (layout->block[1].base - base));
	rx = (void *)((__u8 *)area + (layout->block[2].base - base));
	for (i = 0; i < RG_MED_TX_COUNT; i++)
		tx[i] = (struct rg_med_dma_desc) { .word = { [1] = 0xc0000000, [4] = 4U << 16 } };
	for (i = 0; i < RG_MED_RX_COUNT; i++)
		rx[i] = (struct rg_med_dma_desc) { .word = { (__u32)dma[i], RG_MED_RX_LENGTH << 8 } };
	return 1;
}

/* Read-back before IPI 11. The FE driver owns programming; do not
 * reinitialize shared hardware here or require the producer indices
 * to remain at reset values. MDMA bits 3 and 1 are live busy flags. */
struct rg_med_dma_state {
	__u32 tx, ntx, rx, nrx, fd, nfd, mdma_cfg, fdma_cfg, route;
};

/* Observed fresh direct-B state on MT6890, not a generic idle/reset test.
 * The exclusive FE owner must hold clocks and its first-use lease already.
 * In particular an all-zero, possibly gated window is not admitted. */
#define RG_MED_INITIAL_MDMA 0x50404c70U
#define RG_MED_INITIAL_FDMA 0x40000000U
#define RG_MED_INITIAL_ROUTE 0x80000406U
static inline int rg_med_dma_initial(const struct rg_med_dma_state *regs, __u32 fd_index)
{
	return !regs->tx && !regs->ntx && !regs->rx && !regs->nrx &&
	       !regs->fd && !regs->nfd && !fd_index &&
	       regs->mdma_cfg == RG_MED_INITIAL_MDMA &&
	       regs->fdma_cfg == RG_MED_INITIAL_FDMA &&
	       regs->route == RG_MED_INITIAL_ROUTE;
}

static inline int rg_med_dma_matches(const struct rg_med_layout *layout,
				     const struct rg_med_dma_state *regs)
{
	return regs->tx == layout->block[1].base && regs->ntx == RG_MED_TX_COUNT &&
	       regs->rx == layout->block[2].base && regs->nrx == RG_MED_RX_COUNT &&
	       regs->fd == layout->block[4].base && regs->nfd == RG_MED_FD_COUNT &&
	       (regs->mdma_cfg & ~0xaU) == 0x10804825 && regs->fdma_cfg == 0x40002004 &&
	       (regs->route & 0x1ac81004U) == 0x1ac81004U;
}
#endif
