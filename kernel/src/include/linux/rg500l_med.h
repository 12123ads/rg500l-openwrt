/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_MED_H
#define RG500L_MED_H

#include <linux/types.h>

#ifdef CONFIG_RG500L_MED_PEER
bool rg_med_peer_watchdog_stopped(void);
#endif

/* Original MT6890 LK passes a native little-endian structure, not FDT
 * cells. These checks describe the ABI only. They grant no DMA ownership. */
#define RG_MED_DESC "reserve_memory_medmcu_desc"
#define RG_MED_SIZE 0x330000U
#define RG_MED_USED 0x328700U
#define RG_MED_SRAM 0x20000U
#define RG_MED_FW_A 9
#define RG_MED_FW_B 29
#define RG_MED_WORDS 18
#define RG_MED_MBOX 2
#define RG_MED_READY 11
#define RG_MED_RX 12
#define RG_MED_STOP 13
#define RG_MED_STOP_REPLY 14

/* The original mailbox assigns one doorbell bit per pair of u32s.
 * The one-word stop message therefore has a reserved padding word. */
struct rg_med_pin {
	__u8 id, word, length, bit;
};

static const struct rg_med_pin rg_med_ready_pin = { RG_MED_READY, 0, RG_MED_WORDS, 0 };
static const struct rg_med_pin rg_med_stop_pin = { RG_MED_STOP, 18, 1, 9 };
static const struct rg_med_pin rg_med_rx_pin = { RG_MED_RX, 20, 2, 10 };
static const struct rg_med_pin rg_med_reply_pin = { RG_MED_STOP_REPLY, 22, 2, 11 };

struct rg_med_region {
	__u32 base, size;
};

struct rg_med_layout {
	struct rg_med_region block[10];
	__u32 ready[RG_MED_WORDS];
};

static inline __u32 rg_med_le32(const __u8 *data)
{
	return data[0] | (data[1] << 8) | (data[2] << 16) | ((__u32)data[3] << 24);
}

static inline int rg_med_layout(const __u8 *desc, unsigned int length,
				struct rg_med_layout *out)
{
	/* medmcu_init reserves ten contiguous regions. The first is the
	 * logger. handle_dpmaif_ready omits it and combines the two DRBs. */
	static const __u32 sizes[] = {
		0x180000, 0x5eec0, 0x20d00, 0x20d00, 0x38720,
		0xb4a0, 0x2a940, 0x80f80, 0x10680, 0x8340
	};
	static const __u8 order[] = { 1, 2, 4, 5, 6, 7, 8, 3 };
	struct rg_med_layout tmp = {};
	unsigned int i;
	__u32 base, used = 0;

	if (!desc || !out || length != 16)
		return 0;
	base = rg_med_le32(desc);
	if (rg_med_le32(desc + 4) || rg_med_le32(desc + 8) != RG_MED_SIZE ||
	    rg_med_le32(desc + 12) || (base & 0xffff) ||
	    base < 0x60000000U || base > 0x70000000U - RG_MED_SIZE)
		return 0;
	for (i = 0; i < 10; i++) {
		tmp.block[i].base = base + used;
		tmp.block[i].size = sizes[i];
		used += sizes[i];
	}
	if (used != RG_MED_USED || used > RG_MED_SIZE)
		return 0;
	for (i = 0; i < sizeof(order); i++) {
		unsigned int id = order[i];

		tmp.ready[1 + 2 * i] = tmp.block[id].base;
		tmp.ready[2 + 2 * i] = sizes[id] + (id == 8 ? sizes[9] : 0);
	}
	tmp.ready[17] = 1500;
	*out = tmp;
	return 1;
}
#endif
