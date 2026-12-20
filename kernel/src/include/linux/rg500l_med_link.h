/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_MED_LINK_H
#define RG500L_MED_LINK_H

#include <linux/err.h>
#include <linux/spinlock.h>
#include "rg500l_med_of.h"

/* A single, boot-lifetime owner must supply the mapping, not a physical
 * address cast to a pointer. Only that owner can prove firmware readiness,
 * exclusion from other DMA users, and a drained mailbox between attempts.
 * tx() must copy the payload before returning, and never sleep indefinitely.
 * No platform owner is installed on the normal RG500L kernel. */
struct rg_med_owner {
	struct rg_med_layout layout;
	void *mapping;
	size_t mapped;
	int (*prepare)(void);
	int (*tx)(const struct rg_med_pin *pin, const u32 *payload);
	bool (*stopped)(void);
	void (*retire)(void);
};

struct rg_med_link {
	const struct rg_med_owner *owner; /* identity for inbound messages */
	struct rg_med_owner resources; /* immutable queue addresses and callbacks */
	void (*rx)(void);
	void (*ack)(void);
	spinlock_t lock;
	bool rx_pending, remote_ready;
	enum { RG_MED_IDLE, RG_MED_PREPARING, RG_MED_ARMED, RG_MED_STARTING, RG_MED_UP,
	       RG_MED_FROZEN, RG_MED_DRAIN,
	       RG_MED_REPLY, RG_MED_FAULT } state;
};

/* Registration and prepare run under DPMAIF's lifecycle mutex. The IRQ
 * callbacks take only the spinlock, including synchronous responses. */
static inline int rg_med_bind(struct rg_med_link *link, const struct rg_med_owner *owner,
			      void (*rx)(void), void (*ack)(void))
{
	struct rg_med_layout expected;

	if (link->owner)
		return -EBUSY;
	if (!owner || !owner->prepare || !owner->tx || !owner->stopped ||
	    !rx || !ack || IS_ERR_OR_NULL(owner->mapping) ||
	    !IS_ALIGNED((unsigned long)owner->mapping, 4) || owner->mapped != RG_MED_SIZE ||
	    !rg_med_read_layout(&expected) || memcmp(&expected, &owner->layout, sizeof(expected)))
		return -EINVAL;
	spin_lock_init(&link->lock);
	link->resources = *owner;
	link->rx = rx;
	link->ack = ack;
	link->state = RG_MED_IDLE;
	link->remote_ready = false;
	smp_store_release(&link->owner, owner);
	return 0;
}

/* The original registers the same ready handler for IPIs 9 and 29.
 * Only the permanent firmware owner may forward a fresh event. This is
 * distinct from IPI 11, which transfers the queue layout in the other
 * direction. Do not cache a readiness indication across a stop. */
static inline int rg_med_announce(struct rg_med_link *link, const struct rg_med_owner *owner,
				  unsigned int box, unsigned int id, const u32 *data,
				  unsigned int words)
{
	unsigned long flags;
	int rc = 0;

	if (!owner || smp_load_acquire(&link->owner) != owner)
		return -ENODEV;
	if (!((box == 1 && id == RG_MED_FW_A) || (box == 3 && id == RG_MED_FW_B)) ||
	    !data || words != 1 || data[0] != RG_MED_SRAM)
		return -EINVAL;
	spin_lock_irqsave(&link->lock, flags);
	if (link->state != RG_MED_IDLE || link->remote_ready)
		rc = -EALREADY;
	else
		link->remote_ready = true;
	spin_unlock_irqrestore(&link->lock, flags);
	return rc;
}

static inline bool rg_med_unchanged(const struct rg_med_link *link)
{
	const struct rg_med_owner *in = link->owner, *saved = &link->resources;

	return in->mapping == saved->mapping && in->mapped == saved->mapped &&
	       in->retire == saved->retire && in->tx == saved->tx &&
	       in->prepare == saved->prepare && in->stopped == saved->stopped &&
	       !memcmp(&in->layout, &saved->layout, sizeof(in->layout));
}

static inline int rg_med_arm(struct rg_med_link *link)
{
	const struct rg_med_owner *owner = link->owner;
	struct rg_med_layout expected;
	unsigned long flags;
	int rc;

	if (!owner)
		return -ENODEV;
	if (!rg_med_read_layout(&expected) ||
	    memcmp(&expected, &link->resources.layout, sizeof(expected)))
		return -EINVAL;
	spin_lock_irqsave(&link->lock, flags);
	if (link->state != RG_MED_IDLE || !link->remote_ready) {
		rc = link->state == RG_MED_IDLE ? -EAGAIN : -EBUSY;
		spin_unlock_irqrestore(&link->lock, flags);
		return rc;
	}
	link->remote_ready = false;
	link->state = RG_MED_PREPARING;
	spin_unlock_irqrestore(&link->lock, flags);
	rc = rg_med_unchanged(link) ? link->resources.prepare() : -EINVAL;
	spin_lock_irqsave(&link->lock, flags);
	if (link->state != RG_MED_PREPARING || !rg_med_unchanged(link)) {
		link->state = RG_MED_FAULT;
		rc = -EIO;
	} else if (rc) {
		/* Nothing was handed off. Retry only on a fresh notification. */
		link->state = RG_MED_IDLE;
		if (rc > 0)
			rc = -EIO;
	} else {
		link->state = RG_MED_ARMED;
	}
	spin_unlock_irqrestore(&link->lock, flags);
	return rc;
}

/* Suppress new AP traffic before draining local queues. A stop reply
 * cannot count until the actual STOP request has been issued. */
static inline int rg_med_freeze(struct rg_med_link *link)
{
	unsigned long flags;
	int rc = 0;

	spin_lock_irqsave(&link->lock, flags);
	if (link->state == RG_MED_UP)
		link->state = RG_MED_FROZEN;
	else if (link->state != RG_MED_FROZEN)
		rc = -EIO;
	spin_unlock_irqrestore(&link->lock, flags);
	return rc;
}

static inline int rg_med_send(struct rg_med_link *link, bool stop)
{
	unsigned long flags;
	const u32 request = 0;
	int rc;

	spin_lock_irqsave(&link->lock, flags);
	if (link->state != (stop ? RG_MED_FROZEN : RG_MED_ARMED)) {
		spin_unlock_irqrestore(&link->lock, flags);
		return -EPROTO;
	}
	link->rx_pending = false;
	link->state = stop ? RG_MED_DRAIN : RG_MED_STARTING;
	spin_unlock_irqrestore(&link->lock, flags);
	dma_wmb();
	rc = stop ? link->resources.tx(&rg_med_stop_pin, &request) :
		    link->resources.tx(&rg_med_ready_pin, link->resources.layout.ready);
	spin_lock_irqsave(&link->lock, flags);
	if (rc || link->state == RG_MED_FAULT) {
		link->state = RG_MED_FAULT;
		if (rc >= 0)
			rc = -EIO;
	} else if (!stop) {
		link->state = RG_MED_UP;
		if (link->rx_pending)
			link->rx();
	}
	link->rx_pending = false;
	spin_unlock_irqrestore(&link->lock, flags);
	return rc;
}

/* The provider dispatches an already acknowledged mailbox interrupt.
 * A raw reply is NOT authority to free buffers: 5/5, for example, takes
 * a separate reset path on the reference firmware. */
static inline int rg_med_receive(struct rg_med_link *link, const struct rg_med_owner *owner,
				 unsigned int box, unsigned int bit, const u32 *data,
				 unsigned int words)
{
	unsigned long flags;
	int rc = -EPROTO;

	if (!owner || smp_load_acquire(&link->owner) != owner || box != RG_MED_MBOX ||
	    !data || words != 2)
		return -EINVAL;
	spin_lock_irqsave(&link->lock, flags);
	dma_rmb();
	if (bit == rg_med_rx_pin.bit && link->state == RG_MED_STARTING) {
		/* READY can race a synchronous RX. Poll the ring once after
		 * success. A failed handover must not schedule the RX tasklet. */
		link->rx_pending = true;
		rc = 0;
	} else if (bit == rg_med_rx_pin.bit && link->state == RG_MED_UP) {
		link->rx();
		rc = 0;
	} else if (bit == rg_med_reply_pin.bit && link->state == RG_MED_DRAIN) {
		if (data[0] == 5 && data[1] == 5) {
			link->state = RG_MED_FAULT;
			rc = -EIO;
		} else {
			link->state = RG_MED_REPLY;
			link->ack();
			rc = 0;
		}
	}
	spin_unlock_irqrestore(&link->lock, flags);
	return rc;
}

/* Called after both the transport and its ACK handler have returned.
 * A timeout poisons the owner permanently, including late interrupts. */
static inline int rg_med_finish(struct rg_med_link *link, int rc)
{
	unsigned long flags;

	if (!rc && (!rg_med_unchanged(link) || !link->resources.stopped()))
		rc = -EBUSY;
	spin_lock_irqsave(&link->lock, flags);
	if (!rc && link->state != RG_MED_REPLY)
		rc = -EIO;
	link->state = rc ? RG_MED_FAULT : RG_MED_IDLE;
	spin_unlock_irqrestore(&link->lock, flags);
	if (!rc && link->resources.retire)
		link->resources.retire();
	return rc;
}

struct notifier_block;
void scp_A_register_notify(struct notifier_block *nb);
int rg_med_watchdog(const struct rg_med_owner *owner);
int rg_med_register_owner(const struct rg_med_owner *owner);
int rg_med_firmware_ready(const struct rg_med_owner *owner, unsigned int box, unsigned int id,
			  const u32 *data, unsigned int words);
int rg_med_irq(const struct rg_med_owner *owner, unsigned int box, unsigned int bit,
	       const u32 *data, unsigned int words);
#endif
