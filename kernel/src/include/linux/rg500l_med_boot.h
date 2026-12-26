/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_MED_BOOT_H
#define RG500L_MED_BOOT_H

#include <linux/types.h>
#include "rg500l_med.h"

/* Pure pin, logger and SMC-protocol helpers for the isolated RG500L MED
 * first-start trial. Everything here is testable without hardware.
 *
 * Pin geometry comes from the stock MT6890 mailbox allocator
 * (mbox_setup_pin_table, 500L 6.18.55 Image +0x55e770): every pin occupies
 * round_up(words, 2) u32s, receive pins continue after the transmit total
 * of the same mailbox, and the doorbell bit is word / 2. The DT tables
 * (mt6890.dtsi send_table / recv_table) are the only input. */

#define RG_MED_MBOX_STRIDE	0x100U
#define RG_MED_MBOX_SET		0x100U
#define RG_MED_MBOX_CLR		0x10cU
#define RG_MED_MBOX_WORDS	(RG_MED_MBOX_STRIDE / 4U)
/* Doorbell bits: one per two-word slot, so bit < 32 for a 0x100 window. */
#define RG_MED_MBOX_BITS	(RG_MED_MBOX_WORDS / 2U)

/* medmcu@15f00000 reg / reg-names, verified against the live DT. */
#define RG_MED_MBOX1_BASE	0x15ffc000U
#define RG_MED_MBOX1_SET	(RG_MED_MBOX1_BASE + RG_MED_MBOX_SET)
#define RG_MED_MBOX1_CLR	(RG_MED_MBOX1_BASE + RG_MED_MBOX_CLR)
#define RG_MED_MBOX3_BASE	0x15ffe000U
#define RG_MED_MBOX3_SET	(RG_MED_MBOX3_BASE + RG_MED_MBOX_SET)
#define RG_MED_MBOX3_CLR	(RG_MED_MBOX3_BASE + RG_MED_MBOX_CLR)

/* MBOX1 carries IPI 9 (core 0 ready) and IPI 8 (error); MBOX3 carries
 * IPI 29 (ready), 28/27 (logger) and 26 (error). One GIC SPI per box. */
#define RG_MED_MBOX1_IRQ	421
#define RG_MED_MBOX3_IRQ	423

#define RG_MED_SIP_MEDMCU	0xc2000528U
#define RG_MED_OP_RESV_MEM	8U
#define RG_MED_OP_RSTN_CLR	2U
#define RG_MED_OP_LOG_DRAM	9U

/* Logger block 0 control header, little-endian u32s at offsets 0x00..0x1c. */
#define RG_MED_LOG_MAGIC	0x504c5402U
#define RG_MED_LOG_BLOCK_SIZE	0x180000U
#define RG_MED_LOG_RING_OFFSET	0x20U
#define RG_MED_LOG_RING_SIZE	0x100000U
#define RG_MED_LOG_RD_CURSOR	0x18U
#define RG_MED_LOG_WR_CURSOR	0x1cU
#define RG_MED_LOG_ENABLE	0x08U
#define RG_MED_LOG_MIN_BLOCK	(RG_MED_LOG_RING_OFFSET + RG_MED_LOG_RING_SIZE + 1U)

/* Trial RV33 payload: write cursor, read cursor, then 3072 bytes. */
#define RG_MED_LOG_SRAM_OFFSET	0x13000U
#define RG_MED_LOG_SRAM_SIZE	0xc08U

#define RG_MED_BOOT_ARRAY(a)	(sizeof(a) / sizeof((a)[0]))
#define RG_MED_BOOT_BIT(n)	(1U << (n))

/* Stock scp_logger_init rejects a block not strictly larger than
 * 0x100020; MED logger_dram_register requires the ring to fit. The
 * fixed block-0 size satisfies both. */
_Static_assert(RG_MED_LOG_BLOCK_SIZE >= RG_MED_LOG_MIN_BLOCK, "MED logger block 0 too small");
_Static_assert(RG_MED_LOG_BLOCK_SIZE == 0x180000U, "MED logger block 0 is the first LK region");
_Static_assert(RG_MED_MBOX_WORDS == 64U, "MED mailbox window is 0x100 bytes");

struct rg_med_boot_pin {
	__u8 id, word, length, bit;
	/* Receive option of the DT entry (0 or 1); transmit entries carry 0.
	 * Every pin this trial dispatches expects 0. */
	__u8 option;
};

/* AP pin assignments from the 500L DT tables. */
#define RG_MED_BOOT_IPI_ERROR_A	8U
#define RG_MED_BOOT_IPI_READY_A	9U
#define RG_MED_BOOT_IPI_ERROR_B	26U
#define RG_MED_BOOT_IPI_WAKE	27U
#define RG_MED_BOOT_IPI_LOGGER	28U
#define RG_MED_BOOT_IPI_READY_B	29U
#define RG_MED_BOOT_IPI_LOG_REPLY 22U
#define RG_MED_BOOT_ERROR_WORDS	10U
#define RG_MED_BOOT_LOGGER_WORDS 5U

/* Transmit totals: where the receive pins of each mailbox start. */
#define RG_MED_BOOT_MBOX1_TX_WORDS	8U
#define RG_MED_BOOT_MBOX3_TX_WORDS	20U

static const struct rg_med_boot_pin rg_med_boot_error_a = { RG_MED_BOOT_IPI_ERROR_A, 10, 10, 5, 0 };
static const struct rg_med_boot_pin rg_med_boot_ready_a = { RG_MED_BOOT_IPI_READY_A, 20, 1, 10, 0 };
static const struct rg_med_boot_pin rg_med_boot_error_b = { RG_MED_BOOT_IPI_ERROR_B, 22, 10, 11, 0 };
static const struct rg_med_boot_pin rg_med_boot_wake = { RG_MED_BOOT_IPI_WAKE, 32, 1, 16, 0 };
static const struct rg_med_boot_pin rg_med_boot_logger = { RG_MED_BOOT_IPI_LOGGER, 34, 5, 17, 0 };
static const struct rg_med_boot_pin rg_med_boot_ready_b = { RG_MED_BOOT_IPI_READY_B, 40, 1, 20, 0 };
/* The AP sends the logger registration on MBOX3 transmit pin 22. */
static const struct rg_med_boot_pin rg_med_boot_log_reply = { RG_MED_BOOT_IPI_LOG_REPLY, 14, 2, 7, 0 };

struct rg_med_logger_req {
	__u32 ctrl_offset, word[RG_MED_BOOT_LOGGER_WORDS];
};

static inline __u32 rg_med_boot_min(__u32 a, __u32 b)
{
	return a < b ? a : b;
}

static inline int rg_med_boot_same(const void *a, const void *b, unsigned int n)
{
	const __u8 *x = a, *y = b;
	unsigned int i;

	for (i = 0; i < n; i++)
		if (x[i] != y[i])
			return 0;
	return 1;
}

static inline int rg_med_boot_streq(const char *a, const char *b)
{
	while (*a && *a == *b) {
		a++;
		b++;
	}
	return *a == *b;
}

/* The firmware IPI device has 33 IDs (0..32); option is 0 or 1. */
#define RG_MED_BOOT_MAX_ID	32U

/* Recompute every pin of one table exactly as the stock allocator does.
 * Returns the number of pins placed, or 0 on any malformed entry: id out
 * of the 33-ID range, a word count that is zero or would overflow the
 * u8 pin record, an offset that runs past the window, a duplicate id, or
 * a receive option other than 0 or 1. Entries carry (id, mbox, words[, option]). */
static inline unsigned int rg_med_boot_place(const __u32 *table, int count, int tx,
					      unsigned int mbox, __u32 start,
					      struct rg_med_boot_pin *out, unsigned int room)
{
	const unsigned int width = tx ? 3 : 4;
	unsigned int placed = 0, word = start;
	int i, j;

	if (count <= 0 || (unsigned int)count % width)
		return 0;
	for (i = 0; i < count; i += width) {
		__u32 id = table[i], words = table[i + 2], rounded;

		if (table[i + 1] != mbox)
			continue;
		if (!tx && table[i + 3] > 1)
			return 0;
		if (!words || id > RG_MED_BOOT_MAX_ID || placed >= room)
			return 0;
		/* Every pin must fit the u8 record fields and the window. */
		if (word > RG_MED_MBOX_WORDS || words > RG_MED_MBOX_WORDS - word)
			return 0;
		rounded = (words + 1) & ~1U;
		if (rounded > RG_MED_MBOX_WORDS - word || word / 2 >= RG_MED_MBOX_BITS)
			return 0;
		for (j = 0; j < (int)placed; j++)
			if (out[j].id == id)
				return 0;
		if (out) {
			out[placed].id = id;
			out[placed].word = word;
			out[placed].length = words;
			out[placed].bit = word / 2;
			out[placed].option = tx ? 0 : table[i + 3];
		}
		placed++;
		word += rounded;
	}
	return placed;
}

/* Find one pin in a DT table and verify it against the expected record.
 * Every pin this trial dispatches is a plain notification: its receive
 * option, when the table declares one, must be 0. */
static inline int rg_med_boot_pin_matches(const __u32 *table, int count, int tx,
					  const struct rg_med_boot_pin *pin, unsigned int mbox,
					  unsigned int start)
{
	struct rg_med_boot_pin found[RG_MED_MBOX_BITS];
	unsigned int n = rg_med_boot_place(table, count, tx, mbox, start, found,
					   RG_MED_BOOT_ARRAY(found));
	unsigned int i;

	for (i = 0; i < n; i++) {
		if (found[i].id != pin->id)
			continue;
		return found[i].word == pin->word && found[i].length == pin->length &&
		       found[i].bit == pin->bit && found[i].option == pin->option;
	}
	return 0;
}

/* Transmit total of one mailbox: where its receive pins start. The total
 * must fit the window and every placed offset must be contiguous. */
static inline int rg_med_boot_tx_words(const __u32 *table, int count, unsigned int mbox,
				       unsigned int *words)
{
	struct rg_med_boot_pin found[RG_MED_MBOX_BITS];
	unsigned int n = rg_med_boot_place(table, count, 1, mbox, 0, found,
					   RG_MED_BOOT_ARRAY(found));
	unsigned int i, total = 0;

	if (!n)
		return 0;
	for (i = 0; i < n; i++) {
		if (found[i].word != total || found[i].length > RG_MED_MBOX_WORDS)
			return 0;
		total += (found[i].length + 1) & ~1U;
	}
	if (total > RG_MED_MBOX_WORDS)
		return 0;
	*words = total;
	return 1;
}

/* Validate the complete MBOX1 and MBOX3 geometry used by this trial
 * against the live DT tables. Any drift fails the probe. */
static inline int rg_med_boot_pins_valid(const __u32 *tx, int tx_count, const __u32 *rx,
					 int rx_count)
{
	static const struct rg_med_boot_pin *const mbox1[] = {
		&rg_med_boot_error_a, &rg_med_boot_ready_a,
	};
	static const struct rg_med_boot_pin *const mbox3[] = {
		&rg_med_boot_error_b, &rg_med_boot_wake, &rg_med_boot_logger, &rg_med_boot_ready_b,
	};
	__u32 start;
	unsigned int i;

	if (!rg_med_boot_tx_words(tx, tx_count, 1, &start) || start != RG_MED_BOOT_MBOX1_TX_WORDS)
		return 0;
	for (i = 0; i < RG_MED_BOOT_ARRAY(mbox1); i++)
		if (!rg_med_boot_pin_matches(rx, rx_count, 0, mbox1[i], 1, start))
			return 0;
	if (!rg_med_boot_tx_words(tx, tx_count, 3, &start) || start != RG_MED_BOOT_MBOX3_TX_WORDS)
		return 0;
	for (i = 0; i < RG_MED_BOOT_ARRAY(mbox3); i++)
		if (!rg_med_boot_pin_matches(rx, rx_count, 0, mbox3[i], 3, start))
			return 0;
	if (!rg_med_boot_pin_matches(tx, tx_count, 1, &rg_med_boot_log_reply, 3, 0))
		return 0;
	return 1;
}

/* Doorbell bit of a pin. */
static inline __u32 rg_med_boot_bit(const struct rg_med_boot_pin *pin)
{
	return RG_MED_BOOT_BIT(pin->bit);
}

/* Payload word offsets within the 0x100 mailbox window. */
static inline unsigned int rg_med_boot_word(const struct rg_med_boot_pin *pin, unsigned int i)
{
	return 4U * (pin->word + i);
}

/* Logger block-0 header exactly as stock scp_logger_init writes it. */
static inline void rg_med_boot_logger_header(__u32 *block0)
{
	block0[0] = RG_MED_LOG_MAGIC;
	block0[1] = 0x18;
	block0[2] = 0; /* AP logger enable */
	block0[3] = 0x18;
	block0[4] = RG_MED_LOG_RING_OFFSET;
	block0[5] = RG_MED_LOG_RING_SIZE;
	block0[6] = 0; /* read cursor, AP advances */
	block0[7] = 0; /* write cursor, MED advances */
}

/* These offsets come from the trial RV33 payload. The 500L OTA ships
 * the AP-side handler but no MCU payload to establish new SRAM offsets. */
static inline int rg_med_boot_logger_req_valid(const struct rg_med_logger_req *req)
{
	static const __u32 expect[RG_MED_BOOT_LOGGER_WORDS] = {
		0x13c08, 0x13008, 0x13004, 0x13000, 0xc00
	};

	return req && rg_med_boot_same(req->word, expect, sizeof(expect)) &&
	       req->word[0] == req->ctrl_offset;
}

/* Build the two-word IPI 22 reply: [block0_phys, block0_size]. */
static inline void rg_med_boot_logger_reply(__u32 block0_phys, __u32 reply[2])
{
	reply[0] = block0_phys;
	reply[1] = RG_MED_LOG_BLOCK_SIZE;
}

/* Length-only ring computation, exactly as stock scp_A_log_read_to_kmesg
 * (500L Image +0x55c5dc): copy up to the write cursor or to the end of the ring,
 * whichever is first, bounded by the caller's room. Invalid cursors yield
 * zero. The caller performs the actual copy from the mapped ring. */
static inline unsigned int rg_med_boot_logger_len(__u32 rd, __u32 wr, unsigned int room)
{
	unsigned int n;

	if (rd >= RG_MED_LOG_RING_SIZE || wr >= RG_MED_LOG_RING_SIZE || rd == wr)
		return 0;
	n = wr > rd ? wr - rd : RG_MED_LOG_RING_SIZE - rd;
	return rg_med_boot_min(n, room);
}

/* New read cursor after a drain of n bytes (stock: subtract 0x100000 past
 * the end of the ring). */
static inline __u32 rg_med_boot_logger_advance(__u32 rd, unsigned int n)
{
	rd += n;
	if (rd > RG_MED_LOG_RING_SIZE - 1U)
		rd -= RG_MED_LOG_RING_SIZE;
	return rd;
}

/* One medmcu@15f00000 "reg"/"reg-names" tuple as the DT declares it:
 * #address-cells = 2, #size-cells = 2, so four u32 cells per entry. */
struct rg_med_boot_reg {
	const char *name;
	__u64 base, size;
};

/* Pure resource predicate for the mailbox registers this trial maps.
 * @names is the reg-names list (count entries); @cells is the flat reg
 * property (4 * count cells). Every named tuple must exist exactly once
 * with the verified base and size, and no name may repeat. */
static inline int rg_med_boot_regs_valid(const char *const *names, int count,
					 const __u32 *cells, int cell_count,
					 const struct rg_med_boot_reg *want, int want_count)
{
	int i, j;

	if (!names || !cells || !want || count <= 0 || cell_count != 4 * count ||
	    want_count <= 0)
		return 0;
	for (i = 0; i < count; i++) {
		for (j = 0; j < i; j++)
			if (rg_med_boot_streq(names[i], names[j]))
				return 0;
	}
	for (i = 0; i < want_count; i++) {
		int found = 0;

		for (j = 0; j < count; j++) {
			__u64 hi = cells[4 * j], lo = cells[4 * j + 1];
			__u64 shi = cells[4 * j + 2], slo = cells[4 * j + 3];

			if (!rg_med_boot_streq(names[j], want[i].name))
				continue;
			if (found++)
				return 0;
			if (((hi << 32) | lo) != want[i].base || ((shi << 32) | slo) != want[i].size)
				return 0;
		}
		if (!found)
			return 0;
	}
	return 1;
}

/* The SRAM and mailbox tuples the provider maps, in DT order. */
#define RG_MED_BOOT_REG_COUNT	7

static const struct rg_med_boot_reg rg_med_boot_regs[RG_MED_BOOT_REG_COUNT] = {
	{ "scp_sram_base", 0x15d00000, RG_MED_SRAM },
	{ "mbox1_base", RG_MED_MBOX1_BASE, RG_MED_MBOX_STRIDE },
	{ "mbox1_set", RG_MED_MBOX1_SET, 4 },
	{ "mbox1_clr", RG_MED_MBOX1_CLR, 4 },
	{ "mbox3_base", RG_MED_MBOX3_BASE, RG_MED_MBOX_STRIDE },
	{ "mbox3_set", RG_MED_MBOX3_SET, 4 },
	{ "mbox3_clr", RG_MED_MBOX3_CLR, 4 },
};

/* Stock AP arguments to the MED secure monitor. */
struct rg_med_boot_smc {
	__u32 func, op;
	__u64 x2, x3;
};

/* scp_reset_flow(type 4), followed by the same timed release as cold boot.
 * scp_sys_full_reset passes the complete 64-bit L2TCM restore argument. */
static const struct rg_med_boot_smc rg_med_boot_reset[] = {
	{ RG_MED_SIP_MEDMCU, 1, 0, 0 }, /* RSTN_SET */
	{ RG_MED_SIP_MEDMCU, 12, 0, 1 }, /* REBOOT_STATUS(cpu 0, rebooting) */
	{ RG_MED_SIP_MEDMCU, 3, 0x4944484766aaaa66ULL, 0 }, /* L2TCM_RESTORE */
};

static inline void rg_med_boot_smc_resv(struct rg_med_boot_smc *c, __u64 desc_base)
{
	c->func = RG_MED_SIP_MEDMCU;
	c->op = RG_MED_OP_RESV_MEM;
	c->x2 = desc_base;
	c->x3 = 0x330000U;
}

static inline void rg_med_boot_smc_release(struct rg_med_boot_smc *c, __u64 now)
{
	c->func = RG_MED_SIP_MEDMCU;
	c->op = RG_MED_OP_RSTN_CLR;
	c->x2 = now;
	c->x3 = 0;
}

static inline void rg_med_boot_smc_logger(struct rg_med_boot_smc *c, __u64 block0_phys, __u32 ctrl)
{
	c->func = RG_MED_SIP_MEDMCU;
	c->op = RG_MED_OP_LOG_DRAM;
	c->x2 = block0_phys;
	c->x3 = ctrl;
}

/* The reservation outlives every core instance. */
enum rg_med_boot_state {
	RG_MED_BOOT_IDLE = 0,
	RG_MED_BOOT_BOUND,	 /* transport bound, no SMC yet */
	RG_MED_BOOT_RESETTING,	 /* previous core's packet tasks have stopped */
	RG_MED_BOOT_RELEASED,	 /* release SMC about to be issued */
	RG_MED_BOOT_READY,	 /* core 0 announced itself */
	RG_MED_BOOT_LOGGER_DONE, /* both ready and logger handshake completed */
	RG_MED_BOOT_FAULT,
};

#endif
