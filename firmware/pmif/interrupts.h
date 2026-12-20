/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG_PMIF_INTERRUPTS_H
#define RG_PMIF_INTERRUPTS_H

#include <linux/interrupt.h>
#include <linux/irqdomain.h>
#include <linux/of_irq.h>

/* Resolve only existing mappings. platform_get_irq() would create a mapping
 * and may program the interrupt type. Do not acknowledge or enable events. */
struct rg_line {
	unsigned int wire, linux_irq;
	bool domain, action;
};

static int rg_irq_route(struct device_node *bus, bool main, unsigned int index,
			const char *pin_controller, struct rg_line *line)
{
	struct of_phandle_args spec;
	struct irq_domain *domain;
	unsigned int wire = index ? 216 : (main ? 220 : 221);
	const char *name = index ? "rcs_irq" : "pmif_irq";
	int ret;

	if (index >= (main ? 2 : 1) ||
	    of_property_match_string(bus, "interrupt-names", name) != (int)index)
		return -EINVAL;
	ret = of_irq_parse_one(bus, index, &spec);
	if (ret)
		return ret;
	ret = -EINVAL;
	if (index) {
		if (!of_device_is_compatible(spec.np, pin_controller) ||
		    spec.args_count != 2 || spec.args[0] != wire ||
		    spec.args[1] != IRQ_TYPE_LEVEL_HIGH)
			goto out;
	} else if (!of_device_is_compatible(spec.np, "arm,gic-v3") ||
		   spec.args_count != 3 || spec.args[0] != 0 ||
		   spec.args[1] != wire || spec.args[2] != IRQ_TYPE_LEVEL_HIGH) {
		goto out;
	}

	/* GIC SPI numbers exclude the 32 private interrupts. MTK EINT
	 * uses a linear domain indexed directly by the EINT number. */
	domain = irq_find_host(spec.np);
	line->wire = wire;
	line->domain = !!domain;
	line->linux_irq = domain ? irq_find_mapping(domain, wire + (index ? 0 : 32)) : 0;
	line->action = line->linux_irq && irq_has_action(line->linux_irq);
	ret = 0;
out:
	of_node_put(spec.np);
	return ret;
}

static int rg_irq_layout(struct device_node *node, bool main, const char *pin_controller,
			 struct rg_line lines[2])
{
	unsigned int i, count = main ? 2 : 1;
	u32 enable[5];
	int ret;

	if (of_property_count_strings(node, "interrupt-names") != count ||
	    of_irq_count(node) != count ||
	    of_property_count_u32_elems(node, "irq_event_en") != ARRAY_SIZE(enable) ||
	    of_property_read_u32_array(node, "irq_event_en", enable, ARRAY_SIZE(enable)))
		return -EINVAL;
	for (i = 0; i < ARRAY_SIZE(enable); i++)
		if (enable[i] != (main && i == 1 ? 0x180000 : 0))
			return -EINVAL;
	for (i = 0; i < count; i++) {
		ret = rg_irq_route(node, main, i, pin_controller, lines + i);
		if (ret)
			return ret;
	}
	return 0;
}
#endif
