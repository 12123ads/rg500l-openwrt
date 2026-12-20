/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_MED_STOP_H
#define RG500L_MED_STOP_H

#include <linux/completion.h>
#include <linux/spinlock.h>
#include <linux/workqueue.h>

/* One controller. Lifetime must cover queued work AND late notifications.
 * The transport has no transaction ID. A timeout poisons this instance:
 * no retry, reuse or reset of shared queues until a fresh boot. */
struct rg_med_stop {
	struct work_struct work;
	struct completion done;
	spinlock_t lock;
	int (*notify)(void);
	enum { MED_IDLE, MED_QUEUED, MED_WAITING, MED_FAILED } state;
	int error;
	bool returned, acked;
};

static inline void rg_med_signal(struct rg_med_stop *s, bool ack, int rc)
{
	unsigned long flags;

	spin_lock_irqsave(&s->lock, flags);
	if (s->state == MED_WAITING) {
		if (ack)
			s->acked = true;
		else {
			s->returned = true;
			s->error = rc > 0 ? -EIO : rc;
		}
		if (s->returned && (s->acked || s->error))
			complete(&s->done);
	}
	spin_unlock_irqrestore(&s->lock, flags);
}

static inline void rg_med_dispatch(struct work_struct *work)
{
	struct rg_med_stop *s = container_of(work, struct rg_med_stop, work);
	unsigned long flags;

	spin_lock_irqsave(&s->lock, flags);
	if (s->state != MED_QUEUED) {
		spin_unlock_irqrestore(&s->lock, flags);
		return;
	}
	s->state = MED_WAITING;
	spin_unlock_irqrestore(&s->lock, flags);
	/* The blocking notifier can deliver the ACK synchronously. Do not
	 * touch shared rings until the notifier itself has returned too. */
	rg_med_signal(s, false, s->notify());
}

static inline void rg_med_stop_init(struct rg_med_stop *s, int (*notify)(void))
{
	spin_lock_init(&s->lock);
	init_completion(&s->done);
	INIT_WORK(&s->work, rg_med_dispatch);
	s->state = MED_IDLE;
	s->notify = notify;
}

static inline int rg_med_quiesce(struct rg_med_stop *s, unsigned long timeout)
{
	unsigned long flags;
	int rc = 0;

	spin_lock_irqsave(&s->lock, flags);
	if (s->state != MED_IDLE) {
		rc = s->state == MED_FAILED ? -EIO : -EBUSY;
		goto out;
	}
	reinit_completion(&s->done);
	s->error = 0;
	s->acked = false;
	s->returned = false;
	s->state = MED_QUEUED;
	spin_unlock_irqrestore(&s->lock, flags);
	if (!schedule_work(&s->work))
		rc = -EBUSY;
	else if (!wait_for_completion_timeout(&s->done, timeout))
		rc = -ETIMEDOUT;
	spin_lock_irqsave(&s->lock, flags);
	if (!rc)
		rc = s->error;
	s->state = rc ? MED_FAILED : MED_IDLE;
out:
	spin_unlock_irqrestore(&s->lock, flags);
	return rc;
}
#endif
