/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef MT6890_PROBE_H
#define MT6890_PROBE_H

#include <linux/if_ether.h>
#include "mt6890_foe.h"

/* One fixed unicast UDP datagram. No addresses from real traffic. */
static const __u8 rg_probe_frame[] = {
	0x02, 0x00, 0x00, 0x00, 0x00, 0x02, 0x02, 0x00, 0x00, 0x00, 0x00,
	0x01, 0x08, 0x00, 0x45, 0x00, 0x00, 0x34, 0x68, 0x90, 0x40, 0x00,
	0x40, 0x11, 0xe5, 0xf1, 0xc0, 0x00, 0x02, 0x01, 0xc6, 0x33, 0x64,
	0x02, 0xc3, 0x50, 0x82, 0x9a, 0x00, 0x20, 0xc8, 0x29, 0x52, 0x47,
	0x35, 0x30, 0x30, 0x4c, 0x2d, 0x4f, 0x46, 0x46, 0x4c, 0x49, 0x4e,
	0x45, 0x2d, 0x50, 0x50, 0x45, 0x2d, 0x50, 0x52, 0x4f, 0x42, 0x45
};

/* The factory external-interface path inserts an in-band 802.1Q tag.
 * Both samples carry exactly the same Ethernet addresses and IP datagram. */
#define RG_PROBE_VID 7
static const __u8 rg_probe_tag[] = { 0x81, 0x00, 0x00, RG_PROBE_VID };

static inline int rg_probe_matches(const __u8 *expected, int tagged,
				   const __u8 *data, unsigned int len)
{
	const unsigned int macs = 2 * ETH_ALEN;
	unsigned int tag_len = tagged ? sizeof(rg_probe_tag) : 0;

	return len == sizeof(rg_probe_frame) + tag_len &&
	       !__builtin_memcmp(data, expected, macs) &&
	       !__builtin_memcmp(data + macs, rg_probe_tag, tag_len) &&
	       !__builtin_memcmp(data + macs + tag_len, expected + macs,
				 sizeof(rg_probe_frame) - macs);
}

static const struct rg_tuple rg_probe_key = { 0xc0000201, 0xc6336402, 0xc350829a };

/* Same Ethernet endpoints, SNAT to 203.0.113.9:40000, TTL 63. Both
 * checksums are part of the comparison, as is the fixed probe payload.
 */
static const __u8 rg_probe_result[] = {
	0x02, 0x00, 0x00, 0x00, 0x00, 0x02, 0x02, 0x00, 0x00, 0x00, 0x00,
	0x01, 0x08, 0x00, 0x45, 0x00, 0x00, 0x34, 0x68, 0x90, 0x40, 0x00,
	0x3f, 0x11, 0x6c, 0xe9, 0xcb, 0x00, 0x71, 0x09, 0xc6, 0x33, 0x64,
	0x02, 0x9c, 0x40, 0x82, 0x9a, 0x00, 0x20, 0x75, 0x31, 0x52, 0x47,
	0x35, 0x30, 0x30, 0x4c, 0x2d, 0x4f, 0x46, 0x46, 0x4c, 0x49, 0x4e,
	0x45, 0x2d, 0x50, 0x50, 0x45, 0x2d, 0x50, 0x52, 0x4f, 0x42, 0x45
};

_Static_assert(sizeof(rg_probe_frame) == sizeof(rg_probe_result), "probe length");

static inline int rg_probe_entry(struct rg_foe *entry)
{
	const struct rg_tuple reply = { 0xc6336402, 0xcb007109, 0x829a9c40 };

	return rg_encode(entry, rg_probe_key, reply, 17, 0, rg_probe_frame, rg_probe_frame + 6);
}

struct rg_scan {
	unsigned int occupied, matches, slot;
	__u32 ib1, ib2;
};

static inline void rg_inspect(struct rg_scan *scan, unsigned int i,
			      const struct rg_foe *entry)
{
	if (!(entry->ib1 & (3U << 28)))
		return;
	scan->occupied++;
	/* UNBIND, IPv4 HNAPT, UDP. Never infer ownership from RXD4 alone. */
	if ((entry->ib1 & 0x7e000000) != 0x50000000 ||
	    !rg_same(entry->orig, rg_probe_key))
		return;
	scan->matches++;
	scan->slot = i;
	scan->ib1 = entry->ib1;
	scan->ib2 = entry->ib2;
}

/* A single unbound row and an unchanged ADMA/QDMA return are both
 * required. The miss descriptor is not an authority for the slot. */
static inline int rg_can_translate(const struct rg_scan *scan, __u32 rxd4)
{
	return scan->matches == 1 && scan->occupied == 1 && scan->slot < RG_FOE_COUNT &&
	       (rg_source(rxd4) == 5 || rg_source(rxd4) == 0) &&
	       (rg_reason(rxd4) == 13 || rg_reason(rxd4) == 14);
}

static inline int rg_probe_hit(unsigned int slot, __u32 rxd4, int tagged,
			       const __u8 *data, unsigned int len)
{
	return rg_reason(rxd4) == 22 && (rg_source(rxd4) == 5 || rg_source(rxd4) == 0) &&
	       rg_index(rxd4) == slot && rg_probe_matches(rg_probe_result, tagged, data, len);
}

#endif
