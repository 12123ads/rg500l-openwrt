/* Host fixture. The injected C contains the actual MT6890 descriptor parser,
 * mapping, assembly, enqueue, refill, credit and verified-stop cleanup paths. */
#include <assert.h>
#include <errno.h>
#include <stddef.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <linux/rg500l_med.h>

typedef int spinlock_t;
typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t dma_addr_t;
#define _DPMAIF_MED_SUPPORT_ 1
#define _DPMAIF_GEN98_CODA_ 1
#define HW_FRG_FEATURE_ENABLE 1
#define HW_CHECK_SUM_ENABLE 1
#define __iomem
#define DPMAIF_RXQ_NUM 1
#define DPMAIF_DL_BAT_ENTRY_SIZE 8192
#define DPMAIF_HW_FRG_PKTBUF 1920
#define MEDHW_SSR1_HNAT_HOST_DEC 0xb4
#define MEDHW_SSR1_DST_RB1_DEC 0xf4
#define MEDHW_SSR1_DST_RB1_WIDX 0xd0
#define MEDHW_BMP_FIFO2_SW_PUSH 0x34
#define BIT(n) (1U << (n))
#define min(a, b) ((a) < (b) ? (a) : (b))
#define DES_PT_MSG 1
#define DES_PT_PD 0
#define PKT_BUF_FRAG 1
#define DMA_FROM_DEVICE 1
#define CHECKSUM_NONE 0
#define CHECKSUM_UNNECESSARY 1
#define GFP_KERNEL 1
#define GFP_ATOMIC 0
#define L1_CACHE_ALIGN(x) (x)
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, value) ((x) = (value))
#define unlikely(x) (x)
#define wmb() ((void)0)
#define dma_wmb() ((void)0)
#define dma_rmb() ((void)0)
#define REFINE_BAT_OFFSET_REMOVE
#define MAX_SKB_FRAGS 17
#define TAG "rx"
#define KERN_ERR ""
#define DUMP_PREFIX_OFFSET 0
#define CCCI_DUMP_NORMAL 0
#define CCCI_DUMP_HISTORY 0
#define IN 0
#define spin_lock_irqsave(lock, flags) (assert(!*(lock)), *(lock) = 1, (flags) = 0)
#define spin_unlock_irqrestore(lock, flags) (assert(*(lock)), *(lock) = 0, (void)(flags))
#define smp_load_acquire(p) (*(p))
#define smp_mb() ((void)0)
#define container_of(p, type, field) ((type *)((char *)(p) - offsetof(type, field)))
#define time_after_eq(a, b) ((a) >= (b))
#define NOTIFY_RX_PUSH(q) ((void)(q))
#define flush_work(work) ((void)(work))
#define ccci_md_get_dev_by_id(id) ((void *)0)
#define CCCI_ERROR_LOG quiet
#define CCCI_DEBUG_LOG quiet
#define CCCI_MEM_LOG_TAG quiet
#define CCCI_NORMAL_LOG quiet
#define CCCI_NOTICE_LOG quiet
#define CCCI_HISTORY_TAG_LOG quiet
#define CCCI_HISTORY_LOG quiet
#define ccci_util_mem_dump(...) ((void)0)
#define print_hex_dump(...) ((void)0)
static void pr_notice(const char *fmt, ...) {}
#define pr_err pr_notice
enum { ALL_CLEAR, LOW_MEMORY, ERROR_STOP, ONCE_MORE };
static void quiet(int id, const char *tag, const char *fmt, ...) {}

struct page { unsigned char data[96]; bool released; };
struct sk_buff {
	_Alignas(8) unsigned char storage[128];
	unsigned char *head, *data;
	unsigned int tail, end, len, ip_summed, nr_frags, frag_size;
	struct page *frag[MAX_SKB_FRAGS];
	bool queued, freed, taken;
};
struct skb_list { unsigned int qlen, lock; };
struct ccci_skb_queue {
	struct skb_list skb_list;
	unsigned int enq_count, max_history, max_len;
};
struct lhif_header { u16 count; u8 flags, netif; };
struct ccci_header { u32 words[4]; };
#include "med-rx-types.h"

struct work_struct { bool queued; };
enum { HIFDPMAIF_STATE_PWRON = 1 };
static struct rg_med_owner owner;
static struct rg_med_link med_link = {.owner = &owner, .state = RG_MED_UP};
static struct work_struct med_rx_fault_work;
static void reset_link(void);

struct dpmaif_rx_queue {
	void *pit_base;
	unsigned int pit_size_cnt, index, pit_rd_idx, pit_rel_rd_idx, pit_wr_idx;
	unsigned int pit_dp, med_messages, med_dropped, cur_chn_idx, check_sum;
	u16 med_refill[2];
	bool que_started, med_rx_fault, med_csum_verified;
	int skb_idx, budget;
	unsigned int rx_processing, ipi_processing, should_ipi_re_process;
	struct work_struct dpmaif_rxq0_work;
	bool dpmaif_rxq0_task;
	void *worker;
	struct dpmaif_bat_request bat_req, bat_frag;
	struct ccci_skb_queue skb_list;
};
#define DPMAIF_TXQ_NUM 4
#define ccci_hif_get_by_id(id) dpmaif_ctrl
#define wake_up_interruptible_all(wq) (++*(wq))
struct hif_dpmaif_ctrl {
	struct { unsigned int req_wq; } txq[DPMAIF_TXQ_NUM];
	struct dpmaif_rx_queue rxq[1];
	unsigned int md_id, wakeup_src, dpmaif_state;
	unsigned int *rx_wakelock;
	void *dpmaif_naddr_medhw_bmp_base, *dpmaif_naddr_medhw_ssr1_base;
	struct { unsigned long latest_q_rx_isr_time[1], latest_q_rx_time[1]; } traffic_info;
};
static struct hif_dpmaif_ctrl ctrl, *dpmaif_ctrl = &ctrl;
static unsigned long jiffies;
static unsigned int wake_refs, relax_count, producer_reads;
static bool reset_on_dec, reset_on_map, reset_on_fifo_done, reset_on_handoff;
#define local_clock() jiffies
#define atomic_read(p) (*(p))
#define atomic_set(p, v) (*(p) = (v))
static unsigned int atomic_xchg(unsigned int *p, unsigned int v)
{
	unsigned int old = *p;
	*p = v;
	return old;
}
static void __pm_stay_awake(unsigned int *ref) { assert(!*ref); (*ref)++; }
static void __pm_relax(unsigned int *ref) { assert(*ref == 1); (*ref)--; relax_count++; }
static void tasklet_hi_schedule(bool *queued) { assert(!*queued); *queued = true; }
static void queue_work(void *worker, struct work_struct *work)
{
	assert(!work->queued);
	work->queued = true;
}
static void schedule_work(struct work_struct *work) { work->queued = true; }
static void ccci_md_add_log_history(void *ctx, int dir, int q, struct ccci_header *hdr, int drop) {}
static void dpmaif_dump_rxq_remain(void *ctx, int n, int v) {}
static int atomic_cmpxchg(unsigned int *val, int from, int to)
{
	unsigned int old = *val;
	if (old == (unsigned int)from) *val = to;
	return old;
}

static struct sk_buff skbs[8], *original;
static struct page pages[8];
static unsigned int nskbs, npages, unmaps[2], recycles[2], host_dec, hook_calls;
static bool oom[2], fifo_timeout, pit_timeout, use_hook, hook_takes, queue_overflow;
static unsigned int msg_checksum, expected_checksum = CHECKSUM_UNNECESSARY;
static int hook_result = 1;
static u32 bmp_regs[0x40 / 4], ssr_regs[0x100 / 4];
static unsigned int producer, pit_writes, returned, host_rd = 5779;
struct mapping { unsigned int len, type; bool live; };
static struct mapping maps[16];
static unsigned int nmaps;
#define RX_DMA_BASE UINT64_C(0x100000000)
static unsigned int map_index(dma_addr_t addr)
{
	dma_addr_t offset = addr - RX_DMA_BASE;
	assert(addr > RX_DMA_BASE && offset % 256 == 0 && offset / 256 <= nmaps);
	return offset / 256;
}
static dma_addr_t map_buffer(unsigned int len, unsigned int type)
{
	assert(nmaps + 1 < sizeof(maps) / sizeof(maps[0]));
	assert(!med_link.lock);
	maps[++nmaps] = (struct mapping){len, type, true};
	if (reset_on_map) {
		reset_on_map = false;
		reset_link();
	}
	return RX_DMA_BASE + nmaps * 256;
}
static void unmap(dma_addr_t bus, unsigned int len, unsigned int type)
{
	struct mapping *m = &maps[map_index(bus)];
	assert(m->live && m->type == type && m->len == len);
	m->live = false;
	unmaps[type]++;
}
#define dma_map_single(dev, ptr, len, dir) map_buffer(len, 0)
#define dma_map_page(dev, pg, off, len, dir) map_buffer(len, 1)
#define dma_unmap_single(dev, bus, len, dir) unmap(bus, len, 0)
#define dma_unmap_page(dev, bus, len, dir) unmap(bus, len, 1)
#define dma_mapping_error(dev, addr) (!(addr))

static struct sk_buff *__dev_alloc_skb(unsigned int len, int flags)
{
	if (oom[0]) return NULL;
	assert(nskbs < sizeof(skbs) / sizeof(skbs[0]) && len <= 96);
	struct sk_buff *s = &skbs[nskbs++];
	s->head = s->storage;
	s->data = s->head + 32;
	s->tail = 32;
	s->end = 32 + len;
	return s;
}
static void *netdev_alloc_frag(unsigned int len)
{
	if (oom[1]) return NULL;
	assert(npages < sizeof(pages) / sizeof(pages[0]) && len <= sizeof(pages[0].data));
	return pages[npages++].data;
}
#define virt_to_head_page(ptr) ((struct page *)(ptr))
#define page_address(pg) ((void *)(pg)->data)
#define skb_data_size(s) ((s)->end - (unsigned int)((s)->data - (s)->head))
#define skb_reset_tail_pointer(s) ((s)->tail = (s)->data - (s)->head)
#define skb_shinfo(s) (s)
static void put_page(struct page *p) { assert(!p->released); p->released = true; }
static void ccci_free_skb(struct sk_buff *s)
{
	assert(!s->freed && !s->queued && !s->taken);
	s->freed = true;
	for (unsigned int i = 0; i < s->nr_frags; i++)
		put_page(s->frag[i]);
}
#define dev_kfree_skb_any ccci_free_skb
static void skb_put(struct sk_buff *s, unsigned int n) { s->tail += n; s->len += n; }
static void *skb_push(struct sk_buff *s, unsigned int n)
{
	assert(!s->taken && s->data >= s->head + n);
	s->len += n;
	s->data -= n;
	return s->data;
}
static void skb_add_rx_frag(struct sk_buff *s, unsigned int n, struct page *p,
			    unsigned int off, unsigned int len, unsigned int alloc)
{
	assert(n == s->nr_frags && n < MAX_SKB_FRAGS && !off && len <= alloc && !p->released);
	s->frag[s->nr_frags++] = p;
	s->frag_size += len;
	s->len += len;
}
static void __skb_queue_tail(struct skb_list *list, struct sk_buff *s)
{
	assert(!s->queued && !s->freed && !s->taken);
	s->queued = true;
	list->qlen++;
	if (reset_on_handoff) {
		reset_on_handoff = false;
		reset_link();
	}
}
static void credit(unsigned int reg, unsigned int value)
{
	assert(reg == MEDHW_SSR1_HNAT_HOST_DEC && value == 0x80000001);
	host_dec++;
	host_rd = (host_rd + 1) % 5780;
}
#ifdef CONFIG_HW_NAT
int (*ppe_hook_rx_modem)(struct sk_buff *, u8, u8);
static int vendor_rx(struct sk_buff *skb, u8 drop, u8 chan)
{
	assert(skb == original && !skb->queued && !skb->freed);
	assert(drop == ctrl.rxq[0].pit_dp && chan == (drop ? 255 : 3));
	assert(skb->ip_summed == expected_checksum && !med_link.lock);
	if (skb->nr_frags)
		assert(recycles[1] == skb->nr_frags);
	hook_calls++;
	credit(MEDHW_SSR1_HNAT_HOST_DEC, 0x80000001);
	if (reset_on_handoff) {
		reset_on_handoff = false;
		reset_link();
	}
	if (hook_takes) {
		assert(!drop);
		skb->taken = true;
		return 0;
	}
	return hook_result;
}
#endif
static void write_ssr(unsigned int reg, u32 value)
{
	if (reg == MEDHW_SSR1_HNAT_HOST_DEC) {
		credit(reg, value);
		return;
	}
	assert(reg == 0xf4 && (value & ~0x3ffffU) == 0x80000000U);
	pit_writes++;
	if (!pit_timeout)
		returned += value & 0x3ffff;
}
static u32 read_ssr(unsigned int reg)
{
	if (reg == 0xd0) {
		producer_reads++;
		return producer;
	}
	assert(reg == 0xf4);
	if (reset_on_dec) {
		reset_on_dec = false;
		reset_link();
	}
	return pit_timeout ? BIT(31) : 0;
}
static void write_fifo(unsigned int reg, u32 cmd)
{
	bool frag = cmd & BIT(27);
	unsigned int bid = cmd & 0xffff;
	struct dpmaif_bat_request *r = frag ? &ctrl.rxq[0].bat_frag : &ctrl.rxq[0].bat_req;
	struct dpmaif_bat_t *table = r->bat_base;

	assert(reg == 0x34 && (cmd & ~BIT(27)) == (0x90010000U | bid));
	assert(bid < r->bat_size_cnt);
	dma_addr_t addr = (dma_addr_t)table[bid].buffer_addr_ext << 32 | table[bid].p_buffer_addr;
	assert(maps[map_index(addr)].live && maps[map_index(addr)].type == (unsigned int)frag);
	if (frag)
		assert(host_dec == recycles[0]);
	else
		assert(host_dec == recycles[0] + 1);
	recycles[frag]++;
}
static u32 read_fifo(unsigned int reg)
{
	assert(reg == 0x34);
	if (reset_on_fifo_done) {
		reset_on_fifo_done = false;
		reset_link();
	}
	return fifo_timeout ? BIT(31) : 0;
}
static void write_med(void *reg, u32 value)
{
	assert(med_link.lock && med_link.state != RG_MED_FAULT);
	if (reg == &bmp_regs[0x34 / 4])
		write_fifo(0x34, value);
	else if (reg == &ssr_regs[0xb4 / 4])
		write_ssr(0xb4, value);
	else {
		assert(reg == &ssr_regs[0xf4 / 4]);
		write_ssr(0xf4, value);
	}
}
#define dpmaif_write32(base, offset, value) write_med((base) + (offset), (value))
#define DPMA_READ_MED_SSR1 read_ssr
#define DPMA_READ_MED_BMP read_fifo
#include "med-rx-registers.h"

#include "med-rx-driver.h"

static struct dpmaifq_normal_pit ring[8];
static struct dpmaif_bat_t bats[2][4];
static struct dpmaif_bat_skb_t heads[4];
static struct dpmaif_bat_page_t frags[4];
static struct dpmaif_rx_queue *q = &ctrl.rxq[0];

static void prepare(bool drop, bool fragment)
{
	ctrl.dpmaif_state = HIFDPMAIF_STATE_PWRON;
	ctrl.dpmaif_naddr_medhw_bmp_base = bmp_regs;
	ctrl.dpmaif_naddr_medhw_ssr1_base = ssr_regs;
	ctrl.rx_wakelock = &wake_refs;
	med_link.rx = dpmaif_ipi_rx_request;
	q->budget = 8;
	q->pit_base = ring;
	q->pit_size_cnt = 8;
	q->pit_rd_idx = q->pit_rel_rd_idx = 6;
	q->skb_idx = -1;
	q->que_started = true;
	q->skb_list.max_len = 4;
	q->bat_req = (struct dpmaif_bat_request){.bat_base = bats[0], .bat_size_cnt = 4,
		.bat_skb_ptr = heads, .pkt_buf_sz = 64};
	q->bat_frag = (struct dpmaif_bat_request){.bat_base = bats[1], .bat_size_cnt = 4,
		.bat_skb_ptr = frags, .pkt_buf_sz = 64};
	assert(dpmaif_alloc_med_rx_buf(&q->bat_req, 0, 1, 0, 1) == 0);
	original = heads[0].skb;
	memcpy(original->data, "head", 4);
	u32 msg[] = {1 | (msg_checksum << 2) | (3U << 16) | ((u32)drop << 31), 0, 0, 0};
	_Static_assert(sizeof(msg) == 16 && sizeof(ring[0]) == 16, "Gen98 PIT");
	memcpy(&ring[6], msg, sizeof(msg));
	ring[7] = (struct dpmaifq_normal_pit){.data_len = 4, .p_data_addr = (u32)heads[0].data_phy_addr,
		.data_addr_ext = heads[0].data_phy_addr >> 32, .c_bit = fragment};
	producer = 0;
	if (fragment) {
		assert(dpmaif_alloc_med_rx_frag(&q->bat_frag, 0, 1, 0, 1) == 0);
		memcpy(frags[0].page->data, "tail", 4);
		ring[0] = (struct dpmaifq_normal_pit){.buffer_type = PKT_BUF_FRAG, .data_len = 4,
			.p_data_addr = (u32)frags[0].data_phy_addr, .data_addr_ext = frags[0].data_phy_addr >> 32};
		producer = 1;
	}
}
static int collect(void) { return dpmaif_rx_med_data_collect(&ctrl, 0, 8, 1); }
static void handed_off(bool drop, bool fragment)
{
	assert(host_dec == 1 && host_rd == 0 && hook_calls == (unsigned int)use_hook);
	bool freed = drop || (queue_overflow && !hook_takes);
	bool queued = !freed && !hook_takes;
	assert(original->queued == queued && original->freed == freed && original->taken == hook_takes);
	assert(q->med_dropped == (unsigned int)freed && original->ip_summed == expected_checksum);
	unsigned int prefix = !drop && !hook_takes ? sizeof(struct lhif_header) : 0;
	assert(original->len == prefix + (fragment ? 8 : 4));
	assert(!memcmp(original->data + prefix, "head", 4));
	if (queued) assert(((struct lhif_header *)original->data)->netif == 3);
	if (fragment) {
		assert(original->nr_frags == 1 && original->frag_size == 4);
		assert(!memcmp(original->frag[0]->data, "tail", 4));
	}
	assert(unmaps[0] == 1 && unmaps[1] == (unsigned int)fragment);
}
static void consumed(bool drop, bool fragment)
{
	handed_off(drop, fragment);
	assert(q->pit_rd_idx == producer && q->pit_rel_rd_idx == producer);
	assert(returned == (fragment ? 3U : 2U));
}

static int receive_irq(unsigned int bit, u32 a, u32 b)
{
	const u32 words[2] = {a, b};

	return rg_med_irq(&owner, RG_MED_MBOX, bit, words, 2);
}

static void reset_link(void)
{
	assert(receive_irq(rg_med_reply_pin.bit, 5, 5) == -EIO);
	assert(med_link.state == RG_MED_FAULT);
}

static void run_tasklet(void)
{
	assert(q->dpmaif_rxq0_task);
	q->dpmaif_rxq0_task = false;
	dpmaif_rxq0_tasklet((unsigned long)&ctrl);
}

static void run_retry(void)
{
	assert(q->dpmaif_rxq0_work.queued);
	q->dpmaif_rxq0_work.queued = false;
	dpmaif_rxq0_work(&q->dpmaif_rxq0_work);
}

static void deferred_rx(const char *name)
{
	assert(receive_irq(rg_med_rx_pin.bit, 0, 0) == 0);
	assert(receive_irq(rg_med_rx_pin.bit, 0, 0) == 0);
	assert(q->dpmaif_rxq0_task && q->ipi_processing && q->should_ipi_re_process);
	assert(wake_refs == 1);

	if (!strcmp(name, "queued-tasklet") || !strcmp(name, "stopped-queue")) {
		if (!strcmp(name, "queued-tasklet"))
			reset_link();
		else
			q->que_started = false;
		run_tasklet();
		assert(!producer_reads && !pit_writes && !host_dec && !unmaps[0] && !recycles[0]);
		assert(!original->queued && heads[0].skb == original);
	} else if (!strcmp(name, "fault-budget") || !strcmp(name, "fault-memory")) {
		/* The IRQ lands on completion of the first PIT DEC. Ordinarily
		 * a budget exit schedules a tasklet and a full list queues work. */
		if (!strcmp(name, "fault-budget"))
			q->budget = 1;
		else
			q->skb_list.skb_list.qlen = q->skb_list.max_len;
		reset_on_dec = true;
		run_tasklet();
		assert(!reset_on_dec && returned == 1 && producer_reads == 1);
		assert(q->pit_rd_idx == 7 && !unmaps[0] && !host_dec && !recycles[0]);
	} else if (!strcmp(name, "fault-between-refills")) {
		/* Completion of the fragment FIFO2 command precedes the next
		 * head allocation when both BAT slots need a replacement. */
		reset_on_fifo_done = true;
		run_tasklet();
		assert(!reset_on_fifo_done && recycles[1] == 1 && !q->med_refill[1]);
		assert(frags[0].page && maps[map_index(frags[0].data_phy_addr)].live);
		assert(nskbs == 1 && heads[0].skb == original && !recycles[0] && !q->med_refill[0]);
		assert(producer_reads == 1 && !host_dec && !pit_writes && !original->queued);
		assert(q->pit_rd_idx == 0 && q->pit_rel_rd_idx == 6 && original->nr_frags == 1);
	} else if (!strcmp(name, "fault-frag-map")) {
		reset_on_map = true;
		run_tasklet();
		assert(!reset_on_map && q->med_refill[1] && !recycles[1] && !recycles[0]);
		assert(frags[0].page && maps[map_index(frags[0].data_phy_addr)].live);
		assert(heads[0].skb == original && original->nr_frags == 1 && !original->queued);
		assert(q->pit_rd_idx == 0 && q->pit_rel_rd_idx == 6 && !host_dec && !pit_writes);
	} else if (!strcmp(name, "fault-head-done") || !strcmp(name, "fault-handoff")) {
		reset_on_fifo_done = !strcmp(name, "fault-head-done");
		reset_on_handoff = !reset_on_fifo_done;
		run_tasklet();
		assert(!reset_on_fifo_done && !reset_on_handoff && !pit_writes && host_dec == 1);
		assert(original->queued && q->pit_rd_idx == 7 && q->pit_rel_rd_idx == 6);
		if (!strcmp(name, "fault-head-done")) {
			assert(recycles[0] == 1 && heads[0].skb != original && !q->med_refill[0]);
			assert(maps[map_index(heads[0].data_phy_addr)].live);
		} else {
			assert(!recycles[0] && !heads[0].skb && q->med_refill[0]);
		}
	} else {
		/* Deliver the packet, fail its refill and leave a real work item. */
		oom[0] = true;
		run_tasklet();
		assert(q->dpmaif_rxq0_work.queued && !q->dpmaif_rxq0_task);
		assert(q->ipi_processing && wake_refs == 1 && !relax_count);
		assert(producer_reads == 1 && returned == 1 && host_dec == 1);
		assert(q->pit_rd_idx == 7 && q->pit_rel_rd_idx == 7);
		assert(q->med_refill[0] && !recycles[0]);
		assert(receive_irq(rg_med_rx_pin.bit, 0, 0) == 0);
		oom[0] = false;
		if (!strcmp(name, "queued-work")) {
			reset_link();
			run_retry();
			assert(producer_reads == 1 && !recycles[0] && !heads[0].skb);
		} else if (!strcmp(name, "fault-refill")) {
			reset_on_map = true;
			run_retry();
			assert(!reset_on_map && !recycles[0] && q->med_refill[0]);
			assert(heads[0].skb && maps[map_index(heads[0].data_phy_addr)].live);
		} else {
			assert(!strcmp(name, "healthy-retry"));
			run_retry();
			assert(q->dpmaif_rxq0_task && q->ipi_processing && !relax_count);
			run_tasklet();
			assert(recycles[0] == 1 && !q->med_refill[0] && original->queued);
		}
		assert(returned == (med_link.state == RG_MED_FAULT ? 1U : 2U));
		assert(host_dec == 1 && unmaps[0] == 1);
	}
	if (med_link.state == RG_MED_FAULT)
		assert(receive_irq(rg_med_rx_pin.bit, 0, 0) == -EPROTO);
	assert(!q->dpmaif_rxq0_task && !q->dpmaif_rxq0_work.queued);
	assert(!q->rx_processing && !q->ipi_processing && !q->should_ipi_re_process);
	assert(!wake_refs && relax_count == 1 && !med_rx_fault_work.queued);
}

int main(int argc, char **argv)
{
	assert(argc == 3);
	const char *name = argv[1];
	use_hook = atoi(argv[2]);
	hook_takes = !strncmp(name, "taken", 5);
	assert(!hook_takes || use_hook);
#ifdef CONFIG_HW_NAT
	ppe_hook_rx_modem = use_hook ? vendor_rx : NULL;
#else
	assert(!use_hook);
#endif
	bool drop = !strcmp(name, "drop") || !strcmp(name, "drop-refill") || !strcmp(name, "drop-zero");
	if (!strncmp(name, "checksum-", 9)) {
		msg_checksum = atoi(name + 9);
		expected_checksum = CHECKSUM_NONE;
	}
	if (!strcmp(name, "drop-zero"))
		hook_result = 0;
	if (!strcmp(name, "hook-negative"))
		hook_result = -EAGAIN;
	bool fragment = !strcmp(name, "frag-refill") || !strcmp(name, "split") ||
			!strcmp(name, "stop-partial") || !strcmp(name, "fragment-bid") ||
			!strcmp(name, "detached-page") || !strcmp(name, "partial-head") ||
			!strcmp(name, "deferred-fault-between-refills") || !strcmp(name, "deferred-fault-frag-map") ||
			!strcmp(name, "frag-fifo-timeout") || !strcmp(name, "frag-prefix-refill");
	prepare(drop, fragment);
	if (!strcmp(name, "checksum-missing")) {
		/* A subsequent head with no MSG must not inherit a prior success. */
		expected_checksum = CHECKSUM_UNNECESSARY;
		assert(collect() == ALL_CLEAR && original->ip_summed == CHECKSUM_UNNECESSARY);
		original = heads[0].skb;
		expected_checksum = CHECKSUM_NONE;
		ring[0] = ring[7];
		ring[0].p_data_addr = (u32)heads[0].data_phy_addr;
		producer = 1;
		assert(collect() == ALL_CLEAR && original->ip_summed == CHECKSUM_NONE);
		assert(host_dec == 2 && recycles[0] == 2 && returned == 3);
		return 0;
	}
	if (!strcmp(name, "taken-reset")) {
		reset_on_handoff = true;
		assert(collect() == ERROR_STOP && med_link.state == RG_MED_FAULT);
		assert(!reset_on_handoff && original->taken && !original->queued && !original->freed);
		assert(host_dec == 1 && hook_calls == 1 && !recycles[0] && !pit_writes);
		assert(q->pit_rd_idx == 7 && q->pit_rel_rd_idx == 6 && !heads[0].skb);
		return 0;
	}
	if (!strncmp(name, "deferred-", 9)) {
		deferred_rx(name + 9);
		return 0;
	}
	if (!strcmp(name, "fragment-bid") || !strcmp(name, "detached-page") ||
	    !strcmp(name, "partial-head")) {
		if (!strcmp(name, "fragment-bid"))
			ring[0].buffer_id = q->bat_frag.bat_size_cnt;
		else if (!strcmp(name, "detached-page"))
			frags[0].page = NULL;
		else
			ring[0] = ring[7];
		assert(collect() == ERROR_STOP && q->pit_rd_idx == 0 && returned == 2);
		assert(unmaps[0] == 1 && !unmaps[1] && !host_dec && !original->freed);
		return 0;
	}
	if (!strcmp(name, "pit-credit")) {
		q->pit_rel_rd_idx = 6; q->pit_rd_idx = 0; q->pit_wr_idx = 2;
		assert(dpmaifq_rel_rx_med_pit_entry(q, 3) == DATA_CHECK_FAIL);
		assert(!pit_writes && q->pit_rel_rd_idx == 6);
		assert(!dpmaifq_rel_rx_med_pit_entry(q, 2) && q->pit_rel_rd_idx == 0);
		assert(dpmaifq_rel_rx_med_pit_entry(q, 1) == DATA_CHECK_FAIL && pit_writes == 1);
		return 0;
	}
	if (!strcmp(name, "invalid-producer") || !strcmp(name, "producer-at-end")) {
		producer = !strcmp(name, "producer-at-end") ? q->pit_size_cnt : 0x10001;
		assert(collect() == ERROR_STOP && !pit_writes && !unmaps[0]);
		return 0;
	}
	if (!strcmp(name, "bad-packet")) {
		ring[7].h_bid = 1;
		assert(collect() == ERROR_STOP && !unmaps[0] && !host_dec);
		assert(q->pit_rd_idx == 7 && q->pit_rel_rd_idx == 7 && returned == 1);
		return 0;
	}
	if (!strcmp(name, "prefix-timeout")) {
		pit_timeout = true;
		assert(dpmaif_rx_med_data_collect(&ctrl, 0, 1, 0) == ERROR_STOP && !unmaps[0] && !host_dec);
		assert(q->pit_rd_idx == 7 && q->pit_rel_rd_idx == 6 && pit_writes == 1);
		pit_timeout = false;
		assert(collect() == ERROR_STOP && pit_writes == 1);
		return 0;
	}
	if (!strcmp(name, "pit-timeout")) {
		pit_timeout = true; oom[0] = true;
		assert(collect() == ERROR_STOP && q->pit_rel_rd_idx == 6 && pit_writes == 1);
		pit_timeout = false; oom[0] = false;
		assert(collect() == ERROR_STOP && pit_writes == 1 && unmaps[0] == 1);
		return 0;
	}
	if (!strcmp(name, "fifo-timeout") || !strcmp(name, "frag-fifo-timeout")) {
		fifo_timeout = true;
		assert(collect() == ERROR_STOP);
		assert(recycles[fragment] == 1 && returned == (fragment ? 2U : 1U));
		assert(q->pit_rd_idx == (fragment ? 0U : 7U) && q->pit_rel_rd_idx == q->pit_rd_idx);
		if (fragment)
			assert(!host_dec && heads[0].skb == original && !original->queued && !original->freed);
		else
			handed_off(drop, fragment);
		fifo_timeout = false;
		assert(collect() == ERROR_STOP && recycles[fragment] == 1 && q->med_refill[fragment]);
		return 0;
	}
	if (!strcmp(name, "list-full") || !strcmp(name, "taken-full")) {
		q->skb_list.skb_list.qlen = q->skb_list.max_len;
		if (use_hook) {
			queue_overflow = true;
			assert(collect() == ALL_CLEAR && recycles[0] == 1);
			consumed(drop, fragment);
			return 0;
		}
		assert(collect() == LOW_MEMORY);
		assert(q->pit_rd_idx == 7 && q->pit_rel_rd_idx == 7 && returned == 1);
		assert(!host_dec && !unmaps[0] && !original->queued && !original->freed);
		q->skb_list.skb_list.qlen = 0;
	}
	if (!strcmp(name, "split") || !strcmp(name, "stop-partial")) {
		producer = 0;
		assert(collect() == ALL_CLEAR && !host_dec && !frags[0].page->released);
		assert(unmaps[0] == 1 && !unmaps[1] && !original->queued);
		if (!strcmp(name, "stop-partial")) {
			assert(dpmaif_stop_rxq(q) == 0);
			assert(original->freed && unmaps[0] == 1 && unmaps[1] == 1);
			return 0;
		}
		producer = 1;
	}
	if (!strcmp(name, "frag-prefix-refill")) {
		ring[0].c_bit = 1;
		oom[1] = true;
		assert(collect() == LOW_MEMORY && returned == 2 && !host_dec);
		oom[1] = false;
		assert(collect() == ALL_CLEAR && returned == 3 && !host_dec);
		assert(!original->queued && original->nr_frags == 1 && recycles[1] == 1 && !recycles[0]);
		memcpy(frags[0].page->data, "last", 4);
		ring[1] = ring[0];
		ring[1].p_data_addr = (u32)frags[0].data_phy_addr;
		ring[1].c_bit = 0;
		producer = 2;
		assert(collect() == ALL_CLEAR && unmaps[1] == 2 && recycles[1] == 2 && recycles[0] == 1);
		assert(host_dec == 1 && returned == 4 && original->queued && original->nr_frags == 2);
		assert(!memcmp(original->frag[0]->data, "tail", 4) && !memcmp(original->frag[1]->data, "last", 4));
		return 0;
	}
	if (strstr(name, "refill")) {
		oom[0] = true;
		oom[1] = fragment;
		assert(collect() == LOW_MEMORY);
		assert(!recycles[0] && !recycles[1]);
		assert(q->pit_rd_idx == (fragment ? 0U : 7U) && q->pit_rel_rd_idx == q->pit_rd_idx);
		assert(returned == (fragment ? 2U : 1U));
		if (fragment) {
			assert(!host_dec && !hook_calls && !original->queued && original->nr_frags == 1);
			assert(collect() == LOW_MEMORY && unmaps[1] == 1 && !host_dec);
			oom[1] = false;
			assert(collect() == LOW_MEMORY && recycles[1] == 1 && !recycles[0]);
		}
		handed_off(drop, fragment);
		assert(collect() == LOW_MEMORY && host_dec == 1 && !recycles[0]);
		assert(returned == (fragment ? 2U : 1U) && unmaps[0] == 1);
		oom[0] = false;
	}
	assert(collect() == ALL_CLEAR);
	consumed(drop, fragment);
	assert(recycles[0] == 1 && recycles[1] == (unsigned int)fragment);
	assert(heads[0].skb != original && maps[map_index(heads[0].data_phy_addr)].live);
	assert(collect() == ALL_CLEAR && host_dec == 1 && recycles[0] == 1);
	return 0;
}
