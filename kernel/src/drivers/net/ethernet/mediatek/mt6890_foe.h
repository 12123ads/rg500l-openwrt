/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef MT6890_FOE_H
#define MT6890_FOE_H

#include <linux/types.h>

/* MT6890 hw_nat.ko: get_hash_ipv4, hash_ipv4 and foe_format_create.
 * The top index bit is not contiguous with the other 14 bits in RXD4.
 */
#define RG_FOE_COUNT	32768
#define RG_FOE_WAYS	4
/* hash_ipv6 tries the base and the next entry in each four-slot bucket. */
#define RG_FOE_IPV6_WAYS	2
#define RG_FOE_IPV6_ROUTE_5T	(5U << 25)

/* IB1 bit 22: keep the bound row in the PPE flow cache. The original
 * static installer and its bind step both set it.
 */
#define RG_FOE_IB1_CACHE	(1U << 22)

struct rg_tuple {
	__u32 src, dst, ports;
};

struct rg_tuple6 {
	__u32 src[4], dst[4], ports;
};

union rg_key {
	struct rg_tuple v4;
	struct rg_tuple6 v6;
};

struct rg_l2 {
	__u32 type_vlan;
	__u32 dmac_hi, dmac_lo_vlan;
	__u32 smac_hi, smac_lo_pppoe;
};

struct rg_foe {
	__u32 ib1;
	union {
		struct {
			struct rg_tuple orig;
			__u32 ib2;
			struct rg_tuple translated;
			__u32 reserved[3];
			struct rg_l2 l2;
			__u32 tail[8];
		};
		struct {
			struct rg_tuple6 orig;
			__u32 reserved[4];
			__u32 ib2;
			struct rg_l2 l2;
			__u32 tail[4];
		} v6;
	};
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

static inline unsigned int rg_bucket(__u32 a, __u32 b, __u32 c)
{
	__u32 v = c ^ (a & (c ^ b));

	v = ((v << 8) | (v >> 24)) ^ a ^ b ^ c;
	return ((v ^ (v >> 16)) & 0x1fff) << 2;
}

static inline unsigned int rg_hash(struct rg_tuple t)
{
	return rg_bucket(t.ports, t.dst, t.src);
}

/* get_hash_ipv6 at hw_nat.ko .text+0x1384 (6.18.55). Each address
 * word is in CPU byte order, in network word order from prefix to host.
 */
static inline unsigned int rg_hash6(const struct rg_tuple6 *t)
{
	return rg_bucket(t->ports ^ t->src[3] ^ t->dst[3],
			 t->dst[0] ^ t->src[2] ^ t->dst[2],
			 t->src[0] ^ t->src[1] ^ t->dst[1]);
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

static inline struct rg_l2 rg_l2_info(unsigned int type, const __u8 *dest,
				     const __u8 *src)
{
	return (struct rg_l2) {
		.type_vlan = type << 16,
		.dmac_hi = ((__u32)dest[0] << 24) | (dest[1] << 16) |
			   (dest[2] << 8) | dest[3],
		.dmac_lo_vlan = ((__u32)dest[4] << 24) | (dest[5] << 16),
		.smac_hi = ((__u32)src[0] << 24) | (src[1] << 16) |
			   (src[2] << 8) | src[3],
		.smac_lo_pppoe = ((__u32)src[4] << 24) | (src[5] << 16),
	};
}

static inline __u32 rg_ib1(unsigned int proto)
{
	/* BIND, decrement TTL/hop limit, cached. No keepalive or ageing. */
	return (2U << 28) | (1U << 24) | RG_FOE_IB1_CACHE | ((proto == 17U) << 30);
}

static inline __u32 rg_ib2(unsigned int port)
{
	return (port << 5) | (port << 18) | (1U << 10);
}

/* Only ADMA and the two GMACs. Port 10 requires a running MED-MCU. */
static inline int rg_encode(struct rg_foe *e, struct rg_tuple orig,
			    struct rg_tuple reply, unsigned int proto,
			    unsigned int port, const __u8 *dest, const __u8 *src)
{
	if (port > 2 || (proto != 6 && proto != 17))
		return 0;

	*e = (struct rg_foe) {
		.ib1 = rg_ib1(proto),
		.orig = orig,
		.ib2 = rg_ib2(port),
		.translated = rg_reverse(reply),
		.l2 = rg_l2_info(0x0800, dest, src),
	};
	return 1;
}

static inline int rg_encode6(struct rg_foe *e, const struct rg_tuple6 *key,
			     unsigned int proto, unsigned int port,
			     const __u8 *dest, const __u8 *src)
{
	if (port > 2 || (proto != 6 && proto != 17))
		return 0;

	*e = (struct rg_foe) {
		.ib1 = rg_ib1(proto) | RG_FOE_IPV6_ROUTE_5T,
		.v6 = {
			.orig = *key,
			.ib2 = rg_ib2(port),
			.l2 = rg_l2_info(0x86dd, dest, src),
		},
	};
	return 1;
}

#endif
