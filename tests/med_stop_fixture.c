/* Compile the current HIF, mailbox and FSM transitions together. The test
 * drives the peer reply and the independent DMA-owner result separately.
 * Mailbox work is only queued by schedule_work(): a merged IRQ must return
 * with the link already faulted, before rg_med_box_failure runs; draining
 * the queue then runs the real rg_med_watchdog. */
#include <assert.h>
#include <errno.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <linux/rg500l_med_dma.h>

typedef uint32_t u32;
typedef int spinlock_t;
typedef int irqreturn_t;
struct work_struct { void (*fn)(struct work_struct *); };
struct completion { bool done; };
#define IRQ_NONE 0
#define IRQ_HANDLED 1
#define BIT(n) (1U << (n))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define container_of(p, type, member) ((type *)((char *)(p) - offsetof(type, member)))
#define spin_lock_init(l) ((void)(l))
#define spin_lock_irqsave(l, f) ((void)(l), (f) = 0)
#define spin_unlock_irqrestore(l, f) ((void)(l), (void)(f))
#define INIT_WORK(w, f) ((w)->fn = (f))
#define init_completion(c) ((c)->done = false)
#define reinit_completion init_completion
#define complete(c) ((c)->done = true)
#define msecs_to_jiffies(ms) (ms)
#define mutex_trylock(lock) 1
#define mutex_unlock(lock) ((void)0)
static void deliver_restart_event(unsigned long timeout);
#define wait_event_timeout(q, e, t) ((e) || (deliver_restart_event(t), (e)))
#define smp_load_acquire(p) (*(p))
#define smp_store_release(p, v) (*(p) = (v))
#define IS_ERR_OR_NULL(p) (!(p) || (uintptr_t)(p) >= (uintptr_t)-4095)
#define IS_ALIGNED(v, n) (!((v) & ((n) - 1)))
#define mb() ((void)0)
#define dma_wmb() ((void)0)
#define dma_rmb() ((void)0)
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, v) ((x) = (v))
#define IS_ENABLED(x) (x)
#define unlikely(x) (x)
#define CONFIG_RG500L_MED 1
#define _DPMAIF_MED_SUPPORT_
#define _DPMAIF_GEN98_CODA_
#define DPMAIF_HIF_ID 2
/* ccci_hif_dpmaif.h */
#define SCP_EVENT_STOP_BY_WDT 3
#define CCCI_NORMAL_LOG(...) ((void)0)
#define CCCI_DEBUG_LOG(...) ((void)0)
#define CCCI_HISTORY_TAG_LOG(...) ((void)0)
#define CCCI_ERROR_LOG(...) ((void)0)
#define ccci_hif_dump_status(...) ((void)0)

/* Deferred work: schedule_work() never runs the callback itself. */
#define WORK_MAX 8
static struct work_struct *pending[WORK_MAX];
static unsigned int pending_count;
static bool schedule_work(struct work_struct *work)
{
	assert(pending_count < ARRAY_SIZE(pending));
	pending[pending_count++] = work;
	return true;
}
static void run_work(void)
{
	while (pending_count) {
		struct work_struct *work = pending[0];

		memmove(pending, pending + 1, --pending_count * sizeof(*pending));
		work->fn(work);
	}
}
#define wait_for_completion_timeout(c, t) (run_work(), (c)->done)

#include "med-stop-types.h"
static struct rg_med_link med_link;
static struct rg_med_stop med_stop;
static int med_error, halt_calls, posts, retired, freed, gated_clocks, resets, irqs;
static int irq_disabled, notify_calls, acked, rx_delivered, wake_calls;
static unsigned int busy_polls, pending_reads, payload_writes;
static unsigned long notify_val;
enum reply { REPLY_ZERO, REPLY_RESET, REPLY_NONE, REPLY_SHORT, REPLY_FIRST, REPLY_SECOND };
enum event { ASYNC_READY, SYNC_READY, NO_READY, FAULT, READY_THEN_FAULT };
enum change { UNCHANGED, MAPPING, MAPPED_SIZE, RESTART };
static struct stop_case {
	const char *name;
	int expected, restart_rc;
	enum reply reply;
	enum event event;
	enum change before_restart, during_restart;
	bool no_restart, reader_busy, direct, pre_timeout;
} test;
static const struct stop_case cases[] = {
	{ "clean-session", 0 },
	{ "synchronous-ready", 0, .event = SYNC_READY },
	{ "missing-restart", -EOPNOTSUPP, .no_restart = true },
	{ "restart-busy", -EBUSY, .reader_busy = true },
	{ "restart-error", -EREMOTEIO, .restart_rc = -EREMOTEIO },
	{ "ready-before-error", -EREMOTEIO, .restart_rc = -EREMOTEIO, .event = SYNC_READY },
	{ "restart-positive", -EIO, .restart_rc = 1 },
	{ "missing-ready", -ETIMEDOUT, .event = NO_READY },
	{ "restart-fault", -EIO, .event = FAULT },
	{ "ready-then-fault", -EIO, .event = READY_THEN_FAULT },
	{ "changed-mapping", -EIO, .before_restart = MAPPING },
	{ "changed-restart", -EIO, .before_restart = RESTART },
	{ "changed-size-during", -EIO, .during_restart = MAPPED_SIZE },
	{ "changed-restart-during", -EIO, .during_restart = RESTART },
	{ "short-reply", -ETIMEDOUT, .reply = REPLY_SHORT },
	{ "nonzero-first", -ETIMEDOUT, .reply = REPLY_FIRST },
	{ "nonzero-second", -ETIMEDOUT, .reply = REPLY_SECOND },
	{ "no-reply", -ETIMEDOUT, .reply = REPLY_NONE },
	{ "reset-reply", -EIO, .reply = REPLY_RESET },
	{ "pre-timeout", -ETIMEDOUT, .pre_timeout = true },
	{ "no-pre-stop", -EBUSY, .reader_busy = true, .direct = true },
	{ "no-pre-clean", 0, .direct = true },
	{ "no-pre-timeout", -ETIMEDOUT, .direct = true, .pre_timeout = true },
};
static int restarts, layouts_sent;
static u32 regs[24], set, clr, fe[0x4608 / sizeof(u32)];
static _Alignas(32) u32 reservation[RG_MED_SIZE / sizeof(u32)];
static u32 *raw_reader;
static int med_faults, med_ready_wait;

static u32 readl(const void *address)
{
	if (address == &set) {
		pending_reads++;
		if (busy_polls && !--busy_polls)
			set = 0;
	}
	return *(const u32 *)address;
}
static void writel_relaxed(u32 value, void *address)
{
	if (address == &regs[rg_med_stop_pin.word]) {
		assert(!value);
		payload_writes++;
	} else {
		assert((u32 *)address >= regs && (u32 *)address < regs + RG_MED_WORDS);
	}
	*(u32 *)address = value;
}
static void writel(u32 value, void *address)
{
	if (address == &clr) {
		clr &= ~value;
	} else {
		assert(address == &set && !set);
		if (value == BIT(rg_med_stop_pin.bit))
			posts++;
		else {
			assert(value == BIT(rg_med_ready_pin.bit));
			layouts_sent++;
		}
		set = value;
	}
}
static void disable_irq_nosync(int irq) { (void)irq; irq_disabled++; }
static void wake_up_all(void *queue) { (void)queue; wake_calls++; }
static int blocking_notifier_call_chain(void *head, unsigned long event, void *data)
{
	(void)head;
	(void)data;
	notify_calls++;
	notify_val = event;
	return 0;
}

struct rg_med_mailbox {
	struct rg_med_owner owner;
	struct { unsigned int mapped; void *dev; } pool;
	void *dma_dev, *base, *set, *clr, *fe;
	int irq;
	spinlock_t lock;
	struct work_struct fault;
	bool failed, stop_posted, fe_started;
	u32 rx_notifications;
};
static struct rg_med_mailbox box = {
	.base = regs, .set = &set, .clr = &clr, .irq = 7, .fe = fe,
};

enum { HIFDPMAIF_STATE_MIN, HIFDPMAIF_STATE_PWRON, HIFDPMAIF_STATE_PWROFF };
#define DPMAIF_TXQ_NUM 4
#define DPMAIF_RXQ_NUM 1
#define HW_FRG_FEATURE_ENABLE
#define ccci_hif_get_by_id(id) dpmaif_ctrl
#define wake_up_interruptible_all(wq) (++*(wq))
struct bat { unsigned int bat_size_cnt, check_bid_fail_cnt; u32 *mapping; };
struct dpmaif_rx_queue { bool que_started; unsigned int index, budget; struct bat bat_req, bat_frag; };
struct dpmaif_tx_queue { bool que_started; unsigned int req_wq; u32 *mapping; };
static struct hif_dpmaif_ctrl {
	int dpmaif_state, md_id;
	struct dpmaif_tx_queue txq[DPMAIF_TXQ_NUM];
	struct dpmaif_rx_queue rxq[DPMAIF_RXQ_NUM];
} ctrl, *dpmaif_ctrl = &ctrl;

static bool rg_med_read_layout(struct rg_med_layout *layout)
{
	const unsigned char desc[16] = { [2] = 0xab, [3] = 0x61, [10] = 0x33 };
	return rg_med_layout(desc, sizeof(desc), layout);
}

static void map_raw(u32 **mapping)
{
	assert(!*mapping);
	*mapping = malloc(sizeof(**mapping));
	assert(*mapping);
	**mapping = 0xcafe;
}
static void unmap_raw(u32 **mapping)
{
	assert(med_link.state == RG_MED_IDLE && med_link.remote_ready && !retired);
	assert(*mapping && *mapping != raw_reader && **mapping == 0xcafe);
	free(*mapping);
	*mapping = NULL;
	freed++;
}
static int dpmaif_alloc_med_rx_buf(struct bat *bat, int index, unsigned int count, int a, int b)
{
	assert(!index && count && count == bat->bat_size_cnt);
	map_raw(&bat->mapping);
	return 0;
}
#define dpmaif_alloc_med_rx_frag dpmaif_alloc_med_rx_buf
static void dpmaif_tx_hw_init(struct dpmaif_tx_queue *q)
{
	if (q >= &ctrl.txq[2])
		map_raw(&q->mapping);
}
static void dpmaif_stop_txq(struct dpmaif_tx_queue *q)
{
	if (q >= &ctrl.txq[2])
		unmap_raw(&q->mapping);
}
static void dpmaif_stop_rxq(struct dpmaif_rx_queue *q)
{
	unmap_raw(&q->bat_req.mapping);
	unmap_raw(&q->bat_frag.mapping);
}
void rg_med_request_md_assert(void);
/* Even an available final-teardown proof cannot replace a missing restart. */
static bool dma_stopped(void) { return test.no_restart; }
static void retire(void) { retired++; box.pool.mapped = 0; box.fe_started = false; }
static void rx_handler(void) { rx_delivered++; }
static void dpmaif_stop_hw(void) { halt_calls++; if (test.pre_timeout) med_error = -ETIMEDOUT; }
#define dpmaif_late_init(id) 0
#define med_enable_clocks() 0
#define ccci_read32(...) 0
#define ccci_write32(base, reg, value) ((void)(value))
#define INFRA_PROT_DPMAIF_BIT 0x400
#define CCCI_REPEAT_LOG(...) ((void)0)
#define CCCI_HISTORY_LOG(...) ((void)0)
#define drv_dpmaif_common_hw_init() ((void)0)
#define drv_dpmaif_intr_hw_init() 0
#define dpmaif_rx_hw_init(q) 0
#define LOW_MEMORY 2
#define drv_dpmaif_dl_all_queue_en(on) 0
#define drv_dpmaif_dl_all_frg_queue_en(on) 0
#define drv_dpmaif_hw_init_done() ((void)0)
#define drv_dpmaif_clear_ip_busy() ((void)0)
#define dpmaif_enable_irq(ctrl) ((void)0)
#define dpmaif_disable_irq(ctrl) (irqs++)
#define ccci_hif_dpmaif_set_clk(on) (gated_clocks++)
#define dpmaif_hw_reset(id) (resets++)

#include "med-stop-driver.h"
#include "med-stop-mbox.h"

static void stopped_irq(void)
{
	acked++;
	med_stop_ack();
}

static void reply_pending(u32 first, u32 second)
{
	regs[rg_med_reply_pin.word] = first;
	regs[rg_med_reply_pin.word + 1] = second;
	clr |= BIT(rg_med_reply_pin.bit);
}

static void change_owner(enum change change)
{
	if (change == MAPPING)
		box.owner.mapping = reservation + 1;
	else if (change == MAPPED_SIZE)
		box.owner.mapped -= sizeof(u32);
	else if (change == RESTART)
		box.owner.restart = NULL;
}

static int announce(void)
{
	const u32 sram = RG_MED_SRAM;
	return rg_med_firmware_ready(&box.owner, 3, RG_MED_FW_B, &sram, 1);
}

/* Feed the simulated peer only after the real AP post rings its doorbell. */
static int transmit(const struct rg_med_pin *pin, const u32 *data)
{
	int rc = med_post(pin, data);

	if (rc)
		return rc;
	assert(set == BIT(pin->bit));
	set = 0;
	if (pin == &rg_med_ready_pin) {
		assert(!box.stop_posted && !memcmp(regs, box.owner.layout.ready, sizeof(box.owner.layout.ready)));
		if (test.reader_busy)
			raw_reader = ctrl.rxq[0].bat_frag.mapping;
		return 0;
	}
	assert(pin == &rg_med_stop_pin && box.stop_posted);
	if (test.reply == REPLY_NONE)
		return 0;
	if (test.reply == REPLY_SHORT) {
		const u32 word = 0;
		assert(rg_med_irq(&box.owner, RG_MED_MBOX, rg_med_reply_pin.bit, &word, 1) == -EINVAL);
		return 0;
	}
	reply_pending(test.reply == REPLY_RESET || test.reply == REPLY_FIRST ? 5 : 0,
		      test.reply == REPLY_RESET || test.reply == REPLY_SECOND ? 5 : 0);
	assert(rg_med_box_interrupt(box.irq, &box) == IRQ_HANDLED);
	if (test.event == NO_READY)
		assert(announce() == -EALREADY); /* An event before the restart is stale. */
	change_owner(test.before_restart);
	return 0;
}

static int restart_owner(void)
{
	assert(halt_calls == 1 && med_stop.returned && med_stop.acked && !box.stop_posted);
	assert(med_link.state == RG_MED_RESTARTING && !med_link.remote_ready);
	assert(!freed && !retired && !gated_clocks && !resets);
	restarts++;
	if (raw_reader) {
		assert(*raw_reader == 0xcafe);
		return -EBUSY;
	}
	if (test.event == SYNC_READY)
		assert(!announce());
	return test.restart_rc;
}

static void deliver_restart_event(unsigned long timeout)
{
	assert(timeout && timeout <= msecs_to_jiffies(2000));
	assert(restarts == 1 && med_link.state == RG_MED_RESTARTING && !freed);
	if (test.event == NO_READY)
		return;
	if (test.event != FAULT)
		assert(!announce());
	change_owner(test.during_restart);
	if (test.event == FAULT || test.event == READY_THEN_FAULT) {
		reply_pending(5, 5);
		assert(rg_med_box_interrupt(box.irq, &box) == IRQ_HANDLED);
		run_work();
	}
}

static int start(unsigned char id) { return med_transition(id, med_start_locked); }
static int pre(unsigned char id) { return med_transition(id, med_pre_stop_locked); }
static int stop(unsigned char id) { return med_transition(id, med_stop_locked); }

enum MD_STATE { INVALID, GATED, BOOT_WAITING_FOR_HS1, BOOT_WAITING_FOR_HS2,
		READY, EXCEPTION, RESET, WAITING_TO_STOP };
enum { CCCI_FSM_INVALID, CCCI_FSM_GATED, CCCI_FSM_STARTING, CCCI_FSM_READY,
       CCCI_FSM_STOPPING, CCCI_FSM_EXCEPTION };
enum CCCI_EE_REASON { EXCEPTION_HS1_TIMEOUT, EXCEPTION_HS2_TIMEOUT, EXCEPTION_EE,
		      EXCEPTION_MD_NO_RESPONSE };
enum CCCI_FSM_EVENT { CCCI_EVENT_INVALID, CCCI_EVENT_HS1, CCCI_EVENT_FS_IN,
	CCCI_EVENT_FS_OUT, CCCI_EVENT_HS2, CCCI_EVENT_MAX };

struct list_head { struct list_head *next, *prev; };
static void INIT_LIST_HEAD(struct list_head *head) { head->next = head->prev = head; }
static bool list_empty(const struct list_head *head) { return head->next == head; }
static void list_add_tail(struct list_head *entry, struct list_head *head)
{
	entry->next = head;
	entry->prev = head->prev;
	head->prev->next = entry;
	head->prev = entry;
}
static void list_del(struct list_head *entry)
{
	entry->next->prev = entry->prev;
	entry->prev->next = entry->next;
}
#define list_first_entry(h, t, m) container_of((h)->next, t, m)
#define list_for_each_entry_safe(p, next_entry, head, member) \
	for (p = list_first_entry(head, typeof(*p), member), \
	     next_entry = list_first_entry(&p->member, typeof(*p), member); \
	     &p->member != (head); \
	     p = next_entry, next_entry = list_first_entry(&p->member, typeof(*p), member))

struct ccci_fsm_command {
	struct list_head entry;
	enum CCCI_FSM_COMMAND cmd_id;
	unsigned int flag;
	int complete, complete_wq;
};
struct ccci_fsm_event {
	struct list_head entry;
	enum CCCI_FSM_EVENT event_id;
	unsigned int length;
	unsigned char data[];
};
struct ccci_fsm_monitor { int md_id; };
struct ccci_fsm_ctl {
	int md_id, curr_state, last_state, boot_count, needforcestop, fs_ongoing;
	enum MD_STATE md_state;
	struct list_head command_queue, event_queue;
	int command_wq, command_lock, event_lock, cmd_complete_lock, ee_ctl;
	bool *wakelock;
	struct { int poller_state, status_rx_wq; } poller_ctl;
};

enum { MD_SYS1, MD_FLIGHT_MODE_ENTER, FSM_POLLER_RECEIVED_RESPONSE };
#define MD_FLIGHT_MODE_NONE 0
#define FSM_CMD_FLAG_WAIT_FOR_COMPLETE 1
#define FSM_CMD_FLAG_FLIGHT_MODE 2
#define FSM_CMD_FLAG_FORCE_STOP 4
#define CCCI_ERR_INVALID_PARAM 22
#define CCCI_ERR_GET_MEM_FAIL 12
#define EVENT_POLL_INTEVAL 20
#define BOOT_TIMEOUT 30000
#define EE_DONE_TIMEOUT 30
#define HZ 100
#define atomic_read(p) (*(p))
#define atomic_set(p, v) (*(p) = (v))
#define atomic_inc(p) (++*(p))
#define atomic_dec(p) (--*(p))
#define init_waitqueue_head(p) (*(p) = 0)
#define wake_up(p) ((void)(p))
#define kfree(p) free(p)
#define in_irq() 0
#define irqs_disabled() 0
#define kmalloc(bytes, flags) allocate(bytes)
#define wait_event_interruptible(q, e) ((e) ? 0 : (longjmp(fsm_idle, 1), 0))
#define wait_event(q, e) do { if (!(e)) run_commands(); assert(e); } while (0)
#define bootprof_log_boot(s) ((void)0)
#define jiffies_to_msecs(v) (v)
#define __pm_wakeup_event(p, d) ((void)0)
#define CCCI_BOOTUP_LOG(...) ((void)0)
struct ccci_header { u32 words[4]; };
struct md_query_ap_feature { u32 words[2]; };
static bool awake, fail_alloc, sForceWakeup, duplicate_start;
static struct ccci_fsm_command med_assert_cmd;
static void fsm_queue_command(struct ccci_fsm_ctl *, struct ccci_fsm_command *);
static unsigned int hs_timeout, stays, relaxes, starts, hw_stops, exceptions;
static unsigned int ticks, users_until, first_start_tick;
static enum MD_STATE force_at;
static struct ccci_fsm_ctl fsm = {
	.md_id = MD_SYS1, .curr_state = CCCI_FSM_READY, .md_state = READY, .wakelock = &awake,
};
static jmp_buf fsm_idle;

static void *allocate(size_t bytes)
{
	if (fail_alloc)
		return NULL;
	void *allocation = malloc(bytes);
	assert(allocation);
	return allocation;
}
static struct ccci_fsm_ctl *fsm_get_entity_by_md_id(int id)
{
	return id == MD_SYS1 ? &fsm : NULL;
}
static void __pm_stay_awake(bool *source) { *source = true; stays++; }
static void __pm_relax(bool *source) { assert(*source); *source = false; relaxes++; }
static int ccci_port_check_critical_user(int id) { return ticks < users_until; }
static int ccci_md_start(int id)
{
	assert(awake);
	first_start_tick = ticks;
	starts++;
	return 0;
}
static void ccci_md_pre_start(int id) { assert(awake); }
static void ccci_md_post_start(int id) { assert(awake); }
static void ccci_md_pre_stop(int id, int flight) { assert(awake); }
static void ccci_md_stop(int id, int flight) { assert(awake); hw_stops++; }
static int ccci_md_send_runtime_data(int id) { return 0; }
#define ccci_md_prepare_runtime_data(...) ((void)0)
#define ccci_md_dump_info(...) ((void)0)
#define fsm_check_ee_done(...) ((void)0)
static void fsm_routine_exception(struct ccci_fsm_ctl *ctl,
	struct ccci_fsm_command *cmd, enum CCCI_EE_REASON reason)
{
	exceptions++;
	ctl->curr_state = CCCI_FSM_EXCEPTION;
}
static void fsm_routine_wdt(struct ccci_fsm_ctl *ctl, struct ccci_fsm_command *cmd)
{
	assert(!"MED assertion is not an MD WDT");
}
static void run_commands(void);
static void msleep(unsigned int ms);
int fsm_append_command(struct ccci_fsm_ctl *, enum CCCI_FSM_COMMAND, unsigned int);
static void fsm_finish_command(struct ccci_fsm_ctl *, struct ccci_fsm_command *, int);

enum MD_COMM_TYPE { CCCI_MESSAGE, CCIF_INTERRUPT, CCIF_MPU_INTR };
enum { SMEM_USER_RAW_FORCE_ASSERT = 15, AP_MD_SEQ_ERROR = 21, H2D_MPU_FORCE_ASSERT = 19 };
struct ccci_force_assert_shm_fmt { unsigned int error_code, param[3]; };
struct ccci_modem {
	int index, is_force_asserted;
	struct { int (*force_assert)(struct ccci_modem *, enum MD_COMM_TYPE);
		 void (*dump_info)(struct ccci_modem *, int, void *, int); } *ops;
};
struct ccci_smem_region { void *base_ap_view_vir; unsigned int size; };
static struct ccci_force_assert_shm_fmt shared_assert;
static struct ccci_smem_region assert_region = { &shared_assert, sizeof(shared_assert) };
static struct ccci_modem modem;
static unsigned int assert_signals;
static struct ccci_modem *ccci_md_get_modem_by_id(int id) { assert(id == MD_SYS1); return &modem; }
static struct ccci_smem_region *ccci_md_get_smem_by_user_id(int id, int region)
{
	assert(id == MD_SYS1 && region == SMEM_USER_RAW_FORCE_ASSERT);
	return &assert_region;
}
static void md_cd_ccif_send(struct ccci_modem *md, int channel)
{
	assert(md == &modem && channel == AP_MD_SEQ_ERROR);
	assert(fsm.curr_state == CCCI_FSM_READY && fsm.md_state == READY);
	assert(shared_assert.error_code == 0x700);
	assert_signals++;
}
#define DUMP_FLAG_CCIF_REG 1
#define mdee_set_ex_time_str(...) ((void)0)
#define memcpy_toio memcpy
#include "med-stop-assert.h"
static struct { int (*start)(unsigned char), (*pre_stop)(unsigned char), (*stop)(unsigned char); }
	ops = {start, pre, stop}, *ccci_hif_op[3] = {[DPMAIF_HIF_ID] = &ops};
static void *ccci_hif[3] = {[DPMAIF_HIF_ID] = &ctrl};
static enum MD_STATE last_port_state = READY;
static void ccci_port_md_status_notify(int id, enum MD_STATE state) { last_port_state = state; }
#include "med-stop-fsm.h"
#include "med-stop-lifecycle.h"

/* The real FSM drains the command queue. End this invocation only when
 * it would block waiting for the next command. */
static void run_commands(void)
{
	if (!setjmp(fsm_idle))
		fsm_main_thread(&fsm);
}

static void msleep(unsigned int ms)
{
	assert(ms == EVENT_POLL_INTEVAL && ++ticks < 20);
	if (fsm.md_state == force_at && force_at != INVALID) {
		struct ccci_fsm_monitor monitor = { .md_id = MD_SYS1 };

		force_at = INVALID;
		if (duplicate_start)
			assert(!fsm_append_command(&fsm, CCCI_COMMAND_START, 0));
		assert(!force_md_stop(&monitor));
		if (duplicate_start) {
			assert(!force_md_stop(&monitor));
			assert(fsm.needforcestop == 2);
		}
	} else if (fsm.md_state == BOOT_WAITING_FOR_HS1) {
		assert(!fsm_append_event(&fsm, CCCI_EVENT_HS1, NULL, 0));
	} else if (fsm.md_state == BOOT_WAITING_FOR_HS2) {
		assert(!fsm_append_event(&fsm, CCCI_EVENT_HS2, NULL, 0));
	}
}

static u32 *live_rx_descriptor(void)
{
	const struct rg_med_layout *layout = &box.owner.layout;
	return reservation + (layout->block[2].base - layout->block[0].base) / sizeof(u32);
}

static void bind_owner(void)
{
	box.owner = (struct rg_med_owner){
		.mapping = reservation, .mapped = sizeof(reservation), .prepare = med_prepare_dma,
		.tx = transmit, .restart = test.no_restart ? NULL : restart_owner,
		.stopped = dma_stopped, .retire = retire,
	};
	assert(rg_med_read_layout(&box.owner.layout));
	box.pool.dev = box.dma_dev = &box;
	box.pool.mapped = RG_MED_RX_COUNT;
	box.fe_started = true;
	fe[0x4000 / 4] = box.owner.layout.block[1].base;
	fe[0x4004 / 4] = RG_MED_TX_COUNT;
	fe[0x4100 / 4] = box.owner.layout.block[2].base;
	fe[0x4104 / 4] = RG_MED_RX_COUNT;
	fe[0x4500 / 4] = box.owner.layout.block[4].base;
	fe[0x4504 / 4] = RG_MED_FD_COUNT;
	fe[0x4204 / 4] = 0x10804825;
	fe[0x4604 / 4] = 0x40002004;
	fe[0x124 / 4] = 0x1ac81004;
	*live_rx_descriptor() = 0x71002000;
	ctrl.rxq[0].bat_req.bat_size_cnt = ctrl.rxq[0].bat_frag.bat_size_cnt = 1;
	INIT_WORK(&box.fault, rg_med_box_failure);
	rg_med_stop_init(&med_stop, med_send_stop);
	assert(!rg_med_bind(&med_link, &box.owner, rx_handler, stopped_irq));
	assert(!announce());
}

static void check_mappings(bool raw_live)
{
	u32 *raw[] = { ctrl.txq[2].mapping, ctrl.txq[3].mapping,
		       ctrl.rxq[0].bat_req.mapping, ctrl.rxq[0].bat_frag.mapping };

	assert(!retired && box.fe_started && box.pool.mapped == RG_MED_RX_COUNT);
	assert(med_link.resources.mapping == reservation && med_link.resources.mapped == sizeof(reservation));
	assert(rg_med_fe_ready(&box) && *live_rx_descriptor() == 0x71002000);
	for (unsigned int i = 0; i < ARRAY_SIZE(raw); i++) {
		assert(!!raw[i] == raw_live);
		if (raw_live)
			assert(*raw[i] == 0xcafe);
	}
}

static void check_clean_stop(void)
{
	assert(halt_calls == 1 && posts == 1 && acked == 1 && restarts == 1);
	assert(freed == 4 && gated_clocks == 1 && resets == 1);
	assert(med_link.state == RG_MED_IDLE && med_link.remote_ready && layouts_sent == 1);
	assert(ctrl.dpmaif_state == HIFDPMAIF_STATE_PWROFF);
	assert(!box.stop_posted && !box.failed && !clr && !notify_calls && !irq_disabled);
	check_mappings(false);
}

static void check_late_events(int rc)
{
	int original_acks = acked, original_posts = posts, original_restarts = restarts;

	assert(announce() == -EALREADY);
	reply_pending(0, 0);
	assert(rg_med_box_interrupt(box.irq, &box) == IRQ_HANDLED);
	assert(acked == original_acks && med_link.state == RG_MED_FAULT);
	assert(rg_med_arm(&med_link) == -EBUSY && start(DPMAIF_HIF_ID) == rc);
	assert(fsm_broadcast_state(&fsm, GATED) == rc && fsm.md_state != GATED);
	assert(posts == original_posts && restarts == original_restarts && layouts_sent == 1);
	assert(!freed && !gated_clocks && !resets);
	check_mappings(true);
}

static void force_during_boot(const char *name)
{
	struct ccci_fsm_monitor monitor = { .md_id = MD_SYS1 };
	bool denied = !strcmp(name, "force-dma-busy");
	bool alloc_case = !strcmp(name, "force-enqueue-failed");

	test.reader_busy = denied;
	test.pre_timeout = !strcmp(name, "force-pre-timeout");
	fsm.curr_state = CCCI_FSM_GATED;
	fsm.md_state = GATED;
	if (alloc_case) {
		fail_alloc = true;
		assert(force_md_stop(&monitor) < 0);
		fail_alloc = false;
	} else {
		duplicate_start = !strcmp(name, "force-hs1");
		force_at = !strcmp(name, "force-hs2") ? BOOT_WAITING_FOR_HS2 : BOOT_WAITING_FOR_HS1;
		assert(fsm_append_command(&fsm, CCCI_COMMAND_START, FSM_CMD_FLAG_WAIT_FOR_COMPLETE) < 0);
		assert(!force_at && !fsm.needforcestop && !exceptions);
		assert(!awake && stays == 2 && stays == relaxes && starts == 1);
		assert(hw_stops == !test.pre_timeout);
		if (denied || test.pre_timeout) {
			assert(fsm.md_state == WAITING_TO_STOP && fsm.curr_state == CCCI_FSM_STOPPING);
			assert(med_link.state == RG_MED_FAULT && !freed && !gated_clocks && !resets);
			assert(fsm_append_command(&fsm, CCCI_COMMAND_START,
				FSM_CMD_FLAG_WAIT_FOR_COMPLETE) < 0);
			assert(starts == 1 && !awake && stays == relaxes);
			check_mappings(true);
			return;
		}
		assert(fsm.md_state == GATED && fsm.curr_state == CCCI_FSM_GATED);
		check_clean_stop();
	}
	users_until = ticks + 3;
	assert(!fsm_append_command(&fsm, CCCI_COMMAND_START, FSM_CMD_FLAG_WAIT_FOR_COMPLETE));
	assert(first_start_tick >= users_until && fsm.md_state == READY && !exceptions);
	assert(fsm.curr_state == CCCI_FSM_READY && !awake && stays == relaxes);
	assert(med_link.state == RG_MED_UP && layouts_sent == (alloc_case ? 1 : 2));
	check_mappings(true);
}

int main(int argc, char **argv)
{
	assert(argc == 2);
	const char *name = argv[1];
	static typeof(*modem.ops) modem_ops = { .force_assert = md_cd_force_assert };
	bool lost_pool = !strcmp(name, "rearm-incomplete-pool");
	bool changed_ring = !strcmp(name, "rearm-changed-ring");
	bool missing = !strcmp(name, "no-hif");
	bool up_reset = !strcmp(name, "up-reset");
	bool rx_reset = !strcmp(name, "rx-reset");
	bool late_zero = !strcmp(name, "late-zero");
	bool stop_race = !strcmp(name, "stop-race");
	bool stopping_reset = !strcmp(name, "stopping-reset");
	bool foreign = !strcmp(name, "foreign-fault");

	modem.ops = &modem_ops;
	INIT_LIST_HEAD(&fsm.command_queue);
	INIT_LIST_HEAD(&fsm.event_queue);
	for (unsigned int i = 0; i < ARRAY_SIZE(cases); i++)
		if (!strcmp(name, cases[i].name))
			test = cases[i];
	bind_owner();

	if (!strncmp(name, "force-", 6)) {
		force_during_boot(name);
		return 0;
	}

	assert(!start(DPMAIF_HIF_ID) && med_link.state == RG_MED_UP && !med_link.remote_ready);
	assert(layouts_sent == 1);
	check_mappings(true);
	pending_reads = wake_calls = 0;

	if (!strcmp(name, "clean-session") || lost_pool || changed_ring) {
		assert(!fsm_append_command(&fsm, CCCI_COMMAND_STOP, FSM_CMD_FLAG_WAIT_FOR_COMPLETE));
		assert(fsm.curr_state == CCCI_FSM_GATED && fsm.md_state == GATED && hw_stops == 1);
		check_clean_stop();
		if (lost_pool || changed_ring) {
			if (lost_pool)
				box.pool.mapped--;
			else
				fe[0x4100 / 4] += sizeof(struct rg_med_dma_desc);
			assert(fsm_append_command(&fsm, CCCI_COMMAND_START, FSM_CMD_FLAG_WAIT_FOR_COMPLETE) < 0);
			assert(fsm.curr_state == CCCI_FSM_GATED && fsm.md_state == GATED && !starts);
			assert(ctrl.dpmaif_state == HIFDPMAIF_STATE_PWROFF && layouts_sent == 1 && !retired);
			return 0;
		}
		assert(!fsm_append_command(&fsm, CCCI_COMMAND_START, FSM_CMD_FLAG_WAIT_FOR_COMPLETE));
		assert(fsm.curr_state == CCCI_FSM_READY && fsm.md_state == READY && !exceptions);
		assert(med_link.state == RG_MED_UP && !med_link.remote_ready && layouts_sent == 2);
		clr = BIT(rg_med_rx_pin.bit);
		assert(rg_med_box_interrupt(box.irq, &box) == IRQ_HANDLED && rx_delivered == 1);
		check_mappings(true);
		return 0;
	}

	if (stop_race || stopping_reset || foreign) {
		assert(!box.stop_posted);
		if (stop_race)
			assert(!fsm_append_command(&fsm, CCCI_COMMAND_STOP, 0));
		if (stopping_reset)
			fsm.curr_state = CCCI_FSM_STOPPING;
		reply_pending(5, 5);
		if (foreign)
			clr |= BIT(7);
		assert(rg_med_box_interrupt(box.irq, &box) == IRQ_HANDLED);
		if (stop_race) {
			struct ccci_fsm_command *tail = container_of(fsm.command_queue.prev,
				struct ccci_fsm_command, entry);
			assert(tail->cmd_id == CCCI_COMMAND_MED_ASSERT);
		} else {
			assert(list_empty(&fsm.command_queue));
		}
		run_work();
		run_commands();
		assert(!assert_signals && !shared_assert.error_code && !acked && !retired);
		assert(med_link.state == RG_MED_FAULT && box.failed && notify_calls == 1);
		assert(!freed && !gated_clocks && !resets && !restarts);
		check_mappings(true);
		if (stop_race)
			assert(fsm.curr_state == CCCI_FSM_STOPPING && !awake && stays == relaxes);
		return 0;
	}

	if (up_reset || rx_reset) {
		u32 status = BIT(rg_med_reply_pin.bit);

		assert(!box.stop_posted);
		if (rx_reset) {
			status |= BIT(rg_med_rx_pin.bit);
			regs[rg_med_rx_pin.word] = 0x11223344;
			regs[rg_med_rx_pin.word + 1] = 0x55667788;
		}
		fail_alloc = up_reset; /* The only 5/5 arrives while allocations fail. */
		reply_pending(5, 5);
		clr = status;
		assert(rg_med_box_interrupt(box.irq, &box) == IRQ_HANDLED);
		/* The merged IRQ faults before its deferred work runs. */
		assert(med_link.state == RG_MED_FAULT);
		assert(box.failed && irq_disabled == 1 && !box.stop_posted);
		assert(!clr && !acked && !rx_delivered && !box.rx_notifications);
		assert(!notify_calls && !retired && !freed && !gated_clocks && !resets);
		assert(ctrl.txq[2].req_wq && ctrl.txq[3].req_wq);
		assert(!assert_signals && !shared_assert.error_code);
		run_work();
		run_commands();
		assert(assert_signals == 1 && shared_assert.error_code == 0x700);
		assert(notify_calls == 1 && notify_val == SCP_EVENT_STOP_BY_WDT);
		assert(wake_calls == 1 && med_link.state == RG_MED_FAULT);
		if (rx_reset) {
			/* A later 0/0 cannot ack, restart or reclaim. */
			reply_pending(0, 0);
			assert(rg_med_box_interrupt(box.irq, &box) == IRQ_HANDLED);
			assert(!acked && med_link.state == RG_MED_FAULT && !retired);
		}
		check_mappings(true);
		assert(pre(DPMAIF_HIF_ID) == -EIO && !halt_calls && !posts);
		assert(stop(DPMAIF_HIF_ID) == -EIO && !retired);
		return 0;
	}

	if (missing) {
		ccci_hif[DPMAIF_HIF_ID] = NULL;
		assert(fsm_broadcast_state(&fsm, BOOT_WAITING_FOR_HS1) == -ENODEV);
		assert(fsm.md_state == READY && last_port_state == READY);
		return 0;
	}

	if (!strcmp(name, "busy-clears") || !strcmp(name, "busy-stuck") ||
	    !strcmp(name, "stale-reply") || !strcmp(name, "posted-timeout")) {
		bool clears = !strcmp(name, "busy-clears");
		bool stuck = !strcmp(name, "busy-stuck");
		bool stale = !strcmp(name, "stale-reply");
		const u32 stop_word = 0;

		if (clears || stuck) {
			set = BIT(rg_med_stop_pin.bit);
			busy_polls = clears ? 11 : 12;
		} else if (stale) {
			reply_pending(0, 0);
		} else {
			test.reply = REPLY_NONE;
		}
		assert(!fsm_broadcast_state(&fsm, WAITING_TO_STOP));
		int rc = fsm_broadcast_state(&fsm, GATED);
		if (clears) {
			assert(!rc && payload_writes == 1);
			check_clean_stop();
		} else if (stuck || stale) {
			assert(rc == -EBUSY && !posts && !payload_writes && !retired);
		} else {
			assert(rc == -ETIMEDOUT && posts == 1 && payload_writes == 1);
			assert(!set && box.stop_posted && !retired);
			assert(rg_med_post(&box, &rg_med_stop_pin, &stop_word) == -EBUSY);
			assert(fsm_broadcast_state(&fsm, GATED) == rc && posts == 1);
		}
		if (!clears) {
			assert(!freed && !restarts && !resets && !gated_clocks);
			check_mappings(true);
		}
		assert(!assert_signals && pending_reads == (clears || stuck ? 11U : 1U));
		return 0;
	}

	if (late_zero) {
		test.reply = REPLY_NONE;
		int rc = fsm_broadcast_state(&fsm, WAITING_TO_STOP);

		assert(rc == 0 && halt_calls == 1 && irqs == 1 && !posts && !acked);
		rc = fsm_broadcast_state(&fsm, GATED);
		assert(rc == -ETIMEDOUT);
		assert(med_link.state == RG_MED_FAULT && box.stop_posted);
		assert(!box.failed && !notify_calls && !retired && !freed);
		assert(!gated_clocks && !resets && ctrl.dpmaif_state == HIFDPMAIF_STATE_PWRON);
		check_late_events(rc);
		assert(!acked && !box.failed && !restarts);
		return 0;
	}

	assert(test.name);
	if (!test.direct) {
		int rc = fsm_broadcast_state(&fsm, WAITING_TO_STOP);

		assert(rc == (test.pre_timeout ? -ETIMEDOUT : 0));
		assert(halt_calls == 1 && irqs == 1 && !posts && !freed);
		assert(!retired && !gated_clocks && !resets && !acked && !restarts);
	}
	int rc = fsm_broadcast_state(&fsm, GATED);

	assert(rc == test.expected && halt_calls == 1 && irqs == 1 && posts == !test.pre_timeout);
	assert(acked == (posts && test.reply == REPLY_ZERO));
	assert(restarts == (acked && !test.no_restart && test.before_restart == UNCHANGED));
	if (!rc) {
		assert(fsm.md_state == GATED && last_port_state == GATED);
		check_clean_stop();
	} else {
		assert(med_link.state == RG_MED_FAULT && ctrl.dpmaif_state == HIFDPMAIF_STATE_PWRON);
		assert(fsm.md_state != GATED && last_port_state != GATED);
		if (test.reply == REPLY_RESET || test.event == FAULT || test.event == READY_THEN_FAULT) {
			assert(!assert_signals && list_empty(&fsm.command_queue));
			assert(box.failed && irq_disabled == 1 && !box.stop_posted && !clr);
			assert(notify_calls == 1 && notify_val == SCP_EVENT_STOP_BY_WDT);
		} else {
			assert(!box.failed && !notify_calls && !irq_disabled);
			assert(box.stop_posted == (posts && !acked) && !clr);
		}
		check_late_events(rc);
	}
	return 0;
}
