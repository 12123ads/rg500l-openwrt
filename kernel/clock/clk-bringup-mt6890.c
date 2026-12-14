// SPDX-License-Identifier: GPL-2.0
/*
 * "mediatek,clk-bring-up": enable the clocks listed in the node and keep them on for the kernel's lifetime.
 *
 * The vendor MT6890 kernel has such a node (infra_ao bus clocks 133M/66M MCLK, peri bus, CLDMA, DPMAIF, debugsys,
 * AES) so that they are on whatever the bootloader left; mainline has no generic equivalent. clk_ignore_unused only
 * keeps clocks from being switched off, it does not switch them on.
 */
#include <linux/clk.h>
#include <linux/mod_devicetable.h>
#include <linux/platform_device.h>

static int mtk_clk_bringup_probe(struct platform_device *pdev)
{
	struct clk_bulk_data *clks;
	int ret;

	ret = devm_clk_bulk_get_all_enabled(&pdev->dev, &clks);
	if (ret < 0)
		return dev_err_probe(&pdev->dev, ret, "enabling bring-up clocks\n");

	dev_info(&pdev->dev, "%d bring-up clocks enabled\n", ret);
	return 0;
}

static const struct of_device_id mtk_clk_bringup_of_match[] = {
	{ .compatible = "mediatek,clk-bring-up" },
	{ }
};

static struct platform_driver mtk_clk_bringup_driver = {
	.probe = mtk_clk_bringup_probe,
	.driver = {
		.name = "mtk-clk-bringup",
		.of_match_table = mtk_clk_bringup_of_match,
		.suppress_bind_attrs = true,
	},
};
builtin_platform_driver(mtk_clk_bringup_driver);
