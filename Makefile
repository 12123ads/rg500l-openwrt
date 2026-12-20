SHELL := /bin/bash
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: all verify test help
all: verify

verify:
	python3 -B -m firmware.stock618 verify

TESTS = tests.test_stock618 tests.test_stockboot tests.test_stock_boot \
        tests.test_stockmedia tests.test_stockrelease tests.test_stockrollback \
        tests.test_stockroot tests.test_stocktrial tests.test_stockinstall \
        tests.test_stockinstall_c tests.test_preloader

test:
	python3 -B -m unittest $(TESTS)

help:
	@printf '%s\n' \
	  'RG500L-EU | MT6890 | 500L 出厂 Linux 6.18.55 + OpenWrt SNAPSHOT' \
	  '本分支只做 6.18.55 原厂整套迁移；6.18.67 自编译内核在 XZH/wrt（wrt/），两线不共享代码。' \
	  '所有目标只在主机上运行。直接 make 只读核验 500L 6.18.55 原包，不编译内核。' \
	  '' \
	  '  make verify   只读核验固定 OTA、内核、根签名、177 个模块和 LuCI 首页' \
	  '  make test     运行 6.18.55 线离线测试（需 OpenWrt staging 工具链的用例无工具链时跳过）' \
	  '' \
	  '候选与发布（主机离线）' \
	  '  python3 -B -m firmware.stockroot build <输出目录> --package <OTA 包> [--slot a|b]' \
	  '  python3 -B -m firmware.stockroot retire <tree> | check <tree>' \
	  '  python3 -B -m firmware.stockrelease build <输出目录> [--capture <目录>]' \
	  '  python3 -B -m firmware.stockrelease build-boot-update <旧包> <输出目录> [--diagnostic]' \
	  '  python3 -B -m firmware.stockrelease verify <目录>' \
	  '' \
	  '实机（先读 firmware/INSTALL.md）' \
	  '  python3 -B -m firmware.stocktrial          打印试启回退/确认契约（无参数）' \
	  '  python3 -B -m firmware.stockrollback       B 槽保护与对账（无参数，会连设备）' \
	  '  python3 -B -m firmware.stockinstall [observe | preflight | apply | rearm | replace-boot] <批次目录> [--previous <目录>]' \
	  '                                              受保护写入；默认 preflight' \
	  '  python3 -B -m firmware.stock618 verify    等同 make verify'
