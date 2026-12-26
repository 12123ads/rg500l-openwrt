# Override only the MT6890 subtarget. Keep the native OpenWrt kernel pipeline.
ifeq ($(SUBTARGET),mt6890)
RG_BOARD := $(PLATFORM_DIR)/mt6890
KERNEL_FILE_DEPENDS += $(RG_BOARD)/prepare.mk $(RG_BOARD)/prepare-network.sh \
	$(RG_BOARD)/ethernet.patch $(RG_BOARD)/ppe-api.diff $(RG_BOARD)/med-ethernet.patch
define Kernel/Prepare
	$(call Kernel/Prepare/Default)
	bash $(RG_BOARD)/prepare-network.sh $(DL_DIR)/$(LINUX_SOURCE) $(LINUX_DIR)
endef
endif
