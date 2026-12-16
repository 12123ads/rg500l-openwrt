# Repository Guidelines

## Project Overview

本项目为移远 RG500L-EU（MT6890、1 GiB NAND、AB256）移植 Linux 6.18.67 和原生 OpenWrt，保留原厂 LK。按 `ROADMAP.md` 顶部的开发顺序推进 A 槽常驻与配置保存、5G 联网、系统升级。折叠区是历史实测记录。

## Architecture & Data Flow

- **构建**　默认 `make` 走 `kernel/` 的 22-clean 诊断路径。原生 OpenWrt 由 `firmware/prepare.py` 固定源码和 feeds，`firmware/board.sh` 装入板级文件，`firmware/stage.py` 按配置选择基带组件。`firmware/image.py` 封装 RAM 镜像，`firmware/disk.py` 生成独立根卷、根签名和配套 boot。
- **存储**　A 槽 MTD 29 的 UBI 卷 0 是只读 SquashFS。普通试用版用 tmpfs，持久化试用版由 `firmware/nand/persistboot.c` 校验根卷，再由 fstools 挂载卷 1 的 UBIFS 作为 OverlayFS 写层。两种试用版都保留约 300 秒回退。
- **联网**　procd 管理基带服务，netifd 的 `rg500l` 协议启动 `session`，按拨号返回的 `ccmni*` 接口配置地址、DNS 和路由。LuCI 通过 rpcd 和 ubus 获取状态。不要写死接口名或在重拨时重启 LAN。

## Key Directories

- `kernel/src/`、`kernel/clock/`、`kernel/patches/` 存放共享驱动和内核补丁。
- `firmware/target/` 定义板型，`firmware/files/` 提供系统文件，`firmware/packages/` 包含 `rg500l-modem` 和 `luci-app-rg500l`。
- `firmware/nand/` 存放实机实验驱动和早期引导代码，`firmware/sim/` 用 QEMU 和 nandsim 演练存储流程。
- 修改仓库源文件，勿直接改生成树 `work/firmware/openwrt/`。构建缓存、私钥、凭据、厂商程序、快照和本机镜像留在 `work/`、`private/`、`dist/`，不提交。

## Development Commands

在仓库根目录运行。下列 Make 目标只操作主机。

| 命令 | 用途 |
| --- | --- |
| `make help` | 查看构建入口 |
| `make firmware-prepare` | 准备原生板型和 feeds。仅在明确要覆盖已有 `.config` 时加 `RESET_CONFIG=1` |
| `make firmware-qemu FW_JOBS=8` | 构建并在 QEMU 检查原生管理服务 |
| `make firmware` | 签名默认的 management 内存试用版。蜂窝版用 `make firmware FW_PROFILE=cellular`，需同机备份 |
| `make firmware-persist-image` | 用已验证的隔离实验快照副本演练并签名限时持久化镜像 |
| `make qemu` | 启动诊断版，无需签名材料 |
| `make source` | 导出源码包和 SHA-256 到 `dist/` |

## Code Conventions & Common Patterns

- Python 用四空格、`snake_case` 和大写常量。复用 `firmware/__init__.py` 的路径及 `kernel.mtk.require()` 校验前提。外部命令检查退出状态，等待设备用 `time.monotonic()` 设置期限。可替换的依赖通过参数传入，如 `trial_image(path, verify)`。
- 主机构建脚本用 Bash，设备脚本兼容 BusyBox `/bin/sh`。设备端配置用 UCI，瞬时状态写到 `/tmp/rg500l/`，用临时文件加重命名发布。
- LuCI 用 `rpc.declare`、Promise 和 `poll`。操作进行时禁用重复点击。新增 `RG_*` 错误码时同步更新 `session` 和 `status.js` 的中文提示。

## Important Files

- `firmware/config` 是 OpenWrt 配置初值，`firmware/target/config-6.18` 是内核配置，`kernel/ab256.dtsi` 定义分区布局。
- `kernel/sourcekit.py` 按清单导出源码。新增需分发的文件时检查 `selected()` 的匹配规则，未覆盖的加入 `TOP`。
- 实机操作先读 `firmware/INSTALL.md`。沿用 `kernel/trial.py` 和 `firmware/install.py` 的写前检查、上传校验和启动控制保护。写入或 `sync` 失败立即停止，成功后不自动回读目标分区。保留已确认的 B 槽，勿用初装包覆盖已扩容的 A 槽。首次确认 A 须人工决定，当前禁用在线刷写。

## Runtime/Tooling Preferences

使用 Linux x86_64 普通用户和无空格路径。需要 GNU Make、Python 3.11+、`cryptography`、`dtc` 和 `fdtget`。模拟器用支持 Cortex-A55 的 `qemu-system-aarch64`。设备包使用 OpenWrt 构建树的 APK 工具和同源软件包。完整依赖见 `kernel/README.md`。

## Testing & QA

只验证本次修改的功能一次。优先用 `python3 -B -m unittest tests.test_install` 这类定向命令。参考 `tests/test_install.py` 用 `unittest.mock.patch` 隔离 ADB 和 NAND，卷表样本复用 `tests/test_persistcheck.py`。仓库未定义统一 lint 目标或覆盖率门槛。

`make test` 是可选的全套离线测试。默认不跑长稳、压测、循环重启或断电演练。网口测试暂停。报告时区分离线、QEMU 和实机结果。
