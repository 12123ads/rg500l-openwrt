/* Run the provider, all three mailbox IRQs and the retained-pool session
 * lifecycle. Simulate the OF, MMIO, DMA and workqueue kernel interfaces. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <linux/rg500l_med_boot.h>
#include <linux/rg500l_med_dma.h>

typedef uint32_t u32;
typedef __u64 u64, dma_addr_t, phys_addr_t;
typedef int spinlock_t, irqreturn_t;
struct device { const char *of_node; u64 *dma_mask; };
struct platform_device { struct device dev; };
struct work_struct { bool pending; void (*fn)(struct work_struct *); };
struct delayed_work { struct work_struct work; };
struct notifier_block { int (*notifier_call)(struct notifier_block *, unsigned long, void *); };
struct arm_smccc_res { unsigned long a0; };
#define __iomem
#define __force
#include "med-provider-types.h"

static struct rg_med_trial *trial;
static struct rg_med_link med_link;
static u64 mask;
static struct platform_device med = {.dev = {.dma_mask = &mask}};
static struct device ethernet;
static spinlock_t fe_lock;
static struct notifier_block *fault_nb;
static _Alignas(64) unsigned char reservation[RG_MED_SIZE];
static u32 fe_regs[0x4700 / 4], mbox1[64], mbox3[64];
static u32 set1, clr1, set3, clr3, mbox2[64], set2, clr2;
static unsigned int ops[16], calls, leases, grants, maps, unmaps, wakes, watchdogs;
static unsigned int irq_depth[] = {0, 1, 1, 1}, med_lifecycle, stop_acks, tx_wakes, md_asserts;
static unsigned int drain_sleeps, settle_after, fail_op, release_irq;
static bool retain_fe, move_ctx, stale_ready, fault_during_reset;
static u64 now_ns = 0x12345678000004d2ULL;
static unsigned int doorbells, mask_calls, sleeps, free_after;
static bool fail_mask, fail_map;

#define devm_device_add_group(dev, group) 0
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define IS_ENABLED(x) (x)
#define IS_ERR_OR_NULL(x) (!(x))
#define IS_ALIGNED(x, a) (!((x) & ((a) - 1)))
#define NSEC_PER_SEC 1000000000LL
#define mutex_lock(p) do { assert(!*(p)); ++*(p); } while (0)
#define mutex_unlock(p) do { assert(*(p) == 1); --*(p); } while (0)
#define EPROBE_DEFER 517
#define GFP_KERNEL 0
#define NOTIFY_DONE 0
#define IRQ_NONE 0
#define IRQ_HANDLED 1
#define BIT(n) (1U << (n))
#define U32_MAX UINT32_MAX
#define DMA_BIT_MASK(n) ((1ULL << (n)) - 1)
#define DMA_FROM_DEVICE 2
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, v) ((x) = (v))
#define smp_load_acquire(p) (*(p))
#define smp_store_release(p, v) (*(p) = (v))
#define spin_lock_init(p) (*(p) = 0)
#define spin_lock_irqsave(p, f) do { assert(!*(p)); *(p) = 1; (f) = 0; } while (0)
#define spin_unlock_irqrestore(p, f) do { assert(*(p)); *(p) = 0; (void)(f); } while (0)
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define dma_wmb() ((void)0)
#define dma_rmb() ((void)0)
#define mb() ((void)0)
#define cpu_relax() ((void)0)
#define lower_32_bits(x) ((u32)(x))
#define INIT_WORK(w, func) ((w)->fn = (func))
#define INIT_DELAYED_WORK(w, func) INIT_WORK(&(w)->work, func)
#define cancel_delayed_work(w) ((w)->work.pending = false)
#define schedule_delayed_work(w, delay) ((w)->work.pending = true)
#define schedule_work(w) ((w)->pending = true)
#define wake_up_all(w) (++wakes)
#define dev_err(dev, ...) ((void)0)
static int dev_err_probe(struct device *dev, int err, const char *fmt, ...) { return err; }
#define dev_info(dev, ...) ((void)0)
#define devm_kzalloc(dev, size, flags) calloc(1, size)
#define kvcalloc(n, size, flags) calloc(n, size)
#define kvfree(p) free(p)
#define netdev_alloc_frag(size) malloc(size)
#define skb_free_frag(p) free(p)
#define strscpy(buf, s, len) snprintf(buf, len, "%s", s)
#define platform_set_drvdata(p, t) ((void)0)
static const char *of_chosen = "chosen";
static int action_strings = 1, bool_len, rg_med_trial_driver, registrations;
static bool bool_present = true, other_marker, chosen_peer, is_pid1 = true;
#ifdef CONFIG_RG500L_MED_RESIDENT
static const char *chosen_action = "ab-a", *resident_case;
static struct device_node { int unused; } nand_node;
static bool nand_present = true, nand_peer, nand_trial;
#define PRIMARY_MARKER "rg500l,med-resident"
#define DECLARE_WAIT_QUEUE_HEAD(q) unsigned int q
#define wake_up(q) (++*(q))
#define msecs_to_jiffies(ms) (ms)
static void deliver_start_event(unsigned int timeout);
#define wait_event_timeout(q, ready, t) ((ready) || (deliver_start_event(t), (ready)))
static void ready(unsigned int irq);
static int rg_med_trial_probe(struct platform_device *pdev);
#else
#define PRIMARY_MARKER "rg500l,med-trial"
static const char *chosen_action = "med-peer";
static int panic_timeout;
static bool wdt_held = true;
#define rg_med_peer_watchdog_stopped() wdt_held
static struct dpmaif_rx_queue { bool que_started; u32 pit_rd_idx, pit_rel_rd_idx; } queue;
static struct diag_hif { int dpmaif_state; struct dpmaif_rx_queue *rxq; } hif = {1, &queue};
static struct diag_hif *dpmaif_ctrl = &hif;
static struct rg_med_mailbox *peer_box;
static struct rg_med_peer_sample peer_fault_sample;
static u32 peer_queued, peer_head_credits, peer_frag_credits, hw_reads;
#define HIFDPMAIF_STATE_PWRON 1
#define ktime_get_boottime_ns() 123456ULL
#define drv_dpmaif_dl_get_wridx(q) (++hw_reads, 23U)
#define drv_dpmaif_dl_get_med_wridx(q) (++hw_reads, 4U)
#define DPMA_READ_MED_SSR1(reg) (++hw_reads, 4U)
#define sysfs_emit(b, ...) sprintf(b, __VA_ARGS__)
#define sysfs_emit_at(b,n, ...) sprintf((b)+(n), __VA_ARGS__)
#endif
struct kobject;
struct kobj_attribute;
#define current 0
#define is_global_init(t) is_pid1
#define xchg(p, n) __atomic_exchange_n(p, n, __ATOMIC_SEQ_CST)
static int platform_driver_register(int *driver)
{
	assert(driver == &rg_med_trial_driver && is_pid1);
	registrations++;
#ifdef CONFIG_RG500L_MED_RESIDENT
	if (!strcmp(resident_case, "resident-registration-error"))
		return -ENOMEM;
	if (strcmp(resident_case, "resident-no-device"))
		rg_med_trial_probe(&med); /* Driver core can register with no bound device. */
#endif
	return 0;
}
static int of_property_count_strings(const char *node, const char *name)
{
	assert(node == of_chosen && !strcmp(name, "rg500l,action"));
	return action_strings;
}
static const char *of_find_property(const void *node, const char *name, int *len)
{
	bool present;

#ifdef CONFIG_RG500L_MED_RESIDENT
	if (node == &nand_node) {
		assert(!len);
		if (!strcmp(name, "rg500l,med-peer"))
			return nand_peer ? name : NULL;
		assert(!strcmp(name, "rg500l,med-trial"));
		return nand_trial ? name : NULL;
	}
#endif
	assert(node == of_chosen);
	if (!strcmp(name, PRIMARY_MARKER))
		present = bool_present;
	else if (!strcmp(name, "rg500l,med-peer"))
		present = chosen_peer;
	else {
		assert(!strcmp(name, "rg500l,med-trial") || !strcmp(name, "rg500l,med-resident"));
		present = other_marker;
	}
	if (len)
		*len = bool_len;
	return present ? name : NULL;
}
#define of_property_present(node, name) (!!of_find_property(node, name, NULL))
#ifdef CONFIG_RG500L_MED_RESIDENT
static struct device_node *of_find_node_by_path(const char *path)
{
	assert(!strcmp(path, "/nfi@11005000/nand@0"));
	return nand_present ? &nand_node : NULL;
}
#define of_node_put(node) ((void)(node))
#endif
#define ioremap_wc(addr, len) ((void *)reservation)
#define iounmap(ptr) ((void)0)
#define memset_io(p, v, n) memset(p, v, n)
#define platform_get_resource_byname(p, kind, name) (name)
#define platform_get_irq_byname(p, name) 2
#define request_irq(irq, func, attr, name, t) 0
#define free_irq(irq, t) ((void)0)
static void enable_irq(int irq);
static void disable_irq(int irq)
{
	assert((irq == 1 || irq == 3) && med_lifecycle && !trial->state_lock && !med_link.lock);
	irq_depth[irq]++;
}
#define disable_irq_nosync(irq) (++irq_depth[irq])
static void cancel_work_sync(struct work_struct *w)
{
	assert(irq_depth[1] && irq_depth[3] && med_lifecycle && !trial->state_lock);
	assert(w == &trial->logger_work || w == &trial->wake_work || w == &trial->ready_work.work);
	w->pending = false;
}
#define cancel_delayed_work_sync(w) cancel_work_sync(&(w)->work)
#define register_pm_notifier(nb) 0
#define unregister_pm_notifier(nb) ((void)0)
#define scp_A_register_notify(nb) (fault_nb = (nb))
#define ktime_get_ns() now_ns
#define SCP_EVENT_STOP_BY_WDT 3
#define med_wake_tx_waiters() (++tx_wakes)
#define rg_med_request_md_assert() (++md_asserts)
#define blocking_notifier_call_chain(chain, event, data) notify_fault(event, data)
static void notify_fault(unsigned long event, void *data)
{
	watchdogs++;
	fault_nb->notifier_call(fault_nb, event, data);
}
static void med_stop_ack(void) { stop_acks++; }
static void dpmaif_ipi_rx_request(void) { abort(); }

static int of_property_read_string(const char *node, const char *name, const char **out)
{
	if (node == of_chosen) {
		assert(!strcmp(name, "rg500l,action"));
		*out = chosen_action;
		return 0;
	}
	assert(!strcmp(name, "core_0"));
	*out = node;
	return node ? 0 : -EINVAL;
}

static int dma_set_mask(struct device *dev, u64 bits)
{
	assert(dev == &med.dev && dev != &ethernet && bits == UINT32_MAX);
	mask_calls++;
	*dev->dma_mask = bits;
	return fail_mask ? -EIO : 0;
}

static dma_addr_t dma_map_single(struct device *dev, void *buf, unsigned int size, int dir)
{
	assert(dev == &med.dev && *dev->dma_mask == UINT32_MAX && buf);
	assert(size == 1536 && dir == DMA_FROM_DEVICE && !grants && !calls);
	if (fail_map && maps == 3)
		return UINT64_MAX;
	return 0x71000000U + maps++ * 2048;
}

static int dma_mapping_error(struct device *dev, dma_addr_t dma)
{
	assert(dev == &med.dev);
	return dma == UINT64_MAX;
}

static void dma_unmap_single(struct device *dev, dma_addr_t dma, unsigned int size, int dir)
{
	assert(dev == &med.dev && size == 1536 && dir == DMA_FROM_DEVICE);
	assert(dma == 0x71000000U + (maps - ++unmaps) * 2048);
	assert(!grants && !calls);
}

static void writel(u32 value, void *reg)
{
	if (retain_fe)
		assert((uintptr_t)reg < (uintptr_t)fe_regs ||
		       (uintptr_t)reg >= (uintptr_t)fe_regs + sizeof(fe_regs));
	if (reg == &clr1 || reg == &clr2 || reg == &clr3) {
		*(u32 *)reg &= ~value;
		return;
	}
	if (reg == &set3) {
		assert(trial->logger_smc_count > doorbells && value == BIT(7));
		assert(mbox3[14] == 0x61ab0000 && mbox3[15] == 0x180000);
		doorbells++;
	}
	if (reg == reservation + RG_MED_LOG_ENABLE) {
		if (value)
			assert(value == 1 && doorbells && trial->logger_replies == doorbells);
		else
			assert(retain_fe && irq_depth[1] && irq_depth[3] && ops[calls - 1] == 3);
	}
	*(u32 *)reg = value;
}
#define writel_relaxed(v, reg) writel(v, reg)
#define readl(reg) (*(const u32 *)(reg))

static void usleep_range(unsigned int min, unsigned int max)
{
	assert(max >= min && !trial->state_lock && !fe_lock && !trial->box.lock);
	now_ns += 1000ULL * max;
	if (min == 1000) {
		assert(retain_fe && med_lifecycle && irq_depth[1] && irq_depth[3]);
		drain_sleeps++;
		if (move_ctx)
			fe_regs[0x4008 / 4]++;
		if (drain_sleeps == settle_after) {
			fe_regs[0x400c / 4] = fe_regs[0x4008 / 4];
			fe_regs[0x4204 / 4] &= ~(BIT(1) | BIT(3));
		}
	} else {
		assert(min == 2000);
		if (++sleeps == free_after)
			set3 = 0;
	}
}

static void arm_smccc_1_1_smc(u32 func, u32 op, u64 x2, u64 x3,
			      int a4, int a5, int a6, int a7, struct arm_smccc_res *result)
{
	assert(func == 0xc2000528 && calls < ARRAY_SIZE(ops) && !a4 && !a5 && !a6 && !a7);
	assert(trial->box.fe_started && grants == 1 && !unmaps);
	if (retain_fe && op != 9) {
		assert(med_lifecycle && !med_link.lock && !trial->box.lock && !trial->state_lock);
		assert(irq_depth[1] && irq_depth[3] && !irq_depth[2]);
		assert(!trial->logger_work.pending && !trial->wake_work.pending && !trial->ready_work.work.pending);
		assert(med_link.state == RG_MED_RESTARTING && !med_link.remote_ready);
	}
	switch (op) {
	case 8:
		assert(!calls && x2 == 0x61ab0000 && x3 == RG_MED_SIZE);
		break;
	case 2:
		assert(calls && (ops[calls - 1] == 8 || ops[calls - 1] == 3));
		assert(x2 == now_ns && !x3);
		break;
	case 9:
		assert(x2 == 0x61ab0000 && x3 == 0x13c08);
		break;
	case 1:
		assert(retain_fe && !x2 && !x3);
		break;
	case 12:
		assert(calls && ops[calls - 1] == 1 && !x2 && x3 == 1);
		break;
	case 3:
		assert(calls && ops[calls - 1] == 12 && x2 == 0x4944484766aaaa66ULL && !x3);
		break;
	default:
		abort();
	}
	ops[calls++] = op;
	result->a0 = op == fail_op;
	now_ns += 10000;
#ifdef CONFIG_RG500L_MED_RESIDENT
	if (resident_case && ((op == 8 && !strcmp(resident_case, "resident-early")) ||
			      (op == 2 && !strcmp(resident_case, "resident-inline"))))
		ready(3);
#endif
	if (op == 1 && stale_ready) {
		mbox1[20] = RG_MED_SRAM;
		clr1 = BIT(10);
	}
	if (op == 3 && fault_during_reset)
		notify_fault(SCP_EVENT_STOP_BY_WDT, NULL);
	if (op == 2 && release_irq) {
		mbox3[40] = RG_MED_SRAM;
		clr3 = release_irq;
	}
}

static bool rg_med_read_layout(struct rg_med_layout *layout)
{
	const unsigned char desc[16] = {[2] = 0xab, [3] = 0x61, [10] = 0x33};
	return rg_med_layout(desc, sizeof(desc), layout);
}

static bool rg_med_trial_resources(struct platform_device *pdev, struct rg_med_trial *t)
{
	t->irq1 = 1; t->mbox1 = mbox1; t->mbox1_set = &set1; t->mbox1_clr = &clr1;
	t->irq3 = 3; t->mbox3 = mbox3; t->mbox3_set = &set3; t->mbox3_clr = &clr3;
	return true;
}

static void *devm_ioremap_resource(struct device *dev, const char *name)
{
	if (!strcmp(name, "mbox2_base"))
		return mbox2;
	return !strcmp(name, "mbox2_set") ? &set2 : &clr2;
}

/* The separate FE fixture exercises the physical supplier and post-grant fence. */
static int rg_med_fe_acquire(struct device *dev, struct rg_med_fe_handle *handle)
{
	assert(dev == &med.dev && !leases++);
	handle->consumer = dev;
	handle->base = fe_regs;
	handle->lock = &fe_lock;
	return 0;
}

static int rg_med_fe_check_initial(const struct rg_med_fe_handle *handle)
{
	return handle->base == fe_regs && handle->lock == &fe_lock && !grants ? 0 : -EBUSY;
}

static int rg_med_fe_grant(const struct rg_med_fe_handle *handle)
{
	assert(!rg_med_fe_check_initial(handle) && maps == RG_MED_RX_COUNT && !unmaps);
	grants++;
	return 0;
}
#define rg_med_fe_stopped(handle) (!grants)
#define rg_med_fe_release_unpublished(handle) 0

static bool rg_med_box_resources(struct platform_device *pdev, int irq)
{
	return pdev == &med && irq == 2;
}

static int rg_med_pm_notify(struct notifier_block *nb, unsigned long event, void *ptr)
{
	abort();
}
static void rg_med_logger_drain(struct work_struct *work)
{
	abort();
}

#include "med-provider-driver.h"

/* A pending level may be delivered as soon as enable_irq unmasks it. */
static void enable_irq(int irq)
{
	assert(irq > 0 && (unsigned int)irq < ARRAY_SIZE(irq_depth) && irq_depth[irq]);
	if (--irq_depth[irq])
		return;
	if (irq == 1 && clr1)
		assert(rg_med_mbox1_irq(irq, trial) == IRQ_HANDLED);
	if (irq == 3 && clr3)
		assert(rg_med_mbox3_irq(irq, trial) == IRQ_HANDLED);
}

static void run_work(struct work_struct *work)
{
	assert(work->pending && !trial->state_lock);
	work->pending = false;
	work->fn(work);
}

static void logger(void)
{
	const u32 payload[] = {0x13c08, 0x13008, 0x13004, 0x13000, 0xc00};
	memcpy(&mbox3[34], payload, sizeof(payload));
	clr3 = BIT(17);
	assert(rg_med_mbox3_irq(3, trial) == IRQ_HANDLED && !clr3);
}

static void ready(unsigned int irq)
{
	if (irq == 1) {
		mbox1[20] = RG_MED_SRAM;
		clr1 |= BIT(10);
		assert(rg_med_mbox1_irq(1, trial) == IRQ_HANDLED && !clr1);
	} else {
		mbox3[40] = RG_MED_SRAM;
		clr3 |= BIT(20);
		assert(rg_med_mbox3_irq(3, trial) == IRQ_HANDLED && !clr3);
	}
}

#ifdef CONFIG_RG500L_MED_RESIDENT
/* The wait hook delivers actual mailbox interrupts after the real probe. */
static void deliver_start_event(unsigned int timeout)
{
	assert(timeout == 2000 && trial->state == RG_MED_BOOT_RELEASED && trial->bound);
	if (!strcmp(resident_case, "resident-timeout"))
		return;
	if (!strcmp(resident_case, "resident-logger-only")) {
		logger();
		run_work(&trial->logger_work);
		return;
	}
	if (!strcmp(resident_case, "resident-fault"))
		clr1 = BIT(5); /* Error and ready arrive together. */
	ready(1);
	if (!strcmp(resident_case, "resident-ready-then-fault")) {
		clr2 = BIT(3); /* MBOX2 latches failed before its workqueue runs. */
		assert(rg_med_box_interrupt(2, &trial->box) == IRQ_HANDLED);
	}
}

static void test_resident(const char *mode)
{
	const char *rejected[] = {"med-ram", "med-peer", "ab-c", ""};
	int expected = 1;

	resident_case = mode;
	for (unsigned int i = 0; i < ARRAY_SIZE(rejected); i++) {
		chosen_action = rejected[i];
		assert(rg_med_start_store(NULL, NULL, "1", 1) == -EPERM);
	}
	chosen_action = !strcmp(mode, "resident-b") ? "ab-b" : "ab-a";
	action_strings = 2;
	assert(!rg_med_trial_chosen());
	action_strings = 1;
	bool_len = 1;
	assert(!rg_med_trial_chosen());
	bool_len = 0;
	bool_present = false;
	assert(!rg_med_trial_chosen());
	bool_present = true;
	bool *conflicts[] = {&other_marker, &chosen_peer, &nand_peer, &nand_trial};
	for (unsigned int i = 0; i < ARRAY_SIZE(conflicts); i++) {
		*conflicts[i] = true;
		assert(rg_med_start_store(NULL, NULL, "1", 1) == -EPERM);
		*conflicts[i] = false;
	}
	nand_present = false;
	assert(!rg_med_trial_chosen());
	nand_present = true;
	is_pid1 = false;
	assert(rg_med_start_store(NULL, NULL, "1", 1) == -EPERM);
	assert(rg_med_trial_probe(&med) == -EPERM); /* Deferred worker. */
	is_pid1 = true;
	assert(rg_med_start_store(NULL, NULL, "1\n", 2) == -EPERM);
	assert(rg_med_start_store(NULL, NULL, "", 0) == -EPERM);
	assert(rg_med_start_store(NULL, NULL, "0", 1) == -EPERM);
	assert(!registrations && !leases && !maps && !mask_calls && !calls);

	fe_regs[0x4204 / 4] = RG_MED_INITIAL_MDMA;
	fe_regs[0x4604 / 4] = RG_MED_INITIAL_FDMA;
	fe_regs[0x124 / 4] = RG_MED_INITIAL_ROUTE;
	fail_mask = !strcmp(mode, "resident-probe-error");
	fail_map = !strcmp(mode, "resident-map-fault");
	if (fail_mask || !strcmp(mode, "resident-no-device"))
		expected = -ENODEV;
	else if (!strcmp(mode, "resident-registration-error"))
		expected = -ENOMEM;
	else if (!strcmp(mode, "resident-timeout") || !strcmp(mode, "resident-logger-only"))
		expected = -ETIMEDOUT;
	else if (fail_map || !strcmp(mode, "resident-early") || !strcmp(mode, "resident-fault") ||
		 !strcmp(mode, "resident-ready-then-fault"))
		expected = -EIO;

	assert(rg_med_start_store(NULL, NULL, "1", 1) == expected);
	assert(rg_med_start_store(NULL, NULL, "1", 1) == -EBUSY && registrations == 1);
	if (expected == 1)
		assert(trial->state == RG_MED_BOOT_READY && med_link.remote_ready && calls == 2);
	else if (expected == -ETIMEDOUT) {
		ready(1);
		assert(trial->state == RG_MED_BOOT_FAULT && !med_link.remote_ready);
	} else if (!strcmp(mode, "resident-early"))
		assert(calls == 1 && !med_link.remote_ready && trial->state == RG_MED_BOOT_FAULT);
	if (grants)
		assert(!unmaps && trial->bound && trial->box.pool.mapped == RG_MED_RX_COUNT);
}
#endif

static void start_session(void)
{
	mutex_lock(&med_lifecycle);
	assert(!rg_med_arm(&med_link) && !rg_med_send(&med_link, false));
	assert(med_link.state == RG_MED_UP && !med_link.remote_ready);
	assert(set2 == BIT(rg_med_ready_pin.bit));
	assert(!memcmp(mbox2, trial->box.owner.layout.ready, RG_MED_WORDS * sizeof(u32)));
	set2 = 0;
	mutex_unlock(&med_lifecycle);
}

/* Model the HIF's verified stop_hw, then deliver the paired reply through
 * the registered MBOX2 handler. The lifecycle mutex spans the restart. */
static void stop_session(void)
{
	unsigned int before = stop_acks;

	mutex_lock(&med_lifecycle);
	assert(!rg_med_freeze(&med_link) && !rg_med_send(&med_link, true));
	assert(set2 == BIT(rg_med_stop_pin.bit) && trial->box.stop_posted);
	set2 = 0;
	mbox2[rg_med_reply_pin.word] = 0;
	mbox2[rg_med_reply_pin.word + 1] = 0;
	clr2 = BIT(rg_med_reply_pin.bit);
	assert(rg_med_box_interrupt(2, &trial->box) == IRQ_HANDLED);
	assert(!clr2 && !trial->box.stop_posted && stop_acks == before + 1);
	assert(med_link.state == RG_MED_REPLY);
}

static void repeat_restart(void)
{
	const unsigned int expected[] = {8, 2, 9, 1, 12, 3, 2, 9, 1, 12, 3, 2, 9};

	fe_regs[0x400c / 4]--;
	fe_regs[0x4204 / 4] |= BIT(1) | BIT(3);
	settle_after = 3;
	assert(!rg_med_restart_begin(&med_link, 0));
	assert(drain_sleeps == settle_after && !med_link.remote_ready && wakes == 1);
	assert(trial->state == RG_MED_BOOT_RELEASED && trial->ready_work.work.pending);
	assert(!trial->logger_enabled && !trial->logger_ctrl_offset && !trial->wake_work.pending);
	assert(!trial->logger_reply[0] && !trial->logger_reply[1]);
	assert(!readl(reservation + RG_MED_LOG_ENABLE));

	logger(); logger();
	assert(trial->logger_work.pending && trial->logger_smc_count == 2 && !med_link.remote_ready);
	ready(3); ready(1);
	assert(wakes == 2 && !trial->ready_work.work.pending);
	assert(!rg_med_restart_finish(&med_link, 0));
	mutex_unlock(&med_lifecycle);

	start_session();
	stop_session();
	/* Leave the previous logger reply queued. The new core announces
	 * itself during op2, before the HIF has started its READY wait. */
	release_irq = BIT(20);
	assert(!rg_med_restart_begin(&med_link, 0));
	assert(med_link.remote_ready && wakes == 3 && trial->state == RG_MED_BOOT_READY);
	assert(!trial->ready_work.work.pending && !trial->logger_work.pending);
	assert(!trial->logger_enabled && !trial->logger_ctrl_offset && doorbells == 1);
	assert(!rg_med_restart_finish(&med_link, 0));
	mutex_unlock(&med_lifecycle);
	logger(); run_work(&trial->logger_work);
	set3 = 0;
	assert(trial->state == RG_MED_BOOT_LOGGER_DONE && doorbells == 2);
	start_session();
	assert(calls == ARRAY_SIZE(expected) && !memcmp(ops, expected, sizeof(expected)));
	assert(!watchdogs && !tx_wakes && !md_asserts);
}

static void reject_restart(const char *mode)
{
	unsigned int before = calls, reset_calls = 0;
	u64 start = now_ns;
	int rc, expected = -EIO;

	if (!strcmp(mode, "tx-backlog")) {
		fe_regs[0x400c / 4]--;
		expected = -ETIMEDOUT;
	} else if (!strcmp(mode, "tx-busy") || !strcmp(mode, "rx-busy")) {
		fe_regs[0x4204 / 4] |= !strcmp(mode, "tx-busy") ? BIT(1) : BIT(3);
		expected = -ETIMEDOUT;
	} else if (!strcmp(mode, "invalid-ctx")) {
		fe_regs[0x4008 / 4] = fe_regs[0x400c / 4] = RG_MED_TX_COUNT;
		expected = -ERANGE;
	} else if (!strcmp(mode, "invalid-dtx")) {
		fe_regs[0x400c / 4] = UINT32_MAX;
		expected = -ERANGE;
	} else if (!strcmp(mode, "moving-ctx")) {
		fe_regs[0x400c / 4]--;
		move_ctx = true;
	} else if (!strcmp(mode, "fe-drift")) {
		fe_regs[0x4000 / 4] = 0;
	} else if (!strcmp(mode, "pending-stop")) {
		set2 = BIT(rg_med_stop_pin.bit);
	} else if (!strcmp(mode, "stale-ready")) {
		stale_ready = true;
		reset_calls = 1;
	} else if (!strcmp(mode, "fault-during-reset")) {
		fault_during_reset = true;
		reset_calls = 3;
	} else if (!strcmp(mode, "error-and-ready")) {
		release_irq = BIT(11) | BIT(20);
		reset_calls = 4;
	} else if (!strcmp(mode, "no-ready")) {
		reset_calls = 4;
	} else {
		const unsigned int reset[] = {1, 12, 3, 2};
		assert(!strncmp(mode, "smc-", 4));
		fail_op = strtoul(mode + 4, NULL, 10);
		while (reset_calls < ARRAY_SIZE(reset) && reset[reset_calls] != fail_op)
			reset_calls++;
		assert(reset_calls < ARRAY_SIZE(reset));
		reset_calls++;
	}
	rc = rg_med_restart_begin(&med_link, 0);
	if (!strcmp(mode, "no-ready")) {
		assert(!rc && !med_link.remote_ready && trial->state == RG_MED_BOOT_RELEASED);
		run_work(&trial->ready_work.work);
	} else {
		assert(rc == expected);
	}
	assert(!med_link.remote_ready && trial->state == RG_MED_BOOT_FAULT);
	assert(calls == before + reset_calls);
	if (expected == -ETIMEDOUT)
		assert(drain_sleeps && now_ns - start == NSEC_PER_SEC);
	if (fault_during_reset)
		assert(!strcmp(trial->fault_reason, "MED watchdog stop"));
	if (release_irq)
		assert(trial->error_count == 1 && !strcmp(trial->fault_reason, "IPI 26 firmware error"));
	assert(rg_med_restart_finish(&med_link, rc) == expected);
	mutex_unlock(&med_lifecycle);
	if (trial->fault_work.pending)
		run_work(&trial->fault_work);
	ready(1); logger();
	assert(!med_link.remote_ready && med_link.state == RG_MED_FAULT);
	assert(trial->state == RG_MED_BOOT_FAULT && calls == before + reset_calls);
}

static void exercise_restart(const char *mode)
{
	const size_t bytes = RG_MED_SIZE - RG_MED_LOG_BLOCK_SIZE;
	unsigned char *rings = reservation + RG_MED_LOG_BLOCK_SIZE;
	unsigned char *saved = malloc(bytes);
	void **buffers = trial->box.pool.buffers;
	u64 *addresses = trial->box.pool.addresses;

	assert(saved && trial->box.pool.mapped == RG_MED_RX_COUNT);
	ready(1); logger(); run_work(&trial->logger_work);
	set3 = 0; /* The old core consumed IPI22. */
	start_session();
	ready(3); /* Duplicate from the first core cannot rearm the link. */
	assert(!med_link.remote_ready && wakes == 1);
	clr3 = BIT(16);
	assert(rg_med_mbox3_irq(3, trial) == IRQ_HANDLED && trial->wake_work.pending);
	stop_session();

	/* Reproduce the nonzero FE cursors after stock bidirectional traffic.
	 * Device-owned words expose an accidental descriptor reseed. */
	fe_regs[0x4008 / 4] = fe_regs[0x400c / 4] = 0x4cb;
	fe_regs[0x4108 / 4] = 0x28c;
	fe_regs[0x410c / 4] = 0x28d;
	fe_regs[0x4508 / 4] = 0x4ca;
	fe_regs[0x450c / 4] = 0x4cb;
	rings[32 * 0x4ca] = 0xa7;
	rings[RG_MED_TX_COUNT * 32 + 32 * 0x28c + 7] = 0x5b;
	memcpy(saved, rings, bytes);
	retain_fe = true;
	if (!strcmp(mode, "repeat"))
		repeat_restart();
	else
		reject_restart(mode);
	assert(!memcmp(saved, rings, bytes));
	free(saved);
	assert(trial->bound && trial->fe_acquired && trial->box.fe_started && !rg_med_stopped());
	assert(trial->box.owner.mapping == reservation && trial->box.dma_dev == &med.dev);
	assert(trial->box.pool.buffers == buffers && trial->box.pool.addresses == addresses);
	assert(trial->box.pool.dev == &med.dev && trial->box.pool.mapped == RG_MED_RX_COUNT);
	assert(maps == RG_MED_RX_COUNT && !unmaps && leases == 1 && grants == 1);
	assert(!irq_depth[1] && !irq_depth[2] && !irq_depth[3]);
}

int main(int argc, char **argv)
{
	assert(argc == 2);
	const char *mode = argv[1];
	med.dev.of_node = "enable";
#ifdef CONFIG_RG500L_MED_RESIDENT
	if (!strncmp(mode, "resident-", 9)) {
		test_resident(mode);
#else
	if (!strcmp(mode, "peer-admit")) {
		const char *rejected[] = {"ab-a", "ab-b", "med-ram"};
		for (size_t i = 0; i < sizeof(rejected) / sizeof(rejected[0]); i++) {
			chosen_action = rejected[i];
			assert(rg_med_trial_probe(&med) == -ENODEV);
			assert(rg_med_start_store(NULL, NULL, "1", 1) == -EPERM);
		}
		chosen_action = "med-peer";
		action_strings = 2;
		assert(!rg_med_trial_chosen());
		action_strings = 1;
		bool_present = false;
		assert(!rg_med_trial_chosen());
		bool_present = true;
		bool_len = 4;
		assert(!rg_med_trial_chosen());
		bool_len = 0;
		assert(rg_med_trial_chosen());
		is_pid1 = false;
		assert(rg_med_start_store(NULL, NULL, "1", 1) == -EPERM);
		is_pid1 = true;
		wdt_held = false;
		assert(rg_med_start_store(NULL, NULL, "1", 1) == -EPERM);
		wdt_held = true;
		panic_timeout = 3;
		assert(rg_med_start_store(NULL, NULL, "1", 1) == -EPERM);
		panic_timeout = 0;
		assert(!registrations && !leases && !maps && !mask_calls && !calls);
		assert(rg_med_start_store(NULL, NULL, "1", 1) == 1);
		assert(rg_med_start_store(NULL, NULL, "1", 1) == -EBUSY);
		assert(registrations == 1);
	} else if (!strcmp(mode, "peer-snapshot")) {
		char buf[512], latched[512];
		struct rg_med_mailbox box = {};
		const u32 msg[2] = {5,5};
		u32 *word = (void *)(reservation + 1024 + 4*16);
		rg_med_peer_rx_show(&box.owner, buf);
		assert(!strcmp(buf, "unpublished\n") && !hw_reads);
		med_link.owner = &box.owner;
		med_link.resources.mapping = reservation;
		med_link.resources.layout.block[0].base = 0x61ab0000;
		med_link.resources.layout.block[7].base = 0x61ab0400;
		peer_box = &box;
		rg_med_peer_rx_show(&box.owner, buf);
		assert(!strcmp(buf, "unpublished\n") && !hw_reads);
		box.fe_started = true;
		word[0]=0x11; word[1]=0x22; word[2]=0x33; word[3]=0x44;
		rg_med_peer_rx_show(&box.owner, buf);
		assert(strstr(buf,"cursors=inactive") && !hw_reads);
		med_link.state=RG_MED_UP;
		queue.que_started=true; queue.pit_rd_idx=4; queue.pit_rel_rd_idx=3;
		peer_queued=2; peer_head_credits=2; peer_frag_credits=1;
		rg_med_peer_rx_show(&box.owner,buf);
		assert(strstr(buf,"source=live") && hw_reads==3);
		word[1]=0x55;
		assert(rg_med_receive(&med_link,&box.owner,RG_MED_MBOX,rg_med_reply_pin.bit,msg,2)==-EIO);
		assert(med_link.state==RG_MED_FAULT && hw_reads==6);
		word[1]=0xff; queue.que_started=false; peer_head_credits=99;
		rg_med_peer_rx_show(&box.owner,latched);
		assert(strstr(latched,"source=fault") &&
		       strstr(latched,"raw4=00000011,00000055,00000033,00000044") &&
		       strstr(latched,"raw=23 completed=4 translated=4 consumed=4 released=3") &&
		       strstr(latched,"queued=2 head_credits=2 frag_credits=1"));
		assert(rg_med_receive(&med_link,&box.owner,RG_MED_MBOX,rg_med_reply_pin.bit,msg,2)==-EIO);
		rg_med_peer_rx_show(&box.owner,buf);
		assert(!strcmp(buf,latched) && hw_reads==6);
#endif
	} else if (!strncmp(mode, "core-", 5)) {
		med.dev.of_node = !strcmp(mode, "core-missing") ? NULL :
			!strcmp(mode, "core-disabled") ? "disabled" : "enabled";
		assert(rg_med_trial_probe(&med) == -ENODEV);
		assert(!leases && !mask_calls && !calls && !trial);
	} else if (!strcmp(mode, "mask-failure")) {
		fail_mask = true;
		assert(rg_med_trial_probe(&med) == -EIO);
		assert(mask_calls == 1 && !leases && !calls && !trial);
	} else {
		fail_map = !strcmp(mode, "map-rollback");
		fe_regs[0x4204 / 4] = RG_MED_INITIAL_MDMA;
		fe_regs[0x4604 / 4] = RG_MED_INITIAL_FDMA;
		fe_regs[0x124 / 4] = RG_MED_INITIAL_ROUTE;
		assert(!rg_med_trial_probe(&med));
		if (fail_map) {
			assert(maps == 3 && unmaps == 3 && !trial->box.pool.dev && !grants);
			assert(trial->state == RG_MED_BOOT_FAULT && !calls);
		} else if (!strncmp(mode, "restart-", 8)) {
			exercise_restart(mode + 8);
		} else {
			assert(trial->state == RG_MED_BOOT_RELEASED && calls == 2 && !unmaps);
			assert(trial->box.pool.dev == &med.dev && trial->ready_work.work.pending);
			if (!strcmp(mode, "29-before-28"))
				ready(3);
			logger();
			assert(calls == 3 && !doorbells && trial->logger_work.pending);
			logger(); /* Duplicate before the worker runs. */
			assert(calls == 3);
			if (!strcmp(mode, "fault-before-work")) {
				fault_nb->notifier_call(fault_nb, 3, NULL);
				run_work(&trial->logger_work);
				ready(1); logger();
				assert(!trial->fault_work.pending && !watchdogs && !wakes && !doorbells);
				assert(trial->state == RG_MED_BOOT_FAULT && calls == 3);
			} else if (!strcmp(mode, "fault-and-ready")) {
				clr1 = BIT(5); /* Firmware error and ready in one status snapshot. */
				ready(1);
				run_work(&trial->fault_work);
				run_work(&trial->logger_work);
				ready(3); logger();
				assert(!trial->fault_work.pending && watchdogs == 1 && wakes == 1 && !doorbells);
				assert(!med_link.remote_ready && med_link.state == RG_MED_FAULT);
				assert(trial->state == RG_MED_BOOT_FAULT && calls == 3);
			} else if (!strcmp(mode, "reply-busy")) {
				set3 = BIT(7);
				run_work(&trial->logger_work);
				logger();
				assert(sleeps == RG_MED_REPLY_RETRIES - 1 && !doorbells && !trial->logger_enabled);
				assert(trial->logger_send_failures == 1 && !trial->logger_work.pending);
			} else {
				set3 = BIT(7);
				free_after = 2;
				run_work(&trial->logger_work);
				assert(sleeps == 2 && doorbells == 1 && trial->logger_enabled);
				if (!strcmp(mode, "timeout-after-28")) {
					assert(!wakes && trial->state == RG_MED_BOOT_RELEASED);
					run_work(&trial->ready_work.work);
					ready(3); logger();
					assert(trial->state == RG_MED_BOOT_FAULT && !wakes);
				} else {
					ready(1); ready(3); logger();
					assert(trial->state == RG_MED_BOOT_LOGGER_DONE && wakes == 1);
					assert(med_link.remote_ready && !trial->ready_work.work.pending);
				}
				assert(calls == 3 && doorbells == 1 && !trial->logger_work.pending);
			}
		}
	}
	printf("%s: map=%u unmap=%u grant=%u smc=%u wait_wakes=%u reply=%u watchdog=%u\n",
	       mode, maps, unmaps, grants, calls, wakes, doorbells, watchdogs);
	return 0;
}
