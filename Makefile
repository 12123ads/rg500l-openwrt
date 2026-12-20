SHELL := /bin/bash
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: all help test source
.PHONY: prepare image qemu kernel-probe verify dtbs
.PHONY: firmware-prepare firmware-config firmware-build firmware-qemu firmware firmware-verify vendor
.PHONY: firmware-install-image firmware-persist-image firmware-resident-image
.PHONY: firmware-sim firmware-sim-med firmware-sim-flows firmware-sim-board firmware-sim-cycle firmware-replay firmware-persistent firmware-migration firmware-ubiprobe

all: firmware-stock618-verify

.PHONY: firmware-stock618-verify
firmware-stock618-verify:
	python3 -B -m firmware.stock618 verify

help:
	@printf '%s\n' \
	  'RG500L-EU | MT6890 | Linux 6.18.67 + OpenWrt' \
	  '所有目标只在主机上运行。直接 make 只读核验 500L 6.18.55 原包，不编译内核。' \
	  '  make firmware-stock618-verify 固定 OTA、内核、根签名、模块和 LuCI 来源核验' \
	  '' \
	  '原生 OpenWrt（默认 FW_PROFILE=management，FW_JOBS=12）' \
	  '  当前 AB256 双槽不支持在线升级。主机工具不操作设备。' \
	  '  make firmware-pmif-lab PMIF_KERNEL=目录  针对指定内核编译独立诊断模块，不装入固件' \
	  '  make firmware-prepare         准备固定版本的源码、feeds 和板型' \
	  '  make firmware-config          打开 OpenWrt menuconfig' \
	  '  make firmware-build           编译原生系统并生成本地软件源' \
	  '  make firmware-qemu            编译并验证 LuCI、SSH 和防火墙' \
	  '  make firmware                 构建、签验 RAM 试用镜像并运行 QEMU' \
	  '  make vendor                   从同机备份提取并检查基带组件' \
	  '  make firmware FW_PROFILE=cellular  构建包含同机基带组件的 RAM 试用版' \
	  '  make firmware FW_PROFILE=cellular RG_TRIAL_PPE=1  试用 CPU 辅助的 5G 与 LAN 硬件 NAT' \
	  '  make firmware FW_PROFILE=cellular RG_TRIAL_PPE=1 RG_TRIAL_PPE_PROBE=1  固定 UDP 学习与改写诊断，不转发业务流量' \
	  '  make firmware FW_PROFILE=cellular RG_TRIAL_RESTART=1  仅 RAM 验证普通重启清除残留下载标记' \
	  '  make firmware RG_TRIAL_USB3=1                   仅 RAM 试用 USB3 与校准回退' \
	  '  管理版、蜂窝版和序号 7 候选默认启用 USB ADB，需同机 AB256 旧 A 的 mtd28、mtd29' \
	  '  make firmware RG_TRIAL_SIM_EINT=1              仅 RAM 核对 SIM 参数与 SPMI 枚举' \
	  '  python3 -B -m firmware.ramcheck --help           独立校验蜂窝 RAM 试验镜像和回退脚本' \
	  '  make firmware-verify          复验现有 RAM 镜像和 QEMU 登录' \
	  '' \
	  '现行双槽（离线，需同机材料，先读 firmware/INSTALL.md）' \
	  '  python3 -B -m firmware.dual --help                构建双槽 A 的独立启动镜像' \
	  '  python3 -B -m firmware.abbackup --help            核对改造前的同机备份' \
	  '  python3 -B -m firmware.abhealth --help            离线构建已确认 A 的启动计数保护工具' \
	  '  python3 -B -m firmware.downloadtrace --help       从主机日志区分 Preloader 与 BROM 握手' \
	  '  python3 -B -m firmware.native --help              离线构建序号 7 A 或隔离 B 试用候选' \
	  '  python3 -B -m firmware.sim.native --help          隔离检查序号 7 的管理服务和双槽回退' \
	  '  python3 -B -m firmware.abpair --help              离线核验两槽签名候选与回退策略' \
	  '  python3 -B -m firmware.ppe < snapshot             解读 PPE 计数或固定探测样本' \
	  '  python3 -B -m firmware.ppe --pair < records       比对同轮固定报文学习与改写记录' \
	  '  python3 -B -m firmware.downloadreturn verify --help  核对已保存的 USB 返回证据' \
	  '  python3 -B -m firmware.sim.ab --help              QEMU 验证双槽签名包、迁移与回退' \
	  '  python3 -B -m firmware.sim.cycle --help           模拟配置损坏或卷表丢失后的回退' \
	  '  python3 -B -m firmware.sim.restart --help         验证 Linux 下载请求与普通重启' \
	  '  python3 -B -m firmware.sim.ppe --help             隔离测试固定报文及硬件计数判据' \
	  '  python3 -B -m firmware.sim.flows --help           验证 TCP/UDP 转发、撤表与记账' \
	  '  python3 -B -m firmware.sim.med --help             验证 MED-MCU 队列和停机握手' \
	  '  python3 -B -m firmware.sim.spmi <LINUX> --irq     仅在虚拟机中投递三路中断' \
	  '  python3 -B -m firmware.sim.controls --help        虚拟按键、指示灯与供电事件' \
	  '  python3 -B -m firmware.pmif.build --help          从内核树或签名 A 构建匹配的监测模块' \
	  '  python3 -B -m firmware.full.qualification --help  核对 AB256 重分区测试包或序号 6 A 槽快照' \
	  '' \
	  '旧双槽 A 镜像（不得用于覆盖当前系统）' \
	  '  make firmware-install-image   生成首次安装包，已扩容的 A 槽勿重做' \
	  '  make firmware-persist-image   用隔离实验快照副本演练并签验限时持久化镜像' \
	  '  make firmware-resident-image  按已采集的原厂分区权限构建并签验常驻启动包' \
	  '' \
	  '模拟 NAND 与隔离实验' \
	  '  make firmware-sim             构建模拟内核，验证 UBIFS 和单块擦写' \
	  '  make firmware-sim-board         编译隔离的 RTC、SPMI、按键与 USB 模拟内核' \
	  '  make firmware-sim-flows         编译隔离的网桥与 RAWIP 流表测试内核' \
	  '  make firmware-sim-med           隔离编译并链接 MED-MCU 接口，不打包' \
	  '  make firmware-sim-cycle         编译共享模拟 NAND 的双槽验收内核' \
	  '  make firmware-replay          用已签名的 A 槽包验证跨启动恢复' \
	  '  make firmware-persistent      模拟配置保留和恢复出厂' \
	  '  make firmware-migration       在两份模拟 NAND 间验证保留、清空和回退' \
	  '  make firmware-ubiprobe        模拟 UBIFS 跨启动写入并构建隔离实验镜像' \
	  '' \
	  '22-clean 诊断内核（详见 kernel/README.md）' \
	  '  make kernel-probe             历史诊断镜像构建、签验和 QEMU（非默认）' \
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
	@test -n "$(PMIF_KERNEL)" || { echo '请用 PMIF_KERNEL 指定已编译的 resident 内核目录' >&2; exit 2; }
	python3 -B -m firmware.pmif.build --kernel "$(PMIF_KERNEL)"

firmware-prepare:
	$(FW_ENV) python3 -m firmware.prepare

firmware-config: firmware-prepare
	+$(FW_ENV) $(MAKE) -C $(FW_TREE) menuconfig

firmware-build: firmware-prepare
	python3 -B -m firmware.adb --clear
	python3 -B -m firmware.identity
	python3 -m firmware.stage "$(FW_PROFILE)"
	python3 -B -m firmware.luci_root prepare
	+$(FW_ENV) $(MAKE) -C $(FW_TREE) -j$(FW_JOBS) download
	+$(FW_ENV) $(MAKE) -C $(FW_TREE) -j$(FW_JOBS) world
	python3 -m firmware.feed
	python3 -B -m firmware.adb
	+$(FW_ENV) $(MAKE) -C $(FW_TREE) -j$(FW_JOBS) package/install
	python3 -B -m firmware.luci_root check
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

firmware-sim-med:
	+JOBS=$(FW_JOBS) bash firmware/sim/prepare.sh med

firmware-sim-flows:
	+JOBS=$(FW_JOBS) bash firmware/sim/prepare.sh flows

firmware-sim-cycle:
	+JOBS=$(FW_JOBS) bash firmware/sim/prepare.sh cycle

firmware-sim-board:
	+JOBS=$(FW_JOBS) bash firmware/sim/prepare.sh board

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
