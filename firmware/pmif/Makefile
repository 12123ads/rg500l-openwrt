# SPDX-License-Identifier: GPL-2.0-only
ifeq ($(RG_BOARD_SENSOR_MODULE),1)
obj-m := rg500l-pmif.o rg500l-ntc.o
CFLAGS_rg500l-pmif.o += -DRG_ADC_DEMAND -DRG_BOARD_SENSORS
else ifeq ($(CONFIG_RG500L_THERMAL),y)
# Use the same per-slot policy as the signed kernel's NAND driver.
rg_action := $(shell awk '$$2 == "RG_ACTION" { print $$3 }' $(srctree)/drivers/mtd/nand/raw/rg500l-parts.h)
ccflags-y += -DRG_KERNEL_ACTION='$(rg_action)' -DRG_LVTS_V5
obj-y := rg500l-soc.o rg500l-freq.o rg500l-pmif.o rg500l-ntc.o
CFLAGS_rg500l-pmif.o += -DRG_ADC_DEMAND -DRG_BOARD_SENSORS -DRG_RELEASE_EPOCH=$(SOURCE_DATE_EPOCH)LL
else ifeq ($(RG_ADC_ONCE),1)
obj-m := rg500l-adc-once.o
rg500l-adc-once-y := rg500l-pmif.o
ccflags-y += -DRG_ADC_ONCE
else ifeq ($(RG_ADC_DEMAND),1)
obj-m := rg500l-adc-demand.o
rg500l-adc-demand-y := rg500l-pmif.o
ccflags-y += -DRG_ADC_DEMAND
else ifeq ($(RG_LVTS_V5),1)
obj-m := rg500l-lvts.o
ifeq ($(RG_THERMAL_PAIR),1)
obj-m += rg500l-freq.o
endif
rg500l-lvts-y := rg500l-soc.o
ccflags-y += -DRG_LVTS_V5
else
obj-m := rg500l-soc.o rg500l-pmif.o rg500l-idle.o rg500l-ntc.o rg500l-freq.o
endif
