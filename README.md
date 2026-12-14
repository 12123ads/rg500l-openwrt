# RG500L-EU · OpenWrt on MT6890

移远 RG500L-EU 的 OpenWrt 板级适配与 Linux 6.18 移植。目标硬件为 MT6890、1 GiB NAND、AB256 分区布局，两个 RJ45 的 PHY 地址分别为 1 和 3。

## 实机进度

| 系统 | 已通过 | 验证边界 |
| --- | --- | --- |
| [Linux 6.18.67 自编译内核](kernel/README.md) | 5G 注册、IPv4 和 IPv6 各 24/24、DNS、PHY 3 与 USB ECM 公网转发各 5/5 | A 槽限次试启动，PHY 1 待接线。未验证长时间运行 |
| [OpenWrt 主线用户空间](docs/MAINLINE.md) | B 槽启动和重启、5G 双栈、千兆有线、RNDIS、LuCI、ADB | 保留 Linux 5.15.150 和配套厂商模块 |
| [OpenWrt 23.05.3 基线](docs/BUILD.md) | 配套内核和模块、两口分别实测千兆收发、USB 和蜂窝联网 | 用于构建和比对 A 槽固件 |

6.18 的转发测试覆盖电脑经有线和 USB 分别到公网的 IPv4 ICMP。模组自身完成了双栈探测。试验结束后自动回到已确认的 B 槽。两套内核对网口的编号不同，请按 PHY 地址核对。

## 从源码开始

克隆后可以直接在 Linux 上运行下列检查。需要 GNU Make、Python 3.11.4 或更高版本、cryptography、设备树编译器及配套工具。

```sh
make help
make test
make dtbs
```

完整编译还需要[主机依赖与设备输入](docs/BUILD.md)。仓库只包含源码、补丁、版本锁定信息和测试。厂商分区、校准数据、设备标识文件、签名私钥、SDK、离线包和可刷写镜像均留在本机。默认从 `private/input/` 查找原厂输入，也可以指定 `RG_INPUT`。

| 命令 | 用途 |
| --- | --- |
| `make compile` | 下载并校验锁定的 SDK 和底包，编译用户态与板级软件包 |
| `make` | 使用设备输入生成 23.05.3 Matched 基线 |
| `make mainline-prepare` | 准备并校验主线源码和固定软件包 |
| `make mainline` | 构建 B 槽主线用户空间 |
| `make kernel-probe` | 构建 6.18 诊断镜像，执行 QEMU 启动检查 |
| `make source` | 生成不含本机私有输入的源码归档 |

以上命令均在电脑执行，不会刷写设备。试启动会覆盖 `boot_a` 并临时断网，请先阅读[试启动与回退条件](kernel/README.md#实机边界)。不同模组不能直接混刷。旧版 [Current 整包](docs/FLASH.md) 有已知故障，[U-Boot 救援实验](recovery/README.md) 单独维护。

## 代码与来源

- [kernel/](kernel/) 包含 6.18 内核补丁、设备树、驱动、内存启动环境和 5G 验收工具。MT6890 移植参考了 [dpusta 的 T750 工程](https://github.com/dpusta/telstra-5g-modem-2/tree/8adb9009beeb/kernel-port)。
- [mainline/](mainline/) 锁定 [OpenWrt main 16caa1fe55](https://github.com/openwrt/openwrt/commit/16caa1fe55f188f1a65d4c72a1ceb9aecc1fb451) 并提供主线用户空间构建与验收脚本。
- [port/](port/) 将 [LG6851F 底包](https://github.com/13179415360/openwrt-mt6990-lg6851f/tree/a40df9a5afb46716dea799acea69f17480df4d82) 适配到 MT6890。[openwrt/](openwrt/) 保留本工程使用的配方、用户态源码、设备树、板级文件及[上游许可](openwrt/COPYING)。
- [rg500l/](rg500l/) 负责组装固件、签名和镜像比对。[tests/](tests/) 覆盖构建输入、启动槽保护和联网结果校验。

各组件沿用原文件中的版权声明和许可证。固件依赖的厂商组件须由使用者自行提供。
