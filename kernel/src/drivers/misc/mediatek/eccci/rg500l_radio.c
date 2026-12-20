// SPDX-License-Identifier: GPL-2.0-only
/* Opt-in built-in CCCI client. The callback API has no unregister operation.
 * Never register a callback into unloadable memory or publish raw commands.
 */
#include <linux/init.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/thermal.h>
#include <linux/completion.h>
#include <linux/jiffies.h>
#include <mt-plat/mtk_ccci_common.h>
#include "rg500l_radio.h"

/* register_ccci_sys_call_back() reports success even on an occupied
 * channel. Check the callback it installed without replacing any owner. */
extern struct ccci_sys_cb_func_info ccci_sys_cb_table_100[MAX_MD_NUM][MAX_KERN_API];

static DEFINE_MUTEX(rg_rf_lock);
static DECLARE_COMPLETION(rg_rf_event);
static DEFINE_SPINLOCK(event_lock);
static bool pending;
static unsigned reply;
static bool timed_out;
static unsigned long rf_generation, last_poll;

static bool md_ready(void)
{
	return exec_ccci_kern_func_by_md_id(0, ID_GET_MD_STATE, NULL, 0) == MD_STATE_READY;
}

static int rg_reply(int md, int data)
{
	unsigned long flags;

	spin_lock_irqsave(&event_lock, flags);
	if (!md && pending) {
		pending = false;
		WRITE_ONCE(reply, data);
		complete(&rg_rf_event);
	}
	spin_unlock_irqrestore(&event_lock, flags);
	return 0;
}

static int rg_rf_get(struct thermal_zone_device *zone, int *mc)
{
	unsigned long generation;
	int err = -EAGAIN;

	if (!mutex_trylock(&rg_rf_lock))
		return -EBUSY;
	if (!md_ready())
		goto out;
	generation = ccci_get_md_boot_count(0);
	if (rf_generation != generation) {
		rf_generation = generation;
		timed_out = false;
		last_poll = 0;
	}
	/* There is no sequence number on this notification. A late answer
	 * following timeout cannot safely satisfy any subsequent request. */
	if (timed_out || (last_poll && time_before(jiffies, last_poll + HZ)))
		goto out;
	last_poll = jiffies;
	spin_lock_irq(&event_lock);
	reinit_completion(&rg_rf_event);
	pending = true;
	spin_unlock_irq(&event_lock);
	err = exec_ccci_kern_func_by_md_id(0, MD_RF_MAX_TEMPERATURE_SUB6, NULL, 0);
	if (err) {
		err = -EIO;
	} else if (!wait_for_completion_timeout(&rg_rf_event, msecs_to_jiffies(200))) {
		timed_out = true;
		err = -ETIMEDOUT;
	} else if (!md_ready() || generation != ccci_get_md_boot_count(0)) {
		err = -EAGAIN;
	} else {
		err = rg_rf_mc(READ_ONCE(reply), mc);
	}
	spin_lock_irq(&event_lock);
	pending = false;
	spin_unlock_irq(&event_lock);
out:
	mutex_unlock(&rg_rf_lock);
	return err;
}

static const struct thermal_zone_device_ops rf_ops = { .get_temp = rg_rf_get };

static const struct rg_endpoint {
	const char *path;
	const char *name;
	unsigned id, pa;
} ends[] = {
	{ "/mutt/mutt-pa1", "mutt-pa1", RG_MD5, 0 },
	{ "/mutt/mutt-pa2", "mutt-pa2", RG_MD4, 1 },
	{ "/tx-pwr/tx-pwr-pa1", "tx-pwr-pa1", RG_LTE_PA, 0 },
	{ "/tx-pwr/tx-pwr-pa2", "tx-pwr-pa2", RG_NR_PA, 1 },
};

static DEFINE_MUTEX(cool_lock);
static struct rg_requests requests;
static unsigned long cool_generation;

static void sync_generation(void)
{
	unsigned long generation = ccci_get_md_boot_count(0);

	if (generation != cool_generation) {
		memset(&requests, 0, sizeof(requests));
		cool_generation = generation;
	}
}

static int throttle(unsigned word)
{
	return exec_ccci_kern_func_by_md_id(0, ID_THROTTLING_CFG, (char *)&word, sizeof(word));
}

static int rg_max(struct thermal_cooling_device *cdev, unsigned long *state)
{
	const struct rg_endpoint *ep = cdev->devdata;

	*state = ep->id < RG_LTE_PA ? 6 : 3;
	return 0;
}

static int rg_current(struct thermal_cooling_device *cdev, unsigned long *state)
{
	const struct rg_endpoint *ep = cdev->devdata;

	mutex_lock(&cool_lock);
	sync_generation();
	*state = requests.level[ep->id];
	mutex_unlock(&cool_lock);
	return 0;
}

static int rg_set(struct thermal_cooling_device *cdev, unsigned long state)
{
	const struct rg_endpoint *ep = cdev->devdata;
	int err;

	mutex_lock(&cool_lock);
	sync_generation();
	err = md_ready() ? rg_request(&requests, ep->id, state, throttle) : -EAGAIN;
	if (err)
		pr_warn_ratelimited("rg500l: %s request %lu failed %d\n", ep->name, state, err);
	mutex_unlock(&cool_lock);
	return err;
}

static const struct thermal_cooling_device_ops cool_ops = {
	.get_max_state = rg_max,
	.get_cur_state = rg_current,
	.set_cur_state = rg_set,
};

static int __init rg_radio_init(void)
{
	struct thermal_zone_device *rf;
	struct thermal_cooling_device *cool[RG_COOLERS];
	struct device_node *node;
	unsigned int i;
	int err;

	if (!of_machine_is_compatible("cyber,rg500l-eu-aa") ||
	    !of_property_present(of_chosen, "rg500l,radio-thermal-lab") ||
	    of_property_present(of_chosen, "rg500l,action"))
		return -ENODEV;
	node = of_find_node_by_path("/md-rf-ic");
	if (!of_device_is_compatible(node, "mediatek,md-rf") || !of_device_is_available(node)) {
		of_node_put(node);
		return -ENODEV;
	}
	of_node_put(node);
	err = register_ccci_sys_call_back(0, MD_RF_MAX_TEMPERATURE_SUB6, rg_reply);
	if (err)
		return err;
	if (READ_ONCE(ccci_sys_cb_table_100[0][MD_RF_MAX_TEMPERATURE_SUB6 - 0x100].func) != rg_reply)
		return -EBUSY;
	rf = thermal_tripless_zone_device_register("md_rf", NULL, &rf_ops, NULL);
	if (IS_ERR(rf))
		return PTR_ERR(rf);
	for (i = 0; i < ARRAY_SIZE(ends); i++) {
		const struct rg_endpoint *ep = &ends[i];
		u32 id;

		node = of_find_node_by_path(ep->path);
		if (!node || !of_device_is_available(node) ||
		    of_property_read_u32(node, "id", &id) || id != ep->pa) {
			of_node_put(node);
			err = -EINVAL;
			goto undo;
		}
		cool[i] = thermal_of_cooling_device_register(node, ep->name, (void *)ep, &cool_ops);
		of_node_put(node);
		if (IS_ERR(cool[i])) {
			err = PTR_ERR(cool[i]);
			goto undo;
		}
	}
	return 0;
undo:
	while (i)
		thermal_cooling_device_unregister(cool[--i]);
	thermal_zone_device_unregister(rf);
	return err;
}
late_initcall(rg_radio_init);
