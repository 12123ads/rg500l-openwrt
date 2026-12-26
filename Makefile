SHELL := /bin/bash
export PYTHONDONTWRITEBYTECODE := 1

# One mainline: the native OpenWrt build. Every target below runs on the host
# only; nothing here touches a device, a USB port or the network.

FW_JOBS ?= 12
SOURCE_OUT ?= dist
ADDONS ?= $(IMAGE).packages
FW_SLOT ?= a
RG_SERIAL ?= 41
export RG_SERIAL
SIM_KERNEL ?= $(CURDIR)/work/firmware/sim/ab256
FW_TREE = work/firmware/openwrt
# Keep snapshot revisions independent of the enclosing checkout and extraction times.
# LuCI's released source/translation revision is 0 unless a package sets its own.
FW_ENV = SOURCE_DATE_EPOCH=1797201928 GIT_CEILING_DIRECTORIES="$(abspath work/firmware)" PKG_SRC_VERSION=0 PKG_PO_VERSION=0
export FW_JOBS

.PHONY: all help firmware-prepare firmware-config firmware-build firmware-release
.PHONY: firmware-qemu firmware-sim source test check-size

all: firmware-build

help:
	@printf '%s\n' \
	  'make firmware-build [FW_JOBS=8]    Build the native cellular OpenWrt filesystem and kernel' \
	  'make firmware-config               Configure the native OpenWrt target' \
	  'make firmware-release BACKUP=... PUBLIC=... SECRET=... SERIAL=... OTA=... IMAGE=... [ADDONS=...]' \
	  'make firmware-qemu                 Boot the native management image under QEMU' \
	  'make firmware-sim OLD_OTA=... OLD_PIN=... OTA=... PIN=... PUBLIC=... BACKUP=... PRELOADER=... LAB=...' \
	  'make test                          Run offline tests' \
	  'make check-size                    Check staged source file sizes' \
	  'make source [SOURCE_OUT=...]       Export sources and SHA-256' \
	  'See firmware/INSTALL.md for the signed release inputs and image types.'

firmware-prepare:
	$(FW_ENV) RG_SLOT=$(FW_SLOT) python3 -m firmware.prepare

firmware-config: firmware-prepare
	+$(FW_ENV) $(MAKE) -C $(FW_TREE) menuconfig

firmware-build: firmware-prepare
	python3 -B -m firmware.identity
	python3 -B -m firmware.stage
	python3 -B -m firmware.adb
	+$(FW_ENV) $(MAKE) -C $(FW_TREE) -j$(FW_JOBS) world

firmware-release:
	@test -d "$(BACKUP)" && test -s "$(PUBLIC)" && test -s "$(SECRET)" && [[ "$(SERIAL)" =~ ^[1-9][0-9]+$$ ]] && test -n "$(OTA)" && test -n "$(IMAGE)" || { echo 'See make help for required release inputs' >&2; exit 2; }
	+$(MAKE) firmware-build RG_SERIAL="$(SERIAL)"
	python3 -B -m firmware.abrelease build "$(BACKUP)" "$(PUBLIC)" "$(SECRET)" "$(OTA)" --serial "$(SERIAL)" $(RELEASE_OPTIONS)
	python3 -B -m firmware.absysupgrade wrap "$(OTA)" "$(IMAGE)"
	python3 -B -m firmware.absysupgrade verify "$(IMAGE)"
	python3 -B -m firmware.feed --addons "$(ADDONS)"

firmware-qemu: firmware-build
	python3 -m firmware.check $(FW_TREE)/build_dir/target-aarch64_cortex-a53_musl/linux-mediatek_mt6890/Image-initramfs

firmware-sim:
	@test -e "$(OLD_OTA)" && test -n "$(OLD_PIN)" && test -e "$(OTA)" && test -n "$(PIN)" && test -s "$(PUBLIC)" && test -d "$(BACKUP)" && test -s "$(PRELOADER)" && test -n "$(SIM_KERNEL)" && test -n "$(LAB)" || { echo 'See make help for required simulation inputs' >&2; exit 2; }
	@test -s "$(SIM_KERNEL)/arch/arm64/boot/Image" || bash firmware/sim/prepare.sh "$(SIM_KERNEL)"
	python3 -B -m firmware.sim.abfactory "$(OLD_OTA)" "$(OLD_PIN)" "$(OTA)" "$(PIN)" "$(PUBLIC)" "$(BACKUP)" "$(PRELOADER)" "$(SIM_KERNEL)" "$(LAB)"

source:
	python3 -m kernel.sourcekit --output "$(SOURCE_OUT)"

test:
	python3 -m unittest discover -s tests -v

check-size:
	python3 -B .githooks/pre-commit
