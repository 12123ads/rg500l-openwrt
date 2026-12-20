// SPDX-License-Identifier: GPL-2.0-only
/* QEMU-only. The memory owner and hardware operations are virtual. */
#include <linux/module.h>
#include <linux/sched/clock.h>
#include <linux/of.h>
#include <linux/delay.h>
#include <linux/mutex.h>
#include <linux/vmalloc.h>
#include "rg500l_med_stop.h"
static unsigned int fail_map = ~0U;
#include "rg500l_med_mbox.h"
#include <linux/irq_sim.h>

#define _DPMAIF_MED_SUPPORT_
#define _DPMAIF_GEN98_CODA_
#define CCCI_NORMAL_LOG(...) do { } while (0)
#define CCCI_DEBUG_LOG(...) do { } while (0)
#define CCCI_HISTORY_TAG_LOG(...) do { } while (0)
#define CCCI_ERROR_LOG(...) do { } while (0)
#define DPMAIF_TRAFFIC_MONITOR_INTERVAL 0
#define DPMAIF_HIF_ID 2
enum { HIFDPMAIF_STATE_MIN, HIFDPMAIF_STATE_PWROFF, HIFDPMAIF_STATE_PWRON };
struct dpmaif_rx_queue {
	bool que_started;
	atomic_t ipi_processing, should_ipi_re_process;
	int dpmaif_rxq0_task;
};
#define DPMAIF_TXQ_NUM 4
#define UL_INT_DONE_OFFSET 0
#define DPMAIF_UL_INT_QDONE_MSK 0xc
#define CCCI_ERR_INVALID_QUEUE_INDEX 1
int hif_empty_query(int qno);
struct dpmaif_tx_queue { atomic_t tx_budget; unsigned int drb_size_cnt; };
static struct hif_dpmaif_ctrl {
	struct dpmaif_tx_queue txq[DPMAIF_TXQ_NUM];
	int *clk_ref0, *clk_ref1;
	int dpmaif_state, md_id, rx_wakelock;
	struct dpmaif_rx_queue rxq[1];
	struct { u64 latest_q_rx_isr_time[1]; } traffic_info;
} ctrl, *dpmaif_ctrl = &ctrl;
static struct rg_med_stop med_stop;
static struct rg_med_link med_link;
static struct rg_med_owner owner;
static BLOCKING_NOTIFIER_HEAD(med_faults);
static DEFINE_MUTEX(med_lifecycle);
static int med_error;

enum scenario { SYNC_ACK, ASYNC_ACK, NO_ACK, STUCK_SEND, RESET, DMA_BUSY,
		STOP_FAIL, HW_BUSY, START_FAIL, WDT, PRESTOP, PRESTOP_BUSY, CLK0_FAIL, CLK1_FAIL, REJECT_STOP };
static enum scenario scenario;
static unsigned int trace, dispatches, scheduled, wakeups;
static int clocks[2], premature, startup_rx;
static int med_enable_clocks(void);
static int clk_prepare_enable(int *clock)
{
	if ((scenario == CLK0_FAIL && clock == clocks) ||
	    (scenario == CLK1_FAIL && clock == clocks + 1))
		return -EIO;
	(*clock)++;
	return 0;
}
static void clk_disable_unprepare(int *clock) { (*clock)--; }
static int reentry, ack_rc, duplicate_rc;
static const u32 message[2], reset[2] = { 5, 5 }, firmware_size = 0x20000;
#define tasklet_hi_schedule(t) (scheduled++)
#define __pm_stay_awake(w) (wakeups++)
#define __pm_relax(w) (wakeups--)

static void dpmaif_disable_irq(void *unused) { trace = trace * 10 + 1; }
static void dpmaif_stop_hw(void)
{
	trace = trace * 10 + 2;
	if (scenario == HW_BUSY || scenario == PRESTOP_BUSY)
		med_error = -ETIMEDOUT;
}
static void dpmaif_stop_tx_sw(int id) { trace = trace * 10 + 3; }
static void dpmaif_stop_rx_sw(int id) { trace = trace * 10 + 4; }
static void ccci_hif_dpmaif_set_clk(int on) { trace = trace * 10 + 5; }
static void dpmaif_hw_reset(int id) { trace = trace * 10 + 6; }
static int med_start_locked(unsigned char id)
{
	int rc = rg_med_arm(&med_link);

	if (rc)
		return rc;
	rc = med_enable_clocks();
	if (rc)
		return rc;
	ctrl.dpmaif_state = HIFDPMAIF_STATE_PWRON;
	ctrl.rxq[0].que_started = true;
	return rg_med_send(&med_link, false);
}
int dpmaif_start(unsigned char id);
int dpmaif_stop(unsigned char id);
#include "med-driver.h"

static void delayed_ack(struct work_struct *work)
{
	ack_rc = rg_med_irq(&owner, 2, 11, message, 2);
}
static DECLARE_DELAYED_WORK(reply, delayed_ack);
static DECLARE_COMPLETION(release_notify);

static int send(const struct rg_med_pin *pin, const u32 *words)
{
	if (pin->id == 11) {
		if (pin->bit || pin->word || pin->length != 18 ||
		    memcmp(words, owner.layout.ready, 72))
			return -EINVAL;
		premature = dpmaif_write_room(DPMAIF_HIF_ID, 2) || hif_empty_query(3) ||
			dpmaif_give_more(DPMAIF_HIF_ID, 0) != -EBUSY;
		startup_rx = rg_med_irq(&owner, 2, 10, message, 2);
		startup_rx |= rg_med_irq(&owner, 2, 10, message, 2);
		premature |= scheduled || wakeups;
		return scenario == START_FAIL ? -EIO : 0;
	}
	if (pin->id != 13 || pin->bit != 9 || pin->word != 18 ||
	    pin->length != 1 || words[0] || trace != 12)
		return -EINVAL;
	dispatches++;
	reentry = dpmaif_start(DPMAIF_HIF_ID);
	if (rg_med_irq(&owner, 2, 10, message, 2) != -EPROTO)
		return -EINVAL;
	if (scenario == REJECT_STOP)
		return -EBUSY;
	if (scenario == ASYNC_ACK) {
		schedule_delayed_work(&reply, msecs_to_jiffies(25));
	} else if (scenario != NO_ACK) {
		ack_rc = rg_med_irq(&owner, 2, 11, scenario == RESET ? reset : message, 2);
		duplicate_rc = rg_med_irq(&owner, 2, 11, message, 2);
		if (scenario == STUCK_SEND)
			wait_for_completion_timeout(&release_notify, 4 * HZ);
	}
	return scenario == STOP_FAIL ? -EIO : 0;
}

static bool refuse, change_mapping;
static int prepare(void)
{
	if (change_mapping)
		owner.mapped--;
	if (refuse) {
		/* The old implementation cached this event during prepare. */
		if (rg_med_firmware_ready(&owner, 1, 9, &firmware_size, 1) != -EALREADY)
			return -EINVAL;
		return -EBUSY;
	}
	return 0;
}
static bool stopped(void) { return scenario != DMA_BUSY; }

/* ARM64 readl/writel operate only on guest-owned words here. No hardware
 * mapping or platform probe is compiled into this fixture. Model W1C and
 * the remote consumption of SET explicitly at the interrupt boundary. */
static u32 payload[64], ring, incoming, fe[0x4700/4];
static struct rg_med_mailbox box;
static DEFINE_SPINLOCK(fe_lock);
static DECLARE_COMPLETION(handled);
static irqreturn_t dispatched;
static int outcome;

static irqreturn_t virtual_irq(int irq, void *arg)
{
	dispatched = rg_med_box_interrupt(irq, arg);
	complete(&handled);
	return dispatched;
}

static int deliver(u32 bits)
{
	reinit_completion(&handled);
	WRITE_ONCE(incoming, bits);
	if (irq_set_irqchip_state(box.irq, IRQCHIP_STATE_PENDING, true) ||
	    !wait_for_completion_timeout(&handled, HZ) || dispatched != IRQ_HANDLED)
		return -EIO;
	WRITE_ONCE(incoming, 0);
	return 0;
}

static void remote_stop(struct work_struct *work)
{
	if (READ_ONCE(ring) != BIT(9) || READ_ONCE(payload[18]) ||
	    READ_ONCE(payload[19]) != 0x5a5a5a5a) {
		outcome = -EINVAL;
		return;
	}
	WRITE_ONCE(ring, 0);
	payload[22] = payload[23] = 0;
	outcome = deliver(BIT(10) | BIT(11));
}
static DECLARE_WORK(remote, remote_stop);

static int post_and_reply(const struct rg_med_pin *pin, const u32 *data)
{
	int rc = med_post(pin, data);

	if (!rc && pin == &rg_med_stop_pin)
		schedule_work(&remote);
	return rc;
}

static int grant_fe(void)
{
	struct rg_med_dma_desc *tx = med_queue_base(1), *rx = med_queue_base(2);

	if (med_link.state != RG_MED_STARTING || ctrl.dpmaif_state != HIFDPMAIF_STATE_PWRON ||
	    !ctrl.rxq[0].que_started || !clocks[0] || !clocks[1] ||
	    box.pool.mapped != RG_MED_RX_COUNT ||
	    rg_med_pool_stage(&box.pool, box.dma_dev, &owner) != -EBUSY)
		return -EINVAL;
	for (int i = 0; i < RG_MED_RX_COUNT; i++)
		if (rx[i].word[0] != box.pool.addresses[i] || rx[i].word[1] != 0x60000)
			return -EINVAL;
	for (int i = 0; i < RG_MED_TX_COUNT; i++)
		if (tx[i].word[1] != 0xc0000000 || tx[i].word[4] != 0x40000)
			return -EINVAL;
	static const unsigned int protected[] = { 0x4204, 0x4604, 0x4000, 0x4100, 0x4500 };

	for (int i = 0; i < ARRAY_SIZE(protected); i++) {
		fe[protected[i]/4] = 1;
		if (rg_med_fe_start(&box) != -EBUSY || fe[0x4504/4])
			return -EINVAL;
		fe[protected[i]/4] = 0;
	}
	fe[0x124/4] = 0x21;
	return 0;
}

static int check_fe(void)
{
	static const unsigned int fields[] = {
		0x4000, 0x4004, 0x4100, 0x4104, 0x4500, 0x4504, 0x4204, 0x4604, 0x124
	};

	if (fe[0x124/4] != 0x1ac81025 || fe[0x4508/4] != 28899 ||
	    fe[0x4108/4] != 4199 || fe[0x4008/4] || fe[0x4208/4] != 1 ||
	    fe[0x4250/4] != BIT(16) || fe[0x4228/4] != BIT(16) ||
	    fe[0x4628/4] != BIT(31) || !rg_med_fe_ready(&box))
		return -EINVAL;
	for (int n = 0; n < ARRAY_SIZE(fields); n++) {
		unsigned int i = fields[n]/4;

		fe[i] ^= 4;
		if (rg_med_post(&box, &rg_med_ready_pin, owner.layout.ready) != -ENODEV || ring)
			return -EINVAL;
		fe[i] ^= 4;
	}
	fe[0x4204/4] |= 0xa;
	return rg_med_fe_ready(&box) ? 0 : -EINVAL;
}

static int mailbox_test(void)
{
	struct platform_device_info info = {
		.name = "med-virt-rx", .id = PLATFORM_DEVID_NONE, .dma_mask = DMA_BIT_MASK(32),
	};
	struct platform_device *pdev;
	struct irq_domain *domain;
	int rc = -EINVAL;

	scenario = SYNC_ACK;
	med_error = 0;
	trace = scheduled = wakeups = 0;
	memset(&med_link, 0, sizeof(med_link));
	rg_med_stop_init(&med_stop, med_send_stop);
	pdev = platform_device_register_full(&info);
	if (IS_ERR(pdev))
		return PTR_ERR(pdev);
	box.dma_dev = &pdev->dev;
	box.owner = owner;
	box.claim_idle = prepare;
	box.grant_fe = grant_fe;
	box.fe_lock = &fe_lock;
	box.owner.tx = post_and_reply;
	box.owner.prepare = med_prepare_dma;
	box.owner.retire = med_retire_dma;
	box.fe = (void __iomem *)fe;
	box.base = (void __iomem *)payload;
	box.set = (void __iomem *)&ring;
	box.clr = (void __iomem *)&incoming;
	spin_lock_init(&box.lock);
	INIT_WORK(&box.fault, rg_med_box_failure);
	domain = irq_domain_create_sim(NULL, 1);
	if (IS_ERR_OR_NULL(domain))
		goto done;
	box.irq = irq_create_mapping(domain, 0);
	if (!box.irq)
		goto remove;
	if (request_irq(box.irq, virtual_irq, IRQF_TRIGGER_RISING | IRQF_NO_THREAD,
			"med-virt", &box))
		goto dispose;
	memset(payload, 0x5a, sizeof(payload));
	if (rg_med_register_owner(&box.owner) ||
	    rg_med_box_interrupt(box.irq, &box) != IRQ_NONE ||
	    rg_med_post(&box, &rg_med_rx_pin, message) != -EINVAL)
		goto release;
	ring = BIT(9);
	if (rg_med_post(&box, &rg_med_ready_pin, owner.layout.ready) != -EBUSY ||
	    payload[0] != 0x5a5a5a5a || ring != BIT(9))
		goto release;
	ring = 0;
	incoming = BIT(11);
	if (rg_med_post(&box, &rg_med_ready_pin, owner.layout.ready) != -EBUSY ||
	    payload[0] != 0x5a5a5a5a || ring)
		goto release;
	incoming = 0;
	fail_map = RG_MED_RX_COUNT - 1;
	memset(owner.mapping, 0xa5, RG_MED_SIZE);
	if (rg_med_firmware_ready(&box.owner, 1, 9, &firmware_size, 1) ||
	    dpmaif_start(DPMAIF_HIF_ID) != -EIO || box.pool.dev ||
	    box.pool.buffers || box.pool.addresses || box.pool.mapped ||
	    memchr_inv(owner.mapping, 0xa5, RG_MED_SIZE) || ring)
		goto release;
	fail_map = ~0U;
	if (rg_med_firmware_ready(&box.owner, 1, 9, &firmware_size, 1) ||
	    dpmaif_start(DPMAIF_HIF_ID) || ring != BIT(0) ||
	    memcmp(payload, owner.layout.ready, sizeof(owner.layout.ready)) ||
	    payload[18] != 0x5a5a5a5a)
		goto release;
	ring = 0;
	if (check_fe() || deliver(BIT(10)) || scheduled != 1 || wakeups != 1)
		goto release;
	med_rx_complete(ctrl.rxq);
	if (wakeups || deliver(BIT(11)) || med_link.state != RG_MED_UP)
		goto release;
	outcome = -EINPROGRESS;
	if (dpmaif_stop(DPMAIF_HIF_ID))
		goto release;
	flush_work(&remote);
	if (outcome || trace != 123456 || scheduled != 1 || med_link.state != RG_MED_IDLE ||
	    box.stop_posted || ring || incoming || box.pool.dev || box.pool.mapped ||
	    box.pool.buffers || box.pool.addresses)
		goto release;
	pr_notice("RG-DMA-PASS rollback=4199 maps=4200 release=4200 fields=9\n");
	/* A second handover gets new buffers. ACK alone cannot release
	 * them while the simulated remote still owns DMA. */
	memset(payload, 0x5a, sizeof(payload));
	memset(fe, 0, sizeof(fe));
	trace = 0;
	scenario = DMA_BUSY;
	if (rg_med_firmware_ready(&box.owner, 3, 29, &firmware_size, 1) ||
	    dpmaif_start(DPMAIF_HIF_ID) || ring != BIT(0))
		goto release;
	ring = 0;
	outcome = -EINPROGRESS;
	if (dpmaif_stop(DPMAIF_HIF_ID) != -EBUSY)
		goto release;
	flush_work(&remote);
	if (trace != 12 || outcome || med_link.state != RG_MED_FAULT ||
	    box.pool.mapped != RG_MED_RX_COUNT || !box.pool.buffers ||
	    !box.pool.addresses || dpmaif_start(DPMAIF_HIF_ID) != -EBUSY)
		goto release;
	pr_notice("RG-DMA-BUSY retained=4200 rearm=blocked\n");
	if (deliver(BIT(31) | BIT(11)))
		goto release;
	flush_work(&box.fault);
	if (!box.failed || med_link.state != RG_MED_FAULT ||
	    rg_med_post(&box, &rg_med_ready_pin, owner.layout.ready) != -EIO || ring)
		goto release;
	rc = 0;
	pr_notice("RG-MBOX-PASS ready=18 stop=1 irq=rx,late,both,foreign\n");
release:
	flush_work(&med_stop.work);
	flush_work(&remote);
	free_irq(box.irq, &box);
	flush_work(&box.fault);
dispose:
	irq_dispose_mapping(box.irq);
remove:
	irq_domain_remove_sim(domain);
done:
	/* The disposable guest is the sole owner; there is no real DMA. */
	rg_med_pool_clear(&box.pool);
	platform_device_unregister(pdev);
	return rc;
}

#define CHECK(x) do { if (!(x)) { pr_err("RG-MED-FAIL line %d case=%d\n", __LINE__, scenario); return; } } while (0)
static void exercise(void)
{
	static const int errors[] = { 0, 0, -ETIMEDOUT, -ETIMEDOUT, -EIO,
				      -EBUSY, -EIO, -ETIMEDOUT, -EIO, -EIO, 0, -ETIMEDOUT, -EIO, -EIO, -EBUSY };
	struct rg_med_owner other;
	unsigned long start;
	int ret;

	if (of_property_present(of_chosen, "rg500l,expect-rejection")) {
		CHECK(!rg_med_read_layout(&owner.layout));
		pr_notice("RG-MED-REJECT\n");
		return;
	}
	CHECK(rg_med_read_layout(&owner.layout));
	CHECK(owner.layout.block[0].base == 0x61000000);
	for (int q = 0; q < DPMAIF_TXQ_NUM; q++) {
		atomic_set(&ctrl.txq[q].tx_budget, 64);
		ctrl.txq[q].drb_size_cnt = 128;
		CHECK(!dpmaif_write_room(DPMAIF_HIF_ID, q) && !hif_empty_query(q));
	}
	CHECK(dpmaif_start(DPMAIF_HIF_ID) == -ENODEV);
	owner.tx = send;
	owner.prepare = prepare;
	owner.stopped = stopped;
	owner.mapped = RG_MED_SIZE;
	CHECK(rg_med_register_owner(&owner) == -EINVAL);
	owner.mapping = vzalloc(RG_MED_SIZE);
	CHECK(owner.mapping);
	other = owner;
	other.mapped--;
	CHECK(rg_med_register_owner(&other) == -EINVAL);
	other = owner;
	other.layout.block[9].size++;
	CHECK(rg_med_register_owner(&other) == -EINVAL);
	CHECK(!rg_med_register_owner(&owner));
	CHECK(rg_med_register_owner(&owner) == -EBUSY);
	refuse = true;
	CHECK(!rg_med_firmware_ready(&owner, 1, 9, &firmware_size, 1));
	CHECK(dpmaif_start(DPMAIF_HIF_ID) == -EBUSY);
	refuse = false;
	CHECK(dpmaif_start(DPMAIF_HIF_ID) == -EAGAIN);
	CHECK(!rg_med_firmware_ready(&owner, 3, 29, &firmware_size, 1));
	change_mapping = true;
	CHECK(dpmaif_start(DPMAIF_HIF_ID) == -EIO);
	CHECK(med_link.state == RG_MED_FAULT && !scheduled && !wakeups);
	change_mapping = false;
	owner.mapped++;
	memset(&med_link, 0, sizeof(med_link));
	med_error = 0;
	CHECK(!rg_med_register_owner(&owner));
	CHECK(med_queue_base(6) == owner.mapping + owner.layout.block[6].base - 0x61000000);
	CHECK(med_queue_base(9) + owner.layout.block[9].size == owner.mapping + RG_MED_USED);
	CHECK(rg_med_firmware_ready(&other, 1, 9, &firmware_size, 1) == -ENODEV);
	CHECK(rg_med_firmware_ready(&owner, 3, 9, &firmware_size, 1) == -EINVAL);
	CHECK(rg_med_firmware_ready(&owner, 1, 29, &firmware_size, 1) == -EINVAL);
	CHECK(rg_med_firmware_ready(&owner, 1, 9, reset, 1) == -EINVAL);
	CHECK(rg_med_firmware_ready(&owner, 1, 9, &firmware_size, 2) == -EINVAL);
	CHECK(rg_med_firmware_ready(&owner, 2, 11, &firmware_size, 1) == -EINVAL);
	pr_notice("RG-MED-QUEUES\n");
	rg_med_stop_init(&med_stop, med_send_stop);
	CHECK(med_enable_clocks() == -ENODEV);
	ctrl.clk_ref0 = clocks;
	ctrl.clk_ref1 = clocks + 1;
	for (scenario = SYNC_ACK; scenario <= REJECT_STOP; scenario++) {
		clocks[0] = clocks[1] = 0;
		premature = startup_rx = -1;
		/* Fresh virtual boot after a latched failure. No outstanding work. */
		if (scenario > NO_ACK) {
			med_error = 0;
			memset(&med_link, 0, sizeof(med_link));
			CHECK(!rg_med_register_owner(&owner));
			rg_med_stop_init(&med_stop, med_send_stop);
		}
		trace = dispatches = scheduled = wakeups = 0;
		reentry = ack_rc = duplicate_rc = 1;
		CHECK(dpmaif_start(DPMAIF_HIF_ID) == -EAGAIN);
		CHECK(!rg_med_firmware_ready(&owner, scenario % 2 ? 1 : 3,
					     scenario % 2 ? 9 : 29, &firmware_size, 1));
		CHECK(rg_med_firmware_ready(&owner, 1, 9, &firmware_size, 1) == -EALREADY);
		ret = dpmaif_start(DPMAIF_HIF_ID);
		CHECK(rg_med_firmware_ready(&owner, 3, 29, &firmware_size, 1) == -EALREADY);
		if (scenario == CLK0_FAIL || scenario == CLK1_FAIL) {
			CHECK(ret == -EIO && !clocks[0] && !clocks[1] && startup_rx == -1);
		} else if (scenario == START_FAIL) {
			CHECK(ret == -EIO && !scheduled && !wakeups && !premature && !startup_rx);
		} else {
			CHECK(!ret && !premature && !startup_rx && scheduled == 1 && wakeups == 1);
			med_rx_complete(ctrl.rxq);
			CHECK(!wakeups && scheduled == 1);
			scheduled = 0;
			for (int q = -1; q <= DPMAIF_TXQ_NUM; q++) {
				bool ap = q == 2 || q == 3;

				CHECK(dpmaif_write_room(DPMAIF_HIF_ID, q) == (ap ? 64 : 0));
				CHECK(hif_empty_query(q) == ap);
			}
			CHECK(rg_med_irq(&other, 2, 10, message, 2) == -EINVAL);
			CHECK(rg_med_irq(&owner, 1, 10, message, 2) == -EINVAL);
			CHECK(rg_med_irq(&owner, 2, 10, message, 1) == -EINVAL);
			CHECK(rg_med_irq(&owner, 2, 11, message, 2) == -EPROTO);
			CHECK(!rg_med_irq(&owner, 2, 10, message, 2));
			CHECK(!dpmaif_give_more(DPMAIF_HIF_ID, 0));
			CHECK(scheduled == 1 && wakeups == 1);
			med_rx_complete(ctrl.rxq);
			CHECK(scheduled == 2 && wakeups == 1);
			med_rx_complete(ctrl.rxq);
			CHECK(scheduled == 2 && !wakeups);
			CHECK(dpmaif_stop(0) == -EINVAL);
		}
		if (scenario == WDT)
			CHECK(!rg_med_watchdog(&owner));
		if (scenario == PRESTOP || scenario == PRESTOP_BUSY) {
			CHECK(dpmaif_pre_stop(DPMAIF_HIF_ID) == errors[scenario]);
			CHECK(dpmaif_pre_stop(DPMAIF_HIF_ID) == errors[scenario]);
			CHECK(trace == 12 && !dispatches);
			CHECK(!dpmaif_write_room(DPMAIF_HIF_ID, 2) && !hif_empty_query(3));
			CHECK(dpmaif_give_more(DPMAIF_HIF_ID, 0) == -EBUSY);
			CHECK(rg_med_irq(&owner, 2, 10, message, 2) == -EPROTO);
			CHECK(rg_med_irq(&owner, 2, 11, message, 2) == -EPROTO);
			CHECK(dpmaif_start(DPMAIF_HIF_ID) == (scenario == PRESTOP ? -EBUSY : -ETIMEDOUT));
		}
		start = jiffies;
		ret = dpmaif_stop(DPMAIF_HIF_ID);
		CHECK(time_before(jiffies, start + 3 * HZ));
		if (scenario == STUCK_SEND)
			complete(&release_notify);
		flush_work(&med_stop.work);
		flush_delayed_work(&reply);
		CHECK(ret == errors[scenario]);
		CHECK(!dpmaif_write_room(DPMAIF_HIF_ID, 2) && !hif_empty_query(3));
		if (scenario < HW_BUSY || scenario == PRESTOP || scenario == REJECT_STOP) {
			CHECK(dispatches == 1 && reentry == -EBUSY);
			if (scenario != NO_ACK && scenario != REJECT_STOP)
				CHECK(ack_rc == (scenario == RESET ? -EIO : 0));
			if (scenario != ASYNC_ACK && scenario != NO_ACK && scenario != REJECT_STOP)
				CHECK(duplicate_rc == -EPROTO);
		} else {
			CHECK(!dispatches);
		}
		if (scenario < NO_ACK || scenario == PRESTOP) {
			CHECK(trace == 123456 && med_link.state == RG_MED_IDLE);
			CHECK(!dpmaif_stop(DPMAIF_HIF_ID) && dispatches == 1);
		} else {
			if (scenario == NO_ACK || scenario == STUCK_SEND)
				CHECK(time_after_eq(jiffies, start + HZ));
			CHECK(rg_med_irq(&owner, 2, 11, message, 2) == -EPROTO);
			CHECK(dpmaif_start(DPMAIF_HIF_ID) == ret);
			CHECK(dpmaif_pre_stop(DPMAIF_HIF_ID) == ret);
			CHECK(dpmaif_stop(DPMAIF_HIF_ID) == ret);
			CHECK(trace == (scenario >= START_FAIL && scenario != PRESTOP_BUSY && scenario != REJECT_STOP ? 0 : 12));
			CHECK(med_link.state == RG_MED_FAULT);
		}
		pr_notice("RG-MED case=%d rc=%d trace=%u\n", scenario, ret, trace);
	}
	pr_notice("RG-MED-READY\n");
	CHECK(!mailbox_test());
	pr_notice("RG-MED-PASS\n");
}

static int __init run(void)
{
	if (!of_machine_is_compatible("linux,dummy-virt"))
		return -ENODEV;
	exercise();
	return 0;
}
module_init(run);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("RG500L simulated DPMAIF handover and mailbox");
