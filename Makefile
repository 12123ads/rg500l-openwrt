SHELL := /bin/bash
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: all help test source
.PHONY: prepare image qemu kernel-probe verify dtbs
.PHONY: firmware-prepare firmware-config firmware-build firmware-qemu firmware firmware-verify vendor
.PHONY: firmware-install-image firmware-persist-image firmware-resident-image
.PHONY: firmware-sim firmware-replay firmware-persistent firmware-migration firmware-ubiprobe

all: kernel-probe

help:
	@printf '%s\n' \
	  'RG500L-EU | MT6890 | Linux 6.18.67 + OpenWrt' \
	  '所有目标只在主机上运行。直接 make 构建 22-clean 诊断镜像。' \
	  '' \
	  '原生 OpenWrt（默认 FW_PROFILE=management，FW_JOBS=12）' \
	  '  make firmware-model-base      构建或复用不含单机资料的公共工具链和系统' \
	  '  make firmware-model-webui     增量构建设备首页' \
	  '  make firmware-model           生成 A-only 型号根与内核，默认管理版' \
	  '  make firmware-model-release   生成并复验型号升级包，仅限授权材料' \
	  '  make firmware-model-migrate   生成私有旧机迁移包，要求已验收的旧版包' \
	  '  make firmware-model-verify    按指定型号策略复验升级包' \
	  '  make firmware-model-qemu      在隔离模拟 NAND 中验证型号升级' \
	  '  make firmware-pmif-lab        编译独立 PMIF、SoC 测温及 WFI 统计模块，不装入固件' \
	  '  make firmware-prepare         准备固定版本的源码、feeds 和板型' \
	  '  make firmware-config          打开 OpenWrt menuconfig' \
	  '  make firmware-build           编译原生系统并生成本地软件源' \
	  '  make firmware-qemu            编译并验证 LuCI、SSH 和防火墙' \
	  '  make firmware                 构建、签验 RAM 试用镜像并运行 QEMU' \
	  '  make vendor                   从同机备份提取并检查基带组件' \
	  '  make firmware FW_PROFILE=cellular  构建包含同机基带组件的 RAM 试用版' \
	  '  make firmware-verify          复验现有 RAM 镜像和 QEMU 登录' \
	  '' \
	  'A 槽镜像（需同机材料，先读 firmware/INSTALL.md）' \
	  '  make firmware-install-image   生成首次安装包，已扩容的 A 槽勿重做' \
	  '  make firmware-persist-image   用隔离实验快照副本演练并签验限时持久化镜像' \
	  '  make firmware-resident-image  按已采集的原厂分区权限构建并签验常驻启动包' \
	  '' \
	  '模拟 NAND 与隔离实验' \
	  '  make firmware-sysupgrade-qemu 隔离构建并验证单槽完整升级（仅 QEMU）' \
	  '  make firmware-sysupgrade      用受控单槽输入生成并复验发布包' \
	  '  make firmware-spflash         在隔离目录构建同机过渡启动包和完整升级包，不连接设备' \
	  '  make firmware-sim             构建模拟内核，验证 UBIFS 和单块擦写' \
	  '  make firmware-replay          用已签名的 A 槽包验证跨启动恢复' \
	  '  make firmware-persistent      模拟配置保留和恢复出厂' \
	  '  make firmware-migration       在两份模拟 NAND 间验证保留、清空和回退' \
	  '  make firmware-ubiprobe        模拟 UBIFS 跨启动写入并构建隔离实验镜像' \
	  '' \
	  '22-clean 诊断内核（详见 kernel/README.md）' \
	  '  make / make kernel-probe      构建、签验诊断镜像并运行 QEMU' \
	  '  make prepare                  校验锁定输入，准备工具链和内核源码' \
	  '  make image                    构建内置 initramfs 的 ARM64 Image' \
	  '  make qemu                     构建并验证启动，无需签名材料' \
	  '  make verify                   复验现有诊断镜像并运行 QEMU' \
	  '  make dtbs                     编译 AB256 只读设备树' \
	  '' \
	  '测试与分发' \
	  '  make test                     运行全套离线测试' \
	  '  make source                   导出源码包和 SHA-256 到 dist/'

prepare:
	bash kernel/prepare.sh

image: prepare
	bash kernel/configure.sh
	bash kernel/packages.sh
	+bash kernel/image.sh

qemu: image
	bash kernel/qemu.sh

kernel-probe: image
	python3 -m kernel.pack

verify:
	python3 -m kernel.pack --verify

dtbs: work/rgkernel/rg500l.dtb

work/rgkernel/rg500l.dtb: kernel/rg500l.dts kernel/mt6890.dtsi kernel/phy13.dtsi kernel/ab256.dtsi
	mkdir -p "$(@D)"
	dtc -q -I dts -O dtb -o "$@" "$<"

test:
	python3 -m unittest discover -s tests -v

source:
	python3 -m kernel.sourcekit

FW_JOBS ?= 12
FW_PROFILE ?= management
FW_TREE = work/firmware/openwrt
FW_ENV = SOURCE_DATE_EPOCH=1797201928 DOWNLOAD_MIRROR=https://sources.openwrt.org

.PHONY: firmware-pmif-lab
firmware-pmif-lab:
	python3 -B -m firmware.pmif.build

MODEL_PUBLIC ?= $(CURDIR)/firmware/model.pub
MODEL_HASH ?= $(CURDIR)/private/firmware/model-root.hash
MODEL_TARGETS = firmware-model firmware-model-base firmware-model-webui firmware-model-release \
                firmware-model-migrate firmware-model-verify firmware-model-qemu
.PHONY: $(MODEL_TARGETS)
$(MODEL_TARGETS):
	@python3 -Bu -m firmware.full.model $@ --jobs "$(FW_JOBS)" --profile "$(FW_PROFILE)" \
	    $(if $(MODEL_VERSION),--version "$(MODEL_VERSION)") --public "$(MODEL_PUBLIC)" --hash-file "$(MODEL_HASH)" \
	    --output "$(OUTPUT)" --runtime "$(MODEL_RUNTIME)" --previous "$(MODEL_PREVIOUS)" \
	    --secret "$(RELEASE_SECRET)" --templates "$(MODEL_TEMPLATES)" --key-dir "$(MODEL_KEYS)" \
	    $(if $(filter 1,$(MODEL_BROWSER)),--browser)

.PHONY: firmware-sysupgrade firmware-sysupgrade-qemu firmware-spflash
firmware-spflash:
	@test -n "$(FACTORY)" && test -n "$(OUTPUT)" && test -n "$(RELEASE_SECRET)" && test -n "$(RELEASE_PUBLIC)" || { echo 'STOP: missing transition arguments' >&2; exit 2; }
	python3 -B -m firmware.full.production --factory "$(FACTORY)" --output "$(OUTPUT)" \
		--secret-key "$(RELEASE_SECRET)" --public-key "$(RELEASE_PUBLIC)" --jobs "$(FW_JOBS)"

firmware-sysupgrade-qemu:
	python3 -B -m firmware.sim.full --jobs "$(FW_JOBS)"

firmware-sysupgrade:
	@test -n "$(AONLY_DIR)" && test -n "$(RELEASE_SECRET)" && test -n "$(RELEASE_PUBLIC)" && test -n "$(OUTPUT)" || { echo 'STOP: missing release arguments' >&2; exit 2; }
	$(FW_ENV) python3 -B -m firmware.fullimage pack --input "$(AONLY_DIR)" --secret-key "$(RELEASE_SECRET)" --public-key "$(RELEASE_PUBLIC)" "$(OUTPUT)"
	$(FW_ENV) python3 -B -m firmware.fullimage verify --public-key "$(RELEASE_PUBLIC)" "$(OUTPUT)"

firmware-prepare:
	$(FW_ENV) python3 -m firmware.prepare

firmware-config: firmware-prepare
	+$(FW_ENV) $(MAKE) -C $(FW_TREE) menuconfig

firmware-build: firmware-prepare
ifeq ($(RG_FULL_PROFILE),aonly)
	@test "$(FW_PROFILE)" = cellular
	python3 -B -m firmware.full.production --cellular
else
	python3 -m firmware.stage "$(FW_PROFILE)"
endif
	python3 -B -m firmware.panel
	+$(FW_ENV) $(MAKE) -C $(FW_TREE) -j$(FW_JOBS) download
	+$(FW_ENV) $(MAKE) -C $(FW_TREE) -j$(FW_JOBS) world
	python3 -m firmware.feed
ifneq ($(strip $(RG_FULL_PROFILE)),)
	python3 -B -m firmware.full.install --link
endif
	+$(FW_ENV) $(MAKE) -C $(FW_TREE) -j$(FW_JOBS) package/install
	python3 -B -m firmware.panel --check
ifneq ($(strip $(RG_FULL_PROFILE)),)
	python3 -B -m firmware.full.install --check
endif
	+$(FW_ENV) $(MAKE) -C $(FW_TREE) -j$(FW_JOBS) target/install

firmware-qemu: firmware-build
	python3 -m firmware.check $(FW_TREE)/build_dir/target-aarch64_cortex-a53_musl/linux-mediatek_mt6890/Image-initramfs

firmware: firmware-build
	python3 -m firmware.image

firmware-verify:
	python3 -m firmware.image --verify

vendor:
	python3 -m firmware.vendor

firmware-install-image:
	$(MAKE) firmware FW_PROFILE=cellular
	python3 -m firmware.disk

firmware-persist-image:
	python3 -m firmware.persistimage --build

firmware-resident-image:
	python3 -B -m firmware.resident build

firmware-sim:
	+bash firmware/sim/prepare.sh
	bash firmware/sim/test.sh work/firmware/sim/linux
	python3 -m firmware.nandprobe

firmware-replay:
	python3 -m firmware.sim.replay

firmware-persistent:
	python3 -m firmware.sim.persistent

firmware-migration:
	python3 -m firmware.sim.migration

firmware-ubiprobe:
	python3 -m firmware.ubiprobe --build
