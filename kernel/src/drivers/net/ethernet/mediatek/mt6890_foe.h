/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef MT6890_FOE_H
#define MT6890_FOE_H

#include <linux/types.h>

/* MT6890 hw_nat.ko: get_hash_ipv4, hash_ipv4 and foe_format_create.
 * The top index bit is not contiguous with the other 14 bits in RXD4.
 */
#define RG_FOE_COUNT	32768
#define RG_FOE_WAYS	4

/* IB1 bit 22: keep the bound row in the PPE flow cache. The original
 * static installer and its bind step both set it.
 */
#define RG_FOE_IB1_CACHE	(1U << 22)

struct rg_tuple {
	__u32 src, dst, ports;
};

struct rg_foe {
	__u32 ib1;
	struct rg_tuple orig;
	__u32 ib2;
	struct rg_tuple translated;
	__u32 reserved[3];
	__u32 type_vlan;
	__u32 dmac_hi, dmac_lo_vlan;
	__u32 smac_hi, smac_lo_pppoe;
	__u32 tail[8];
};

_Static_assert(sizeof(struct rg_foe) == 96, "MT6890 FOE size");

/* Both engines power up enabled with empty tables on RG500L-EU.
 * Only claim the exact idle reset state observed on the board.
 */
static inline int rg_idle_reset(__u32 glo, __u32 flow, __u32 cfg, __u32 table,
				__u32 mib_cfg, __u32 mib, __u32 gdm1, __u32 gdm2)
{
	return glo == 0x20d && flow == 0xe && cfg == 0x2f000 &&
	       !table && !mib_cfg && !mib && !((gdm1 | gdm2) & 0xffff);
}

static inline unsigned int rg_hash(struct rg_tuple t)
{
	__u32 v = t.src ^ (t.ports & (t.src ^ t.dst));

	v = ((v << 8) | (v >> 24)) ^ t.src ^ t.dst ^ t.ports;
	return ((v ^ (v >> 16)) & 0x1fff) << 2;
}

static inline unsigned int rg_index(__u32 rxd4)
{
	return (rxd4 & 0x3fff) | ((rxd4 >> 15) & 0x4000);
}

/* Original foe_format_create takes the reason from bits 18:14 and the
 * source from 22:19. The index field need not name an entry on a miss.
 */
static inline unsigned int rg_reason(__u32 rxd4)
{
	return (rxd4 >> 14) & 0x1f;
}

static inline unsigned int rg_source(__u32 rxd4)
{
	return (rxd4 >> 19) & 0xf;
}

static inline int rg_same(struct rg_tuple a, struct rg_tuple b)
{
	return a.src == b.src && a.dst == b.dst && a.ports == b.ports;
}

static inline struct rg_tuple rg_reverse(struct rg_tuple t)
{
	return (struct rg_tuple) {
		.src = t.dst, .dst = t.src,
		.ports = (t.ports << 16) | (t.ports >> 16),
	};
}

/* The original IPv4 static installer sets bit 31 and snapshots the low
 * 14 FE timestamp bits; its bind step also keeps the flow-cache bit.
 * Keepalive stays clear because TB_CFG keepalive is disabled and nft
 * owns expiry.
 */
static inline __u32 rg_bind_word(__u32 ib1, __u32 timestamp)
{
	return (ib1 & ~0x3fffU) | (1U << 31) | (timestamp & 0x3fffU);
}

/* Only ADMA and the two GMACs. Port 10 requires a running MED-MCU. */
static inline int rg_encode(struct rg_foe *e, struct rg_tuple orig,
			    struct rg_tuple reply, unsigned int proto,
			    unsigned int port, const __u8 *dest, const __u8 *src)
{
	if (port > 2 || (proto != 6 && proto != 17))
		return 0;

	*e = (struct rg_foe) {
		/* BIND, TTL decrement, flow cache. No keepalive or ageing. */
		.ib1 = (2U << 28) | (1U << 24) | RG_FOE_IB1_CACHE |
		       ((proto == 17U) << 30),
		.orig = orig,
		.ib2 = (port << 5) | (port << 18) | (1U << 10),
		.translated = rg_reverse(reply),
		.type_vlan = 0x0800U << 16,
		.dmac_hi = ((__u32)dest[0] << 24) | (dest[1] << 16) |
			   (dest[2] << 8) | dest[3],
		.dmac_lo_vlan = ((__u32)dest[4] << 24) | (dest[5] << 16),
		.smac_hi = ((__u32)src[0] << 24) | (src[1] << 16) |
			   (src[2] << 8) | src[3],
		.smac_lo_pppoe = ((__u32)src[4] << 24) | (src[5] << 16),
	};
	return 1;
}

#endif
