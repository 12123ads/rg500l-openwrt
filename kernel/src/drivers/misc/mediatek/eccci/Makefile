#
# Copyright (C) 2016 MediaTek Inc.
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License version 2 as
# published by the Free Software Foundation.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
# See http://www.gnu.org/licenses/gpl-2.0.html for more details.
#

# RG500L builds the MT6890 modem stack directly into the kernel.
ifeq ($(CONFIG_MTK_ECCCI_DRIVER),y)
ccflags-y += -I$(srctree)/drivers/misc/mediatek/eccci/
ccflags-y += -I$(srctree)/drivers/misc/mediatek/eccci/inc/
ccflags-y += -I$(srctree)/drivers/misc/mediatek/eccci/$(CONFIG_MTK_ECCCI_PLATFORM)
ccflags-y += -I$(srctree)/drivers/misc/mediatek/ccmni/
ccflags-y += -I$(srctree)/drivers/misc/mediatek/include/

obj-y += ccci_all.o
ccci_all-y := ccci_core.o ccci_bm.o ccci_modem.o ccci_rtc.o modem_sys1.o ccci_md_clk.o
ccci_all-$(CONFIG_MEDIATEK_MT6577_AUXADC) += ccci_auxadc.o
obj-y += fsm/ hif/ port/ udc/ $(CONFIG_MTK_ECCCI_PLATFORM)/
endif
