// SPDX-License-Identifier: GPL-2.0-only
/*
 * RG500L (MT6890) MED-MCU provider.
 *
 * The resident A/B and independent trial kernels share the stock Linux
 * cold-start sequence for RV33 MED core 0, once per board boot:
 *
 *   0. verify the selected boot policy and /chosen markers before mapping,
 *   1. validate the OF contract of medmcu@15f00000 (resources, GIC
 *      tuples, pin geometry against the live send/recv tables),
 *   2. take the exclusive FE lease, map the LK queue reservation Normal
 *      Non-cacheable, install the logger block-0 control header and bind
 *      the MBOX2 DPMAIF transport,
 *   3. register the MBOX1 and MBOX3 handlers (ready, logger, error),
 *   4. publish the reservation with SMC 0xc2000528 op 8 and release
 *      core 0 with op 2 (x2 = ktime_get_ns()), the same two calls the
 *      stock kernel issues from reset_scp(),
 *   5. service IPI 9/29 (ready), IPI 28 (logger init: SMC op 9 then IPI 22
 *      on MBOX3, enable the AP logger only after the send succeeded),
 *      IPI 27 (logger wake: bounded ring drain) and IPI 8/26 (error).
 * A normal DPMAIF session stop drains the submitted MDMA TX descriptors
 * and repeats the stock core reset/release while retaining the entire FE lease.
 *
 * Cold start requires the loader to have prepared the MED image, clocks
 * and reset. This provider consumes its handoff without rerunning loader
 * operations. The 500L OTA contains no matching MED MCU payload.
 * The firmware owns mbox*_init; this driver never writes it.
 *
 * The FE lease (rg_med_fe_*) is held from first use until the board is
 * reset. Every mapping, IRQ and clock acquired here is retained on any
 * failure after publication: there is no verified FDMA drain, so nothing
 * is reclaimed, the driver cannot be unbound, and system sleep is refused.
 *
 * The RGU 0x1209 system reset path has no documented FDMA drain. No
 * reboot or shutdown callback reclaims memory on that assumption.
 */
#include <linux/arm-smccc.h>
#include <linux/bits.h>
#include <linux/delay.h>
#include <linux/dma-mapping.h>
#include <linux/errno.h>
#include <linux/interrupt.h>
#include <linux/io.h>
#include <linux/ktime.h>
#include <linux/kobject.h>
#include <linux/minmax.h>
#include <linux/mod_devicetable.h>
#include <linux/module.h>
#include <linux/notifier.h>
#include <linux/of.h>
#include <linux/of_irq.h>
#include <linux/panic.h>
#include <linux/pid.h>
#include <linux/platform_device.h>
#include <linux/pm.h>
#include <linux/printk.h>
#include <linux/slab.h>
#include <linux/string.h>
#include <linux/suspend.h>
#include <linux/sysfs.h>
#include <linux/timekeeping.h>
#include <linux/wait.h>
#include <linux/wordpart.h>
#include <linux/workqueue.h>

#include <linux/rg500l_med_boot.h>
#include <linux/rg500l_med_fe.h>
#include <linux/rg500l_med_link.h>
#include <linux/rg500l_med_mbox.h>

#ifdef CONFIG_RG500L_MED_RESIDENT
#define RG_MED_MARKER "RG-MED resident transport"
#define RG_MED_DRIVER_NAME "rg500l-med"
static DECLARE_WAIT_QUEUE_HEAD(resident_start_wait);
#else
#define RG_MED_MARKER "RG-MED physical first-start trial"
#define RG_MED_DRIVER_NAME "rg500l-med-trial"
#define RG_MED_TRIAL_ACTION (IS_ENABLED(CONFIG_RG500L_MED_PEER) ? "med-peer" : "med-ram")
#endif

/* 500L scp_logger_notify_ws: 5000 send attempts, 2 ms between attempts. */
#define RG_MED_REPLY_RETRIES	5000
#define RG_MED_REPLY_STEP_US	2000

/* No ready IPI within this window after release is a failed start. */
#define RG_MED_READY_TIMEOUT_MS		2000

/* One wake drains at most this many bytes so the kmsg stays bounded. */
#define RG_MED_WAKE_BUDGET	(64U * 1024U)
#define RG_MED_WAKE_CHUNK	1024U

/* The live DT tables never exceed this many u32s per table. */
#define RG_MED_TABLE_MAX	256

struct rg_med_trial {
	struct device *dev;

	/* MBOX1: IPI 9 ready, IPI 8 error. MBOX3: IPI 29 ready, 28/27 logger,
	 * 26 error. Both are receive-only for this trial; the single transmit
	 * use is the IPI 22 logger reply on MBOX3. */
	void __iomem *mbox1, *mbox1_set, *mbox1_clr;
	void __iomem *mbox3, *mbox3_set, *mbox3_clr;
	int irq1, irq3;

	/* LK queue reservation, Normal Non-cacheable (stock prot 0x..70b). */
	void __iomem *queue;
	phys_addr_t queue_phys;

	/* FE lease and transport. */
	struct rg_med_fe_handle fe;
	bool fe_acquired;
	struct rg_med_mailbox box;
	struct notifier_block fault_nb;
	struct notifier_block pm_nb;
	bool pm_registered;
	u32 suspend_blocked;

	struct work_struct logger_work;
	struct work_struct wake_work;
	struct work_struct fault_work;
	struct delayed_work ready_work;
	spinlock_t state_lock; /* state and counters, IRQ safe */

	enum rg_med_boot_state state;
	u32 error_count, wake_count, logger_bytes, logger_smc_count;
	u32 logger_replies, logger_send_failures, unknown_pins;
	u32 last_error[RG_MED_BOOT_ERROR_WORDS];
	u32 last_unknown_status[2];
	u32 logger_ctrl_offset;
	u32 logger_reply[2];
	bool logger_enabled;
	bool bound;
	char fault_reason[48];
};

static struct rg_med_trial *trial;

/* ------------------------------------------------------------------ */
/* Read-only state                                                     */
/* ------------------------------------------------------------------ */

static const char *const rg_med_state_names[] = {
	"idle", "bound", "resetting", "released", "ready", "logger-done", "fault"
};

static const char *rg_med_state_name(enum rg_med_boot_state state)
{
	return state <= RG_MED_BOOT_FAULT ? rg_med_state_names[state] : "invalid";
}

/* Snapshot under the IRQ-safe lock so readers never see a torn text. */
static void rg_med_fault_text(struct rg_med_trial *t, char *out, unsigned int room)
{
	unsigned long flags;

	spin_lock_irqsave(&t->state_lock, flags);
	strscpy(out, t->fault_reason, room);
	spin_unlock_irqrestore(&t->state_lock, flags);
}

static ssize_t state_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct rg_med_trial *t = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%s\n", rg_med_state_name(READ_ONCE(t->state)));
}
static DEVICE_ATTR_RO(state);


static ssize_t fault_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct rg_med_trial *t = dev_get_drvdata(dev);
	char reason[48];

	rg_med_fault_text(t, reason, sizeof(reason));
	return sysfs_emit(buf, "%s\n", reason);
}
static DEVICE_ATTR_RO(fault);

static ssize_t counters_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct rg_med_trial *t = dev_get_drvdata(dev);

	return sysfs_emit(buf,
		"error_ipi %u\nwake_ipi %u\nlogger_bytes %u\nlogger_smc %u\n"
		"logger_replies %u\nlogger_send_failures %u\nunknown_pins %u\n"
		"logger_enabled %u\nlogger_ctrl_offset 0x%x\n",
		READ_ONCE(t->error_count), READ_ONCE(t->wake_count), READ_ONCE(t->logger_bytes),
		READ_ONCE(t->logger_smc_count), READ_ONCE(t->logger_replies),
		READ_ONCE(t->logger_send_failures), READ_ONCE(t->unknown_pins),
		READ_ONCE(t->logger_enabled), READ_ONCE(t->logger_ctrl_offset));
}
static DEVICE_ATTR_RO(counters);

static ssize_t last_error_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct rg_med_trial *t = dev_get_drvdata(dev);
	unsigned long flags;
	u32 words[RG_MED_BOOT_ERROR_WORDS];
	int len = 0, i;

	spin_lock_irqsave(&t->state_lock, flags);
	memcpy(words, t->last_error, sizeof(words));
	spin_unlock_irqrestore(&t->state_lock, flags);
	for (i = 0; i < RG_MED_BOOT_ERROR_WORDS; i++)
		len += sysfs_emit_at(buf, len, "%2d 0x%08x\n", i, words[i]);
	return len;
}
static DEVICE_ATTR_RO(last_error);

static ssize_t logger_reply_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct rg_med_trial *t = dev_get_drvdata(dev);
	unsigned long flags;
	u32 reply[2];

	spin_lock_irqsave(&t->state_lock, flags);
	reply[0] = t->logger_reply[0];
	reply[1] = t->logger_reply[1];
	spin_unlock_irqrestore(&t->state_lock, flags);
	return sysfs_emit(buf, "0x%08x 0x%08x\n", reply[0], reply[1]);
}
static DEVICE_ATTR_RO(logger_reply);

static ssize_t suspend_blocked_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct rg_med_trial *t = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%u\n", READ_ONCE(t->suspend_blocked));
}
static DEVICE_ATTR_RO(suspend_blocked);

static ssize_t unknown_status_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct rg_med_trial *t = dev_get_drvdata(dev);
	unsigned long flags;
	u32 status[2];

	spin_lock_irqsave(&t->state_lock, flags);
	status[0] = t->last_unknown_status[0];
	status[1] = t->last_unknown_status[1];
	spin_unlock_irqrestore(&t->state_lock, flags);
	return sysfs_emit(buf, "mbox1 0x%08x\nmbox3 0x%08x\n", status[0], status[1]);
}
static DEVICE_ATTR_RO(unknown_status);

#ifdef CONFIG_RG500L_MED_PEER
static ssize_t rx_snapshot_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct rg_med_trial *t = dev_get_drvdata(dev);

	return rg_med_peer_rx_show(&t->box.owner, buf);
}
static DEVICE_ATTR_ADMIN_RO(rx_snapshot);
#endif

static struct attribute *rg_med_trial_attrs[] = {
	&dev_attr_state.attr, &dev_attr_fault.attr, &dev_attr_counters.attr,
	&dev_attr_last_error.attr, &dev_attr_logger_reply.attr,
	&dev_attr_suspend_blocked.attr, &dev_attr_unknown_status.attr,
#ifdef CONFIG_RG500L_MED_PEER
	&dev_attr_rx_snapshot.attr,
#endif
	NULL,
};

static const struct attribute_group rg_med_trial_group = {
	.attrs = rg_med_trial_attrs,
};

/* ------------------------------------------------------------------ */
/* State and fault recording                                           */
/* ------------------------------------------------------------------ */

/* Advance the state unless a fault has been latched. A fault is terminal
 * for the boot. Returns the resulting state. */
static enum rg_med_boot_state rg_med_set_state(struct rg_med_trial *t,
					       enum rg_med_boot_state state)
{
	unsigned long flags;
	enum rg_med_boot_state now;

	spin_lock_irqsave(&t->state_lock, flags);
	if (t->state != RG_MED_BOOT_FAULT)
		t->state = state;
	now = t->state;
	spin_unlock_irqrestore(&t->state_lock, flags);
	return now;
}

static enum rg_med_boot_state rg_med_get_state(struct rg_med_trial *t)
{
	return READ_ONCE(t->state);
}

/* Process-context fault route required by the transport: the MED link
 * is poisoned and the DPMAIF notifier chain runs. Never a stop. */
static void rg_med_fault_work(struct work_struct *work)
{
	struct rg_med_trial *t = container_of(work, struct rg_med_trial, fault_work);

	rg_med_watchdog(&t->box.owner);
}

/* Caller holds state_lock. An incoming transport fault is already broadcast. */
static void rg_med_fault_locked(struct rg_med_trial *t, const char *reason, bool local)
{
	if (t->state == RG_MED_BOOT_FAULT)
		return;
	t->state = RG_MED_BOOT_FAULT;
	strscpy(t->fault_reason, reason, sizeof(t->fault_reason));
	dev_err(t->dev, "fault: %s\n", reason);
#ifdef CONFIG_RG500L_MED_RESIDENT
	wake_up(&resident_start_wait);
#endif
	if (local)
		schedule_work(&t->fault_work);
}

static void rg_med_fault(struct rg_med_trial *t, const char *reason)
{
	unsigned long flags;

	spin_lock_irqsave(&t->state_lock, flags);
	rg_med_fault_locked(t, reason, true);
	spin_unlock_irqrestore(&t->state_lock, flags);
}

/* ------------------------------------------------------------------ */
/* FE lease callbacks for rg_med_mailbox                               */
/* ------------------------------------------------------------------ */

static bool rg_med_trial_active(struct rg_med_trial *t)
{
	enum rg_med_boot_state state = rg_med_get_state(t);

	return state == RG_MED_BOOT_BOUND;
}

/* claim_idle: called before MCU release and before descriptors are seeded.
 * The exclusive FE lease must already be held and the measured fresh-B
 * register tuple must still be present. */
static int rg_med_claim_idle(void)
{
	struct rg_med_trial *t = trial;
	int rc;

	if (!t || !rg_med_trial_active(t))
		return -ENODEV;
	rc = rg_med_fe_check_initial(&t->fe);
	if (rc)
		dev_err(t->dev, "claim_idle: FE no longer initial (%d)\n", rc);
	return rc;
}

/* grant_fe: called immediately before FE programming, before MCU release. */
static int rg_med_grant_fe(void)
{
	struct rg_med_trial *t = trial;

	if (!t || !rg_med_trial_active(t))
		return -ENODEV;
	return rg_med_fe_grant(&t->fe);
}

static bool rg_med_stopped(void)
{
	struct rg_med_trial *t = trial;

	if (!t)
		return false;
	return rg_med_fe_stopped(&t->fe);
}

/* ------------------------------------------------------------------ */
/* MBOX1 / MBOX3 dispatch                                              */
/* ------------------------------------------------------------------ */

/* Read the status snapshot of one mailbox the way stock mtk_mbox_isr
 * does: from the clear register, with an acquire barrier. */
static u32 rg_med_status(void __iomem *clr)
{
	u32 status = readl(clr);

	dma_rmb();
	return status;
}

/* Copy one pin's payload before acknowledging. */
static void rg_med_copy_pin(void __iomem *base, const struct rg_med_boot_pin *pin, u32 *out)
{
	unsigned int i;

	for (i = 0; i < pin->length; i++)
		out[i] = readl(base + rg_med_boot_word(pin, i));
}

/* Record an error payload and count under the state lock. */
static void rg_med_record_error(struct rg_med_trial *t, const u32 *words, unsigned int count)
{
	unsigned long flags;
	unsigned int i;

	spin_lock_irqsave(&t->state_lock, flags);
	for (i = 0; i < RG_MED_BOOT_ERROR_WORDS; i++)
		t->last_error[i] = i < count ? words[i] : 0;
	t->error_count++;
	spin_unlock_irqrestore(&t->state_lock, flags);
}

static void rg_med_record_unknown(struct rg_med_trial *t, unsigned int box, u32 status)
{
	unsigned long flags;

	spin_lock_irqsave(&t->state_lock, flags);
	t->last_unknown_status[box] = status;
	t->unknown_pins++;
	spin_unlock_irqrestore(&t->state_lock, flags);
}

/* Write one transmit pin and ring its doorbell, ordered as stock
 * mtk_mbox_send: payload words, mb(), then exactly one bit in the set
 * register. */
static void rg_med_send_pin(void __iomem *base, void __iomem *set,
			    const struct rg_med_boot_pin *pin, const u32 *data)
{
	unsigned int i;

	for (i = 0; i < pin->length; i++)
		writel_relaxed(data[i], base + rg_med_boot_word(pin, i));
	mb();
	writel(rg_med_boot_bit(pin), set);
}

/* 500L scp_err_info_handler (Image +0x28af4) is registered for IPI 8 and 26
 * with a ten-word receive buffer and records the firmware error. There is
 * no reply. Any assertion is a fault: the firmware is not in a state the
 * trial can use, and no ring may be touched afterwards. */
static void rg_med_handle_error(struct rg_med_trial *t, const u32 *words, unsigned int box)
{
	rg_med_record_error(t, words, RG_MED_BOOT_ERROR_WORDS);
	rg_med_fault(t, box == 1 ? "IPI 8 firmware error" : "IPI 26 firmware error");
}

/* The ready payload is the configured SCP SRAM size. MBOX1 and MBOX3
 * can both deliver it; the transport gets one announcement per start. */
static void rg_med_handle_ready(struct rg_med_trial *t, unsigned int box, u32 word)
{
	unsigned int id = box == 1 ? RG_MED_BOOT_IPI_READY_A : RG_MED_BOOT_IPI_READY_B;
	unsigned long flags;

	spin_lock_irqsave(&t->state_lock, flags);
	if (word != RG_MED_SRAM) {
		rg_med_fault_locked(t, "ready IPI with unexpected SRAM size", true);
	} else if (t->state == RG_MED_BOOT_RELEASED) {
		if (rg_med_firmware_ready(&t->box.owner, box, id, &word, 1)) {
			rg_med_fault_locked(t, "ready IPI rejected by transport", true);
		} else {
			t->state = t->logger_enabled ? RG_MED_BOOT_LOGGER_DONE : RG_MED_BOOT_READY;
			cancel_delayed_work(&t->ready_work);
#ifdef CONFIG_RG500L_MED_RESIDENT
			wake_up(&resident_start_wait);
#endif
			dev_info(t->dev, "MED core 0 ready (MBOX%u IPI %u)\n", box, id);
		}
	} else if (t->state < RG_MED_BOOT_RELEASED) {
		rg_med_fault_locked(t, "ready IPI before release", true);
	}
	spin_unlock_irqrestore(&t->state_lock, flags);
}

/* Logger completion alone does not confirm core readiness. */
static void rg_med_ready_timeout(struct work_struct *work)
{
	struct rg_med_trial *t = container_of(work, struct rg_med_trial, ready_work.work);
	unsigned long flags;

	spin_lock_irqsave(&t->state_lock, flags);
	if (t->state == RG_MED_BOOT_RELEASED)
		rg_med_fault_locked(t, "no ready IPI after release", true);
	spin_unlock_irqrestore(&t->state_lock, flags);
}

/* IPI 22 is the deferred half of the logger handshake. Only the logger
 * sends on MBOX3. Serialize publication and enable against incoming faults. */
static void rg_med_logger_register(struct work_struct *work)
{
	struct rg_med_trial *t = container_of(work, struct rg_med_trial, logger_work);
	unsigned long flags;
	unsigned int attempt;
	u32 reply[2];

	rg_med_boot_logger_reply(lower_32_bits(t->queue_phys), reply);
	for (attempt = 0; attempt < RG_MED_REPLY_RETRIES; attempt++) {
		spin_lock_irqsave(&t->state_lock, flags);
		if (t->state == RG_MED_BOOT_RESETTING || t->state == RG_MED_BOOT_FAULT) {
			spin_unlock_irqrestore(&t->state_lock, flags);
			return;
		}
		if (!(readl(t->mbox3_set) & rg_med_boot_bit(&rg_med_boot_log_reply))) {
			rg_med_send_pin(t->mbox3, t->mbox3_set, &rg_med_boot_log_reply, reply);
			memcpy(t->logger_reply, reply, sizeof(reply));
			t->logger_replies++;
			mb();
			writel(1, t->queue + RG_MED_LOG_ENABLE);
			WRITE_ONCE(t->logger_enabled, true);
			if (t->state == RG_MED_BOOT_READY)
				t->state = RG_MED_BOOT_LOGGER_DONE;
			spin_unlock_irqrestore(&t->state_lock, flags);
			dev_info(t->dev, "logger registered: SMC op 9 block 0 %pa ctrl 0x%x, IPI 22 sent\n",
				 &t->queue_phys, t->logger_ctrl_offset);
			return;
		}
		spin_unlock_irqrestore(&t->state_lock, flags);
		if (attempt + 1 < RG_MED_REPLY_RETRIES)
			usleep_range(RG_MED_REPLY_STEP_US, RG_MED_REPLY_STEP_US + 500);
	}
	/* The trial reports enable only for a published reply. */
	spin_lock_irqsave(&t->state_lock, flags);
	t->logger_send_failures++;
	spin_unlock_irqrestore(&t->state_lock, flags);
	dev_err(t->dev, "logger reply IPI 22 stayed busy, logging left disabled\n");
}

/* 500L IPI 28 publishes block 0 synchronously, then schedules IPI 22.
 * Its five firmware offsets remain pinned to the validated trial payload. */
static void rg_med_handle_logger(struct rg_med_trial *t, const u32 *words)
{
	struct rg_med_logger_req req;
	struct arm_smccc_res res;
	struct rg_med_boot_smc c;
	unsigned long flags;

	memcpy(req.word, words, sizeof(req.word));
	req.ctrl_offset = req.word[0];
	if (!rg_med_boot_logger_req_valid(&req)) {
		rg_med_record_error(t, words, RG_MED_BOOT_LOGGER_WORDS);
		rg_med_fault(t, "IPI 28 tuple outside the validated trial layout");
		return;
	}
	spin_lock_irqsave(&t->state_lock, flags);
	if (t->state < RG_MED_BOOT_RELEASED) {
		rg_med_fault_locked(t, "logger IPI before release", true);
	} else if (t->state != RG_MED_BOOT_FAULT && !t->logger_ctrl_offset) {
		t->logger_ctrl_offset = req.ctrl_offset;
		rg_med_boot_smc_logger(&c, t->queue_phys, req.ctrl_offset);
		arm_smccc_1_1_smc(c.func, c.op, c.x2, c.x3, 0, 0, 0, 0, &res);
		t->logger_smc_count++;
		schedule_work(&t->logger_work);
	}
	spin_unlock_irqrestore(&t->state_lock, flags);
}

/* IPI 27 work: the MED wrote log text. Drain the verified ring with
 * bounded copies exactly as stock scp_A_log_read_to_kmesg: copy up to the
 * write cursor or the end of the ring, emit "[SCP] %.*s", then advance
 * the read cursor the firmware observes. */
static void rg_med_logger_drain(struct work_struct *work)
{
	struct rg_med_trial *t = container_of(work, struct rg_med_trial, wake_work);
	u8 *chunk;
	unsigned long flags;
	unsigned int total = 0;

	if (!READ_ONCE(t->logger_enabled) || rg_med_get_state(t) == RG_MED_BOOT_FAULT)
		return;
	chunk = kmalloc(RG_MED_WAKE_CHUNK, GFP_KERNEL);
	if (!chunk)
		return;
	for (;;) {
		u32 rd = readl(t->queue + RG_MED_LOG_RD_CURSOR);
		u32 wr = readl(t->queue + RG_MED_LOG_WR_CURSOR);
		unsigned int i, n;

		/* Pure, host-tested length: bounded by room, stops at the write
		 * cursor or at the end of the ring. */
		n = rg_med_boot_logger_len(rd, wr, min(RG_MED_WAKE_CHUNK, RG_MED_WAKE_BUDGET - total));
		if (!n)
			break;
		memcpy_fromio(chunk, t->queue + RG_MED_LOG_RING_OFFSET + rd, n);
		for (i = 0; i < n; i++)
			if (chunk[i] < 0x20 || chunk[i] > 0x7e)
				chunk[i] = chunk[i] == '\n' ? '\n' : '.';
		/* The firmware owns the write cursor. Copy first, then
		 * advance the read cursor. */
		dma_wmb();
		writel(rg_med_boot_logger_advance(rd, n), t->queue + RG_MED_LOG_RD_CURSOR);
		printk("[SCP] %.*s", (int)n, chunk);
		total += n;
	}
	kfree(chunk);
	spin_lock_irqsave(&t->state_lock, flags);
	t->logger_bytes += total;
	t->wake_count++;
	spin_unlock_irqrestore(&t->state_lock, flags);
}

/* Process-context fault route required by the transport: never a stop. */
static int rg_med_fault_notify(struct notifier_block *nb, unsigned long event, void *data)
{
	struct rg_med_trial *t = container_of(nb, struct rg_med_trial, fault_nb);
	unsigned long flags;

	spin_lock_irqsave(&t->state_lock, flags);
	rg_med_fault_locked(t, "MED watchdog stop", false);
	spin_unlock_irqrestore(&t->state_lock, flags);
	return NOTIFY_DONE;
}

/* The lease is held for the board lifetime with remote DMA live and no
 * verified drain. System sleep would cut power and clocks under it, so
 * every suspend, hibernation or restore preparation is refused while the
 * trial is bound. Full reboot remains available, but MED DMA reset coverage
 * is still a physical-deployment prerequisite; this callback cannot prove it. */
static int rg_med_pm_notify(struct notifier_block *nb, unsigned long event, void *data)
{
	struct rg_med_trial *t = container_of(nb, struct rg_med_trial, pm_nb);
	unsigned long flags;

	switch (event) {
	case PM_SUSPEND_PREPARE:
	case PM_HIBERNATION_PREPARE:
	case PM_RESTORE_PREPARE:
		spin_lock_irqsave(&t->state_lock, flags);
		t->suspend_blocked++;
		spin_unlock_irqrestore(&t->state_lock, flags);
		dev_warn(t->dev, "system sleep refused: MED first-start lease is held until board reset\n");
		return NOTIFY_BAD;
	default:
		return NOTIFY_DONE;
	}
}

/* One mailbox interrupt. Copy every supported asserted pin, acknowledge
 * only those bits, and record anything else without clearing it so a
 * foreign owner stays visible in the status snapshot. An unknown bit
 * would keep the level-triggered line asserted, so that mailbox IRQ is
 * disabled until the board is reset; the fault work reports it. */
static irqreturn_t rg_med_mbox1_irq(int irq, void *data)
{
	struct rg_med_trial *t = data;
	const u32 known = rg_med_boot_bit(&rg_med_boot_ready_a) |
			  rg_med_boot_bit(&rg_med_boot_error_a);
	u32 status, ready = 0, error[RG_MED_BOOT_ERROR_WORDS];
	bool got_ready = false, got_error = false;

	if (irq != t->irq1)
		return IRQ_NONE;
	status = rg_med_status(t->mbox1_clr);
	if (!status)
		return IRQ_NONE;
	if (status & rg_med_boot_bit(&rg_med_boot_error_a)) {
		rg_med_copy_pin(t->mbox1, &rg_med_boot_error_a, error);
		got_error = true;
	}
	if (status & rg_med_boot_bit(&rg_med_boot_ready_a)) {
		ready = readl(t->mbox1 + rg_med_boot_word(&rg_med_boot_ready_a, 0));
		got_ready = true;
	}
	if (status & ~known) {
		rg_med_record_unknown(t, 0, status & ~known);
		rg_med_fault(t, "unknown MBOX1 pin asserted");
		disable_irq_nosync(irq);
	}
	/* Acknowledge only the copied pins, never the raw status. */
	writel(status & known, t->mbox1_clr);
	if (got_error)
		rg_med_handle_error(t, error, 1);
	if (got_ready)
		rg_med_handle_ready(t, 1, ready);
	return IRQ_HANDLED;
}

static irqreturn_t rg_med_mbox3_irq(int irq, void *data)
{
	struct rg_med_trial *t = data;
	const u32 known = rg_med_boot_bit(&rg_med_boot_ready_b) |
			  rg_med_boot_bit(&rg_med_boot_error_b) |
			  rg_med_boot_bit(&rg_med_boot_logger) | rg_med_boot_bit(&rg_med_boot_wake);
	u32 status, ready = 0, logger[RG_MED_BOOT_LOGGER_WORDS], error[RG_MED_BOOT_ERROR_WORDS];
	bool got_ready = false, got_error = false, got_logger = false, got_wake = false;

	if (irq != t->irq3)
		return IRQ_NONE;
	status = rg_med_status(t->mbox3_clr);
	if (!status)
		return IRQ_NONE;
	/* Copy every supported pin before acknowledging anything, so a
	 * simultaneous ready and logger pin is handled completely. Stock
	 * brk's on an asserted logger pin without a handler. */
	if (status & rg_med_boot_bit(&rg_med_boot_error_b)) {
		rg_med_copy_pin(t->mbox3, &rg_med_boot_error_b, error);
		got_error = true;
	}
	if (status & rg_med_boot_bit(&rg_med_boot_ready_b)) {
		ready = readl(t->mbox3 + rg_med_boot_word(&rg_med_boot_ready_b, 0));
		got_ready = true;
	}
	if (status & rg_med_boot_bit(&rg_med_boot_logger)) {
		rg_med_copy_pin(t->mbox3, &rg_med_boot_logger, logger);
		got_logger = true;
	}
	if (status & rg_med_boot_bit(&rg_med_boot_wake))
		got_wake = true;
	if (status & ~known) {
		rg_med_record_unknown(t, 1, status & ~known);
		rg_med_fault(t, "unknown MBOX3 pin asserted");
		disable_irq_nosync(irq);
	}
	writel(status & known, t->mbox3_clr);
	if (got_error)
		rg_med_handle_error(t, error, 3);
	if (got_ready)
		rg_med_handle_ready(t, 3, ready);
	if (got_logger)
		rg_med_handle_logger(t, logger);
	if (got_wake && READ_ONCE(t->logger_enabled))
		schedule_work(&t->wake_work);
	return IRQ_HANDLED;
}

/* The STOP completion wakes its waiter inside the MBOX2 ISR. Take its lock
 * before inspecting stop_posted. Leave any pending notification to its ISR. */
static bool rg_med_restart_mailboxes_idle(struct rg_med_trial *t)
{
	struct rg_med_mailbox *box = &t->box;
	unsigned long flags;
	bool idle;

	spin_lock_irqsave(&box->lock, flags);
	idle = !box->failed && !box->stop_posted && !readl(box->set) && !readl(box->clr);
	spin_unlock_irqrestore(&box->lock, flags);
	return idle && !readl(t->mbox1_set) && !readl(t->mbox1_clr) &&
	       !readl(t->mbox3_set) && !readl(t->mbox3_clr);
}

/* DPMAIF has disabled its queues and confirmed idle; paired IPI14 0/0
 * follows deletion of the MCU task that advances CTX. RV33 releases
 * submitted TX descriptors up to DTX (med_dl_tx_desc_release_flow).
 * This check covers their raw BAT payloads. FDMA and the FE RX pool stay live. */
static int rg_med_drain_raw_tx(struct rg_med_trial *t)
{
	void __iomem *fe = t->box.fe;
	u64 deadline = ktime_get_ns() + NSEC_PER_SEC;
	u32 ctx = readl(fe + 0x4008);

	do {
		u32 dtx = readl(fe + 0x400c);

		if (ctx >= RG_MED_TX_COUNT || dtx >= RG_MED_TX_COUNT)
			return -ERANGE;
		if (rg_med_get_state(t) == RG_MED_BOOT_FAULT || READ_ONCE(t->box.failed) ||
		    readl(fe + 0x4008) != ctx)
			return -EIO;
		if (dtx == ctx && !(readl(fe + 0x4204) & (BIT(1) | BIT(3))))
			return t->box.owner.prepare();
		usleep_range(1000, 2000);
	} while (ktime_get_ns() < deadline);
	return -ETIMEDOUT;
}

/* IRQ1/3 are masked. In particular, a previous-core READY or error
 * arriving up to reset assertion must never be consumed as a new READY. */
static int rg_med_restart_smc(struct rg_med_trial *t, const struct rg_med_boot_smc *c)
{
	struct arm_smccc_res res;

	if (rg_med_get_state(t) == RG_MED_BOOT_FAULT || !rg_med_restart_mailboxes_idle(t))
		return -EIO;
	arm_smccc_1_1_smc(c->func, c->op, c->x2, c->x3, 0, 0, 0, 0, &res);
	if (res.a0) {
		dev_err(t->dev, "core restart SMC op %u returned %#lx\n", c->op, res.a0);
		return -EIO;
	}
	return 0;
}

/* Called under the DPMAIF lifecycle mutex after the paired STOP. Fault
 * work may notify that same lifecycle; never join or cancel fault work. */
static int rg_med_restart(void)
{
	struct rg_med_trial *t = trial;
	struct rg_med_boot_smc release;
	enum rg_med_boot_state state;
	unsigned long flags;
	const char *reason = "unclean MED session stop";
	unsigned int i;
	int rc = -EIO;

	if (!t || !t->bound || !t->fe_acquired)
		return -ENODEV;
	disable_irq(t->irq1);
	disable_irq(t->irq3);
	state = rg_med_get_state(t);
	if ((state != RG_MED_BOOT_READY && state != RG_MED_BOOT_LOGGER_DONE) ||
	    rg_med_set_state(t, RG_MED_BOOT_RESETTING) != RG_MED_BOOT_RESETTING)
		goto out;
	cancel_delayed_work_sync(&t->ready_work);
	cancel_work_sync(&t->logger_work);
	cancel_work_sync(&t->wake_work);

	/* prepare verifies the published pool and live FE bases/configuration. */
	if (!rg_med_restart_mailboxes_idle(t) || t->box.owner.prepare())
		goto out;
	reason = "MDMA TX did not drain";
	rc = rg_med_drain_raw_tx(t);
	if (rc)
		goto out;
	reason = "MED core restart failed";
	for (i = 0; i < ARRAY_SIZE(rg_med_boot_reset); i++) {
		rc = rg_med_restart_smc(t, &rg_med_boot_reset[i]);
		if (rc)
			goto out;
	}

	spin_lock_irqsave(&t->state_lock, flags);
	if (t->state == RG_MED_BOOT_RESETTING) {
		t->logger_ctrl_offset = 0;
		memset(t->logger_reply, 0, sizeof(t->logger_reply));
		WRITE_ONCE(t->logger_enabled, false);
		writel(0, t->queue + RG_MED_LOG_ENABLE);
		dma_wmb();
		t->state = RG_MED_BOOT_RELEASED;
	} else {
		rc = -EIO;
	}
	spin_unlock_irqrestore(&t->state_lock, flags);
	if (rc)
		goto out;
	rg_med_boot_smc_release(&release, ktime_get_ns());
	rc = rg_med_restart_smc(t, &release);
	if (!rc)
		rc = t->box.owner.prepare();
	if (!rc)
		schedule_delayed_work(&t->ready_work, msecs_to_jiffies(RG_MED_READY_TIMEOUT_MS));
out:
	if (rc)
		rg_med_fault(t, reason);
	enable_irq(t->irq3);
	enable_irq(t->irq1);
	if (!rc && (rg_med_get_state(t) == RG_MED_BOOT_FAULT || READ_ONCE(t->box.failed))) {
		rg_med_fault(t, reason);
		return -EIO;
	}
	return rc;
}

/* ------------------------------------------------------------------ */
/* Probe                                                               */
/* ------------------------------------------------------------------ */

/* The peer's NAND selector lives on the chip, not in /chosen. */
static bool rg_med_trial_chosen(void)
{
	const char *action;
	int len;
#ifdef CONFIG_RG500L_MED_RESIDENT
	struct device_node *nand;
	bool valid;
#endif

	if (!of_chosen || of_property_count_strings(of_chosen, "rg500l,action") != 1 ||
	    of_property_read_string(of_chosen, "rg500l,action", &action))
		return false;
#ifdef CONFIG_RG500L_MED_RESIDENT
	if ((strcmp(action, "ab-a") && strcmp(action, "ab-b")) ||
	    !of_find_property(of_chosen, "rg500l,med-resident", &len) || len ||
	    of_property_present(of_chosen, "rg500l,med-trial") ||
	    of_property_present(of_chosen, "rg500l,med-peer"))
		return false;
	nand = of_find_node_by_path("/nfi@11005000/nand@0");
	valid = nand && !of_property_present(nand, "rg500l,med-peer") &&
		!of_property_present(nand, "rg500l,med-trial");
	of_node_put(nand);
	return valid;
#else
	return !strcmp(action, RG_MED_TRIAL_ACTION) &&
	       !of_property_present(of_chosen, "rg500l,med-resident") &&
	       of_find_property(of_chosen, "rg500l,med-trial", &len) && !len;
#endif
}

/* The OF contract beyond what rg_med_box_resources() already checks:
 * the two mailboxes this trial owns, their GIC tuples, their reg tuples
 * against the live reg/reg-names, and the live pin geometry for every
 * pin this driver dispatches. Pure checks live in rg500l_med_boot.h. */
static bool rg_med_trial_resources(struct platform_device *pdev, struct rg_med_trial *t)
{
	static const struct {
		int index, spi;
		const char *name;
	} irq[] = {
		{ 1, RG_MED_MBOX1_IRQ, "mbox1" },
		{ 3, RG_MED_MBOX3_IRQ, "mbox3" },
	};
	void __iomem **slot[RG_MED_BOOT_REG_COUNT];
	struct device_node *node = pdev->dev.of_node;
	struct of_phandle_args spec;
	struct {
		const char *names[RG_MED_TABLE_MAX];
		__u32 cells[4 * RG_MED_TABLE_MAX];
		__u32 tx[RG_MED_TABLE_MAX], rx[RG_MED_TABLE_MAX];
	} *scratch;
	int tx_count, rx_count, name_count, cell_count, i, got[ARRAY_SIZE(irq)];
	bool ok;

	slot[0] = NULL; /* Validate the SRAM resource without mapping firmware memory. */
	slot[1] = &t->mbox1; slot[2] = &t->mbox1_set; slot[3] = &t->mbox1_clr;
	slot[4] = &t->mbox3; slot[5] = &t->mbox3_set; slot[6] = &t->mbox3_clr;

	if (!node || !of_device_is_available(node) || !of_device_is_compatible(node, "mediatek,medmcu"))
		return false;
	if (of_property_match_string(node, "interrupt-names", "mbox1") != 1 ||
	    of_property_match_string(node, "interrupt-names", "mbox3") != 3)
		return false;
	for (i = 0; i < ARRAY_SIZE(irq); i++) {
		if (of_irq_parse_one(node, irq[i].index, &spec))
			return false;
		ok = of_device_is_compatible(spec.np, "arm,gic-v3") && spec.args_count == 3 &&
		     !spec.args[0] && spec.args[1] == irq[i].spi &&
		     spec.args[2] == IRQ_TYPE_LEVEL_HIGH;
		of_node_put(spec.np);
		got[i] = platform_get_irq_byname(pdev, irq[i].name);
		if (!ok || got[i] <= 0)
			return false;
	}
	t->irq1 = got[0];
	t->irq3 = got[1];
	scratch = kzalloc(sizeof(*scratch), GFP_KERNEL);
	if (!scratch)
		return false;
	ok = false;
	/* reg / reg-names exactly as the DT declares them (2/2 cells). */
	name_count = of_property_count_strings(node, "reg-names");
	cell_count = of_property_count_u32_elems(node, "reg");
	if (name_count <= 0 || name_count > RG_MED_TABLE_MAX || cell_count != 4 * name_count ||
	    of_property_read_string_array(node, "reg-names", scratch->names, name_count) != name_count ||
	    of_property_read_u32_array(node, "reg", scratch->cells, cell_count) ||
	    !rg_med_boot_regs_valid(scratch->names, name_count, scratch->cells, cell_count,
				    rg_med_boot_regs, RG_MED_BOOT_REG_COUNT))
		goto out;
	for (i = 0; i < RG_MED_BOOT_REG_COUNT; i++) {
		struct resource *res = platform_get_resource_byname(pdev, IORESOURCE_MEM,
								   rg_med_boot_regs[i].name);

		/* The platform resource must agree with the DT tuple. */
		if (!res || res->start != rg_med_boot_regs[i].base ||
		    resource_size(res) != rg_med_boot_regs[i].size)
			goto out;
		if (!slot[i])
			continue;
		*slot[i] = devm_ioremap(&pdev->dev, res->start, resource_size(res));
		if (!*slot[i])
			goto out;
	}
	/* Pin geometry: read both tables and validate every pin this driver
	 * dispatches against the verified stock allocation. */
	tx_count = of_property_count_u32_elems(node, "send_table");
	rx_count = of_property_count_u32_elems(node, "recv_table");
	if (tx_count <= 0 || rx_count <= 0 || tx_count > RG_MED_TABLE_MAX || rx_count > RG_MED_TABLE_MAX)
		goto out;
	if (of_property_read_u32_array(node, "send_table", scratch->tx, tx_count) ||
	    of_property_read_u32_array(node, "recv_table", scratch->rx, rx_count))
		goto out;
	ok = rg_med_boot_pins_valid(scratch->tx, tx_count, scratch->rx, rx_count);
out:
	kfree(scratch);
	return ok;
}

static int rg_med_trial_probe(struct platform_device *pdev)
{
	struct rg_med_boot_smc resv, release;
	struct arm_smccc_res res;
	struct device *dev = &pdev->dev;
	const char *core;
	struct rg_med_layout layout = {};
	struct rg_med_trial *t;
	int rc;

#ifdef CONFIG_RG500L_MED_RESIDENT
	/* Only the synchronous admission syscall may start this device. */
	if (!is_global_init(current))
		return -EPERM;
#endif
	if (trial)
		return -EBUSY;
	if (!rg_med_trial_chosen() ||
	    of_property_read_string(dev->of_node, "core_0", &core) || strcmp(core, "enable"))
		return dev_err_probe(dev, -ENODEV, "invalid MED boot selectors or core\n");

	/* mdma_init uses the MED platform device for 32-bit RX descriptors.
	 * Keep its OF DMA configuration, including any bus limits or IOMMU. */
	rc = dma_set_mask(dev, DMA_BIT_MASK(32));
	if (rc)
		return rc;

	t = devm_kzalloc(dev, sizeof(*t), GFP_KERNEL);
	if (!t)
		return -ENOMEM;
	t->dev = dev;
	spin_lock_init(&t->state_lock);
	INIT_WORK(&t->logger_work, rg_med_logger_register);
	INIT_WORK(&t->wake_work, rg_med_logger_drain);
	INIT_DELAYED_WORK(&t->ready_work, rg_med_ready_timeout);
	INIT_WORK(&t->fault_work, rg_med_fault_work);
	t->fault_nb.notifier_call = rg_med_fault_notify;
	t->state = RG_MED_BOOT_IDLE;
	strscpy(t->fault_reason, "none", sizeof(t->fault_reason));
	platform_set_drvdata(pdev, t);
	trial = t;

	/* Group creation can fail. Finish it before the driver publishes its
	 * permanent mailbox owner, so driver-core unwind cannot drop live DMA. */
	rc = devm_device_add_group(dev, &rg_med_trial_group);
	if (rc)
		goto fail;
	dev_info(dev, RG_MED_MARKER "\n");

	if (!rg_med_trial_resources(pdev, t)) {
		rc = -EINVAL;
		dev_err(dev, "OF contract for medmcu@15f00000 not validated\n");
		goto fail;
	}

	/* Exclusive FE lease. Fails if the network owner already took it. */
	rc = rg_med_fe_acquire(dev, &t->fe);
	if (rc == -EPROBE_DEFER)
		goto fail;
	if (rc) {
		dev_err(dev, "FE lease unavailable (%d)\n", rc);
		goto fail;
	}
	t->fe_acquired = true;
	if (IS_ERR_OR_NULL(t->fe.base) || !t->fe.lock || t->fe.consumer != dev) {
		rc = -EINVAL;
		dev_err(dev, "FE lease incomplete\n");
		goto fail;
	}

	/* LK queue reservation. rg_med_read_layout validates the descriptor
	 * and the reserved-memory child; the mapping is ours for the boot. */
	if (!rg_med_read_layout(&layout)) {
		rc = -EINVAL;
		dev_err(dev, "LK queue descriptor not validated\n");
		goto fail;
	}
	t->queue_phys = layout.block[0].base;
	t->queue = ioremap_wc(t->queue_phys, RG_MED_SIZE);
	if (!t->queue) {
		rc = -ENOMEM;
		goto fail;
	}
	/* Stock medmcu_init clears the reservation before logger setup. */
	memset_io(t->queue, 0, RG_MED_SIZE);
	rg_med_boot_logger_header((void __force *)t->queue);
	dma_wmb();

	/* rg_med_register_mbox installs tx/prepare/retire itself and requires
	 * them NULL on entry. */
	t->box.owner.layout = layout;
	t->box.owner.mapping = t->queue;
	t->box.owner.mapped = RG_MED_SIZE;
	t->box.owner.restart = rg_med_restart;
	t->box.owner.stopped = rg_med_stopped;
	t->box.claim_idle = rg_med_claim_idle;
	t->box.grant_fe = rg_med_grant_fe;
	/* Serialize FE programming with the lease owner's register lock. */
	t->box.fe_lock = t->fe.lock;
	t->box.dma_dev = dev;
	t->box.base = devm_ioremap_resource(dev, platform_get_resource_byname(pdev, IORESOURCE_MEM, "mbox2_base"));
	t->box.set = devm_ioremap_resource(dev, platform_get_resource_byname(pdev, IORESOURCE_MEM, "mbox2_set"));
	t->box.clr = devm_ioremap_resource(dev, platform_get_resource_byname(pdev, IORESOURCE_MEM, "mbox2_clr"));
	t->box.fe = t->fe.base;
	t->box.irq = platform_get_irq_byname(pdev, "mbox2");
	if (IS_ERR_OR_NULL(t->box.base) || IS_ERR_OR_NULL(t->box.set) || IS_ERR_OR_NULL(t->box.clr) ||
	    IS_ERR_OR_NULL(t->box.fe) || t->box.irq <= 0) {
		rc = -EINVAL;
		dev_err(dev, "MBOX2 / FE resources missing\n");
		goto fail_queue;
	}

	/* Everything below can fail cleanly before the transport is bound. */
	rc = request_irq(t->irq1, rg_med_mbox1_irq, IRQF_NO_AUTOEN | IRQF_NO_THREAD, "rg-med-mbox1", t);
	if (rc)
		goto fail_queue;
	rc = request_irq(t->irq3, rg_med_mbox3_irq, IRQF_NO_AUTOEN | IRQF_NO_THREAD, "rg-med-mbox3", t);
	if (rc)
		goto fail_irq1;
	if (readl(t->mbox1_set) || readl(t->mbox1_clr) || readl(t->mbox3_set) || readl(t->mbox3_clr)) {
		rc = -EBUSY;
		dev_err(dev, "mailbox not drained before first start\n");
		goto fail_irqs;
	}

	/* Bind the DPMAIF transport before the core is released so the
	 * fresh ready IPI lands on a bound owner. From here on the owner
	 * identity is published to DPMAIF: the device stays bound for the
	 * board lifetime and later faults are recorded, never unrolled. */
	rc = rg_med_register_mbox(pdev, &t->box);
	if (rc) {
		dev_err(dev, "MBOX2 transport registration failed (%d)\n", rc);
		goto fail_irqs;
	}
	t->bound = true;
	scp_A_register_notify(&t->fault_nb);

	rg_med_set_state(t, RG_MED_BOOT_BOUND);
	enable_irq(t->irq1);
	enable_irq(t->irq3);

	/* Refuse system sleep before anything is released: the notifier must
	 * be live while remote DMA can run. Registration cannot fail for a
	 * bound device, but a failure here must not release core 0. */
	t->pm_nb.notifier_call = rg_med_pm_notify;
	rc = register_pm_notifier(&t->pm_nb);
	if (rc) {
		rg_med_fault(t, "PM notifier registration failed");
		return 0;
	}
	t->pm_registered = true;

	/* Stock establishes FDMA and MDMA before reset_scp releases RV33.
	 * Later AP queue activation must not reseed these live descriptors. */
	rc = rg_med_activate(&t->box);
	if (rc) {
		rg_med_fault(t, "FE activation before MCU release failed");
		return 0;
	}
	dev_info(dev, "FE initialized before MED core release\n");

	/* Publish the reservation and release core 0 exactly as the stock
	 * reset_scp(0): op 8 (desc base, byte count), then op 2 with the
	 * kernel time. Stock inspects neither result; the ready IPI is the
	 * only startup confirmation. Arm its handler after the reservation
	 * SMC and immediately before release so an earlier IPI is rejected.
	 * Past this point the device is bound for the board lifetime: a
	 * latched fault is recorded, never returned as a probe error. */
	if (rg_med_get_state(t) != RG_MED_BOOT_BOUND)
		return 0;
	rg_med_boot_smc_resv(&resv, t->queue_phys);
	arm_smccc_1_1_smc(resv.func, resv.op, resv.x2, resv.x3, 0, 0, 0, 0, &res);
	if (rg_med_set_state(t, RG_MED_BOOT_RELEASED) != RG_MED_BOOT_RELEASED) {
		dev_err(dev, "fault before release; core 0 left in reset\n");
		return 0;
	}
	rg_med_boot_smc_release(&release, ktime_get_ns());
	arm_smccc_1_1_smc(release.func, release.op, release.x2, release.x3, 0, 0, 0, 0, &res);
	schedule_delayed_work(&t->ready_work, msecs_to_jiffies(RG_MED_READY_TIMEOUT_MS));
	dev_info(dev, "published queue %pa (%u bytes) and released MED core 0\n",
		 &t->queue_phys, RG_MED_SIZE);
	return 0;

fail_irqs:
	free_irq(t->irq3, t);
fail_irq1:
	free_irq(t->irq1, t);
fail_queue:
	iounmap(t->queue);
	t->queue = NULL;
fail:
	if (t->pm_registered)
		unregister_pm_notifier(&t->pm_nb);
	/* Not yet bound: nothing was published. Undo the unpublished FE
	 * lease so the network owner or a later probe can take it. */
	if (t->fe_acquired && rg_med_fe_release_unpublished(&t->fe))
		dev_err(dev, "unpublished FE lease could not be released\n");
	dev_err_probe(dev, rc, "MED provider not bound\n");
	trial = NULL;
	return rc;
}

static const struct of_device_id rg_med_trial_of_match[] = {
	{ .compatible = "mediatek,medmcu" },
	{ }
};
MODULE_DEVICE_TABLE(of, rg_med_trial_of_match);

static struct platform_driver rg_med_trial_driver = {
	.probe = rg_med_trial_probe,
#ifdef CONFIG_RG500L_MED_RESIDENT
	.prevent_deferred_probe = true,
#endif
	.driver = {
		.name = RG_MED_DRIVER_NAME,
		.of_match_table = rg_med_trial_of_match,
		.suppress_bind_attrs = true,
#ifdef CONFIG_RG500L_MED_RESIDENT
		.probe_type = PROBE_FORCE_SYNCHRONOUS,
#endif
	},
};

#ifdef CONFIG_RG500L_MED_RESIDENT
static int rg_med_start_result(struct rg_med_trial *t)
{
	enum rg_med_boot_state state = rg_med_get_state(t);

	if (state == RG_MED_BOOT_FAULT || READ_ONCE(t->box.failed))
		return -EIO;
	return state == RG_MED_BOOT_READY || state == RG_MED_BOOT_LOGGER_DONE;
}
#endif

#if defined(CONFIG_RG500L_MED_RESIDENT) || defined(CONFIG_RG500L_MED_PEER)
/* Embedded PID 1 admits the transport after validating the live boot media. */
static ssize_t rg_med_start_store(struct kobject *kobj,
		struct kobj_attribute *attr, const char *buf, size_t count)
{
	static bool requested;
	int ret;

	if (!is_global_init(current) || count != 1 || buf[0] != '1' || !rg_med_trial_chosen())
		return -EPERM;
#ifdef CONFIG_RG500L_MED_PEER
	if (READ_ONCE(panic_timeout) || !rg_med_peer_watchdog_stopped())
		return -EPERM;
#endif
	if (xchg(&requested, true))
		return -EBUSY;
	ret = platform_driver_register(&rg_med_trial_driver);
	if (ret)
		return ret;
#ifdef CONFIG_RG500L_MED_RESIDENT
	/* Registration can succeed even when the device failed to bind. */
	if (!trial || !trial->bound)
		return -ENODEV;
	if (!wait_event_timeout(resident_start_wait, (ret = rg_med_start_result(trial)),
				msecs_to_jiffies(RG_MED_READY_TIMEOUT_MS))) {
		rg_med_fault(trial, "no ready IPI after release");
		return -ETIMEDOUT;
	}
	if (ret < 0)
		return ret;
#endif
	return count;
}
#ifdef CONFIG_RG500L_MED_RESIDENT
static struct kobj_attribute med_start = __ATTR(rg500l_med_start, 0200, NULL, rg_med_start_store);
#else
static struct kobj_attribute med_start = __ATTR(rg500l_med_peer_start, 0200, NULL, rg_med_start_store);
#endif

static int __init rg_med_start_init(void)
{
	if (!rg_med_trial_chosen())
		return -ENODEV;
	return sysfs_create_file(kernel_kobj, &med_start.attr);
}
device_initcall(rg_med_start_init);
#else
builtin_platform_driver(rg_med_trial_driver);
#endif

MODULE_AUTHOR("RG500L");
MODULE_DESCRIPTION(RG_MED_MARKER);
MODULE_LICENSE("GPL");
