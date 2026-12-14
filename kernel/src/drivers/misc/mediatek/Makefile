# Trimmed from the vendor drivers/misc/mediatek/Makefile: only the CCCI/modem
# subtrees we extracted are referenced; the rest of the vendor tree stays out.

# our 4.19->6.12 API shim, force-included into every file of this subtree
subdir-ccflags-y += -include linux/mtk_ccci_compat.h
subdir-ccflags-y += -Wno-error=missing-prototypes
subdir-ccflags-y += -I$(srctree)/drivers/misc/mediatek/include
subdir-ccflags-y += -I$(srctree)/drivers/misc/mediatek/include/mt-plat/$(CONFIG_MTK_ECCCI_PLATFORM)/include/
subdir-ccflags-y += -I$(srctree)/drivers/misc/mediatek/include/mt-plat/
subdir-ccflags-y += -I$(srctree)/drivers/misc/mediatek/include/mt-plat/pmic/
subdir-ccflags-y += -I$(srctree)/drivers/misc/mediatek/pmic/include/
subdir-ccflags-y += -I$(srctree)/drivers/misc/mediatek/pmic/include/mt6330/
subdir-ccflags-y += -I$(srctree)/drivers/misc/mediatek/dbgtop/

obj-$(CONFIG_MTK_CCCI_DEVICES)	+= ccci_util/
obj-$(CONFIG_MTK_NET_CCMNI)	+= ccmni/
obj-$(CONFIG_MTK_ECCCI_DRIVER)	+= eccci/
