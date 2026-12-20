// SPDX-License-Identifier: GPL-2.0-only
/* QEMU-only enumeration and modem RPC data test. Neither bus has I/O. */
#include <linux/module.h>
#include <linux/irq.h>
#include <linux/irq_sim.h>
#include <linux/completion.h>
#include <linux/of.h>
#include <linux/of_platform.h>
#include <linux/platform_device.h>
#include <linux/spmi.h>

#define CCCI_NORMAL_LOG(...) do {} while (0)
#define CCCI_ERROR_LOG(...) do {} while (0)
#define CCCI_INIT_LOG(...) do {} while (0)
#define CCCI_BOOTUP_LOG(...) do {} while (0)
void get_dtsi_eint_node(int md_id);
int get_eint_attr_DTSVal(int md_id, char *name, unsigned int name_len,
                         unsigned int type, char *result, unsigned int *len);
#include "rpc-test.h"
#include "interrupts.h"

static int bus_check(const char *path, unsigned int expected)
{
	struct device_node *np = of_find_node_by_path(path);
	struct platform_device *pdev;
	struct spmi_controller *bus;
	struct rg_line lines[2];
	bool main = expected != BIT(4);
	unsigned int devices = 0;
	int err;

	if (!np)
		return -ENOENT;
	pdev = of_find_device_by_node(np);
	of_node_put(np);
	if (!pdev)
		return -ENODEV;
	err = rg_irq_layout(pdev->dev.of_node, main, "rg500l,sim-eint", lines);
	if (err || !lines[0].domain || (main && lines[1].domain)) {
		err = -EINVAL;
		goto out;
	}
	bus = spmi_controller_alloc(&pdev->dev, 0);
	if (IS_ERR(bus)) {
		err = PTR_ERR(bus);
		goto out;
	}
	err = spmi_controller_add(bus);
	if (err)
		goto release;
	for_each_available_child_of_node_scoped(pdev->dev.of_node, child) {
		struct spmi_device *dev = spmi_find_device_by_of_node(child);

		if (!dev) {
			err = -ENODEV;
			break;
		}
		if (dev->ctrl != bus || dev->usid >= 16 || (devices & BIT(dev->usid)))
			err = -EINVAL;
		else
			devices |= BIT(dev->usid);
		spmi_device_put(dev);
	}
	if (devices != expected)
		err = -EINVAL;
	spmi_controller_remove(bus);
release:
	spmi_controller_put(bus);
out:
	put_device(&pdev->dev);
	return err;
}

/* Only in the disconnected virt guest, and only on explicit request. The
 * two SPI inputs use the guest GIC. IRQ_SIM is edge-only, so its line 216
 * tests routing and notification, not the physical high-level waveform. */
struct event {
	unsigned int irq;
	atomic_t count;
	struct completion delivered;
	bool requested;
};

static irqreturn_t event_handler(int irq, void *data)
{
	struct event *event = data;

	if (event->irq != irq)
		return IRQ_NONE;
	atomic_inc(&event->count);
	complete(&event->delivered);
	return IRQ_HANDLED;
}

static int check_events(void)
{
	struct device_node *m = of_find_node_by_path("/lab-m");
	struct device_node *p = of_find_node_by_path("/lab-p");
	struct device_node *pin = of_find_node_by_path("/pin-test");
	struct rg_line m0[2], p0[2], main[2], aux[2];
	struct event events[3] = {};
	struct irq_domain *domain;
	unsigned int i, j;
	int ret = -EINVAL;

	if (!m || !p || !pin || irq_find_host(pin) ||
	    rg_irq_layout(m, true, "rg500l,sim-eint", m0) ||
	    rg_irq_layout(p, false, "rg500l,sim-eint", p0) ||
	    m0[0].action || p0[0].action || m0[1].domain)
		goto out;
	domain = irq_domain_create_sim(of_fwnode_handle(pin), 217);
	if (IS_ERR_OR_NULL(domain))
		goto out;
	events[0].irq = irq_of_parse_and_map(m, 0);
	events[1].irq = irq_of_parse_and_map(p, 0);
	events[2].irq = irq_create_mapping(domain, 216);
	for (i = 0; i < ARRAY_SIZE(events); i++) {
		struct event *event = &events[i];

		if (!event->irq || irq_has_action(event->irq))
			goto cleanup;
		init_completion(&event->delivered);
		if (request_irq(event->irq, event_handler, IRQF_NO_THREAD |
				(i == 2 ? IRQF_TRIGGER_RISING : IRQF_TRIGGER_HIGH),
				"rg-virt-event", event))
			goto cleanup;
		event->requested = true;
	}
	if (rg_irq_layout(m, true, "rg500l,sim-eint", main) ||
	    rg_irq_layout(p, false, "rg500l,sim-eint", aux) ||
	    main[0].linux_irq != events[0].irq || aux[0].linux_irq != events[1].irq ||
	    main[1].linux_irq != events[2].irq ||
	    !main[0].action || !main[1].action || !aux[0].action)
		goto cleanup;
	for (i = 0; i < ARRAY_SIZE(events); i++) {
		if (irq_set_irqchip_state(events[i].irq, IRQCHIP_STATE_PENDING, true) ||
		    !wait_for_completion_timeout(&events[i].delivered, HZ))
			goto cleanup;
		for (j = 0; j < ARRAY_SIZE(events); j++)
			if (atomic_read(&events[j].count) != (j <= i))
				goto cleanup;
	}
	ret = 0;
cleanup:
	for (i = 0; i < ARRAY_SIZE(events); i++) {
		if (events[i].requested)
			free_irq(events[i].irq, &events[i]);
		if (events[i].irq && !(i == 0 && m0[0].linux_irq) && !(i == 1 && p0[0].linux_irq))
			irq_dispose_mapping(events[i].irq);
		if (atomic_read(&events[i].count) != 1)
			ret = -EINVAL;
	}
	irq_domain_remove_sim(domain);
	if (rg_irq_layout(m, true, "rg500l,sim-eint", main) ||
	    rg_irq_layout(p, false, "rg500l,sim-eint", aux) ||
	    main[0].action || main[1].domain || main[1].action || aux[0].action ||
	    main[0].linux_irq != m0[0].linux_irq || aux[0].linux_irq != p0[0].linux_irq)
		ret = -EINVAL;
	if (!ret)
		pr_notice("RG-IRQ-PASS SPI220=1 SPI221=1 EINT216=1 restored=1\n");
	else
		pr_err("RG-IRQ-FAIL counts=%d/%d/%d\n", atomic_read(&events[0].count),
		       atomic_read(&events[1].count), atomic_read(&events[2].count));
out:
	of_node_put(m);
	of_node_put(p);
	of_node_put(pin);
	return ret;
}

static int __init rg_sim_init(void)
{
	static const int values[2][7] = {{0, 100, 0, 0, 0, 0, 1}, {1, 100, 0, 0, 0, 0, 2}};
	unsigned int n, slot, attr;
	int result;

	if (!of_machine_is_compatible("linux,dummy-virt") ||
	    !of_property_present(of_chosen, "rg500l,spmi-test"))
		return -ENODEV;
	if (bus_check("/lab-m", BIT(4) | BIT(5)) || bus_check("/lab-p", BIT(4)))
		return -EINVAL;
	if (of_property_present(of_chosen, "rg500l,irq-delivery") && check_events())
		return -EINVAL;
	get_dtsi_eint_node(0);
	if (eint_node_prop.ExistFlag != 3)
		return -ENOENT;
	for (slot = 0; slot < 2; slot++) {
		char *name = md_eint_node[slot].node_name;

		for (attr = 0; attr < 7; attr++) {
			if (get_eint_attr_DTSVal(0, name, strlen(name), attr,
						 (char *)&result, &n) || n != sizeof(result) ||
			    result != values[slot][attr])
				return -EINVAL;
		}
		if (!get_eint_attr_DTSVal(0, name, 7, 0, (char *)&result, &n))
			return -EINVAL;
	}
	pr_notice("RG-SPMI-PASS main=4,5 secondary=4 SPI=220,221 EINT=216 SIM1=0,100,1 SIM2=1,100,2\n");
	return 0;
}
module_init(rg_sim_init);
MODULE_INFO(description, "QEMU-only SPMI enumeration and SIM metadata test");
MODULE_LICENSE("GPL");
