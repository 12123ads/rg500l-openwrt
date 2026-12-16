# SPDX-License-Identifier: GPL-2.0-only
ifeq ($(RG_ADC_ONCE),1)
obj-m := rg500l-adc-once.o
rg500l-adc-once-y := rg500l-pmif.o
ccflags-y += -DRG_ADC_ONCE
else
obj-m := rg500l-soc.o rg500l-pmif.o
ifneq ($(RG_LEGACY),1)
obj-m += rg500l-idle.o
endif
endif
