SHELL := /bin/bash
export PYTHONDONTWRITEBYTECODE := 1
export PATH := $(CURDIR)/.tools/usr/bin:$(PATH)
RG_INPUT ?= $(CURDIR)/private/input
export RG_INPUT
SPFT ?= $(firstword $(wildcard $(HOME)/.cache/rg500l-mtk.*/serial-check/SP_Flash_Tool_v6.2124_Linux))
SPFT_EXTRA ?=
SPFT_FLAGS = $(if $(SPFT),--spft "$(SPFT)") $(if $(SPFT_EXTRA),--spft "$(SPFT_EXTRA)")
DEVINFO_FLAG = $(if $(DEVINFO),--devinfo "$(DEVINFO)")
RUN_TESTS := python3 -m unittest discover -s tests -v
EDIT_DIR ?= $(CURDIR)/private/rootfs
.PHONY: all defconfig menuconfig profile compile package custom verify compare test source unpack edit

all: compile
	$(MAKE) package

.PHONY: help
help:
	@printf '%s\n' \
	  'RG500L-EU | MT6890 | OpenWrt main (B) + 23.05.3 (A)' \
      '  make kernel-probe                 构建 6.18 诊断镜像并验证 QEMU 启动' \
      '  make mainline                     重编主线用户态和 B 槽镜像，保留 A 槽基线' \
      '  make mainline-image               用已安装的 APK 重打 B 槽镜像' \
      '  make mainline-verify PACKAGE=...  离线验签并模拟首启' \
      '  make mainline-device PACKAGE=...  只读比对运行中的 B 槽' \
      '  make mainline-source              打包本机离线源码与两套编译输入' \
      '  make mainline-offline             空目录断网重建两槽' \
	  '  make local-source PACKAGE=...     从运行版生成仅限本机的离线源码包' \
	  '  make verify-local                 断网解包、重编并验证离线源码包' \
	  '  make verify-device                用 ADB 只读比对运行中的 A 槽' \
	  '  make source                       导出不含私有输入的工程源码和 SHA-256' \
	  '  make test                         运行离线测试' \
	  '  make dtbs                         编译三份设备树' \
	  '  make compile                      编译用户态和板级 IPK' \
	  '  make package                      复用 IPK 重编汇编并打包 Matched A' \
	  '  make                              从 LG6851F 底包编译运行版 Matched A' \
	  '  make verify PACKAGE=...           校验展开的 Matched A 或旧版整包' \
	  '  make compare PACKAGE=...          与对应版本的基准比对' \
	  '  make edit PACKAGE=...             导出文本到新的 EDIT_DIR' \
	  '  make unpack PACKAGE=... OUTPUT=...  解包已校验的根文件系统' \
	  '  make phy13                        构建 A 槽双网口包（OCPU 内核）' \
	  '  make verify-phy13 PACKAGE=...     校验展开的 PHY13_A 包' \
	  '  make phy13-matched DEVINFO=...    等同 make，指定同机 nvmem 输入' \
	  '  make verify-phy13-matched PACKAGE=...  校验展开的 Matched 包' \
	  '  make custom                       编译 A 槽开发版，应用源码与文本修改' \
	  '  make current                      旧版整包（有已知故障）' \
	  '  make recovery-test PACKAGE=...    用旧版整包做 QEMU 模拟' \
	  '详见 docs/BUILD.md、docs/MAINLINE.md 和 kernel/README.md。'

defconfig menuconfig:
	./scripts/compile.sh $@

profile: defconfig
	@grep -E '^CONFIG_(TARGET_(PROFILE|ARCH_PACKAGES)|GCC_VERSION)=' work/mt6890.config

compile:
	./scripts/compile.sh

package:
	python3 -m rg500l.phy13 --matched $(DEVINFO_FLAG) $(SPFT_FLAGS)

.PHONY: current current-custom
current: compile
	python3 -m rg500l.release $(SPFT_FLAGS)

current-custom: compile
	python3 -m rg500l.release --custom "$(EDIT_DIR)" $(SPFT_FLAGS)

.PHONY: phy13 verify-phy13 phy13-matched verify-phy13-matched
phy13:
	python3 -m rg500l.phy13 $(SPFT_FLAGS)

verify-phy13:
	@test -d "$(PACKAGE)" || { echo 'Set PACKAGE to the extracted PHY13 A directory'; exit 1; }
	python3 -m rg500l.phy13 --verify "$(PACKAGE)"

phy13-matched: all

verify-phy13-matched:
	@test -d "$(PACKAGE)" || { echo 'Set PACKAGE to the extracted Matched directory'; exit 1; }
	python3 -m rg500l.phy13 --matched --verify "$(PACKAGE)" $(DEVINFO_FLAG)

custom: compile
	python3 -m rg500l.phy13 --matched --custom "$(EDIT_DIR)" $(DEVINFO_FLAG) $(SPFT_FLAGS)

test:
	$(RUN_TESTS)

verify:
	@test -d "$(PACKAGE)" || { echo 'Set PACKAGE to the extracted package directory'; exit 1; }
	@if [[ -f "$(PACKAGE)/build.json" ]]; then \
	  python3 -m rg500l.release --verify "$(PACKAGE)" && RG_PACKAGE="$(PACKAGE)" $(RUN_TESTS); \
	else \
	  python3 -m rg500l.phy13 --matched --verify "$(PACKAGE)" $(DEVINFO_FLAG) && RG_MATCHED="$(PACKAGE)" $(RUN_TESTS); \
	fi

compare:
	@test -n "$(PACKAGE)" || { echo "Set PACKAGE to a package directory"; exit 1; }
	python3 -m rg500l.current "$(PACKAGE)"

unpack:
	@test -n "$(OUTPUT)" || { echo "Set OUTPUT to a new local directory"; exit 1; }
	python3 -m rg500l.current "$(PACKAGE)" --unpack "$(OUTPUT)"

edit:
	@test -n "$(PACKAGE)" || { echo "Set PACKAGE to a package directory"; exit 1; }
	python3 -m rg500l.current "$(PACKAGE)" --edit "$(EDIT_DIR)"

source:
	python3 -m rg500l.sourcekit

.PHONY: local-source verify-local verify-device
local-source:
	@test -d "$(PACKAGE)" || { echo 'Set PACKAGE to the extracted Matched directory'; exit 1; }
	python3 -m rg500l.vendor "$(PACKAGE)"

verify-local:
	bash scripts/check-local.sh

verify-device:
	python3 -m rg500l.devicecheck

.PHONY: dtbs
dtbs: work/dts/current.dtb work/dts/backup.dtb work/dts/phy13.dtb

work/dts/phy13.dtb: openwrt/target/linux/gem6xxx/dts/mt6890-rg500l-current.dts

work/dts/%.dtb: openwrt/target/linux/gem6xxx/dts/mt6890-rg500l-%.dts
	mkdir -p "$(@D)"
	dtc -q -I dts -O dtb -o "$@" "$<"

.PHONY: upstream
upstream:
	python3 scripts/upstream.py $(PACKAGES)

# Standalone LK chainload experiment. Never copied into an SP Flash Tool release.
.PHONY: recovery recovery-uboot recovery-update recovery-test recovery-demo
recovery-uboot:
	./recovery/uboot.sh

recovery: recovery-uboot
	./recovery/build.sh --board

recovery-update:
	@test -d "$(PACKAGE)" || { echo 'Set PACKAGE to a verified AB256 package directory'; exit 1; }
	python3 recovery/pack.py --package "$(PACKAGE)"

work/uboot/linux-6.12.112/arch/arm64/boot/Image: recovery/qemu-linux.sh
	mkdir -p work/uboot
	./recovery/qemu-linux.sh

recovery-test: recovery-uboot work/uboot/linux-6.12.112/arch/arm64/boot/Image
	$(MAKE) recovery-update
	./recovery/build.sh --qemu --board
	python3 recovery/handoff.py
	python3 -u recovery/test.py

recovery-demo: recovery-uboot work/uboot/linux-6.12.112/arch/arm64/boot/Image
	./recovery/build.sh --qemu
	python3 recovery/qemu.py


# Build targets never flash. Device checks via make are read-only.
.PHONY: mainline mainline-prepare mainline-image mainline-verify mainline-device mainline-source mainline-offline
mainline-prepare:
	python3 -m mainline.prepare

mainline: mainline-prepare
	@test -f dist/c3cd470198fbe47b/RG500L-EU_OpenWrt_23.05.3_AB256_PHY13_A_Matched.zip || $(MAKE) all
	+./mainline/compile.sh
	./mainline/install.sh
	$(MAKE) mainline-image

mainline-image:
	python3 -m mainline.image

mainline-verify mainline-device:
	@test -d "$(PACKAGE)" || { echo "Set PACKAGE to an extracted mainline B directory"; exit 1; }
	$(if $(filter mainline-verify,$@),python3 -m mainline.verify,python3 -m mainline.trial verify-b) "$(PACKAGE)"

mainline-source: mainline-prepare
	$(MAKE) all
	python3 -m rg500l.vendor dist/c3cd470198fbe47b/RG500L-EU_OpenWrt_23.05.3_AB256_PHY13_A_Matched --mainline

mainline-offline:
	bash scripts/check-local.sh mainline


.PHONY: kernel-probe
kernel-probe: mainline-prepare compile
	bash kernel/prepare.sh
	bash kernel/configure.sh
	bash kernel/packages.sh
	+bash kernel/image.sh
	python3 -m kernel.pack
