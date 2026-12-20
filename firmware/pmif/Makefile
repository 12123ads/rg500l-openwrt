# SPDX-License-Identifier: GPL-2.0-only
ifeq ($(RG_ADC_ONCE),1)
obj-m := rg500l-adc-once.o
rg500l-adc-once-y := rg500l-pmif.o
ccflags-y += -DRG_ADC_ONCE
else ifeq ($(RG_ADC_DEMAND),1)
obj-m := rg500l-adc-demand.o
rg500l-adc-demand-y := rg500l-pmif.o
ccflags-y += -DRG_ADC_DEMAND
else ifeq ($(RG_LVTS_V5),1)
obj-m := rg500l-lvts.o
rg500l-lvts-y := rg500l-soc.o
ccflags-y += -DRG_LVTS_V5
else
obj-m := rg500l-soc.o rg500l-pmif.o rg500l-idle.o rg500l-ntc.o rg500l-freq.o
endif
