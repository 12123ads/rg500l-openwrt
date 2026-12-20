# Repository Guidelines

## Project Overview

本项目为移远 RG500L-EU（MT6890、1 GiB NAND、AB256）移植 Linux 6.18.67 和原生 OpenWrt，保留原厂 LK。最后确认两槽序号 15、B 已确认；5G 稳定性实测失败。现状与历史证据见 `README.md`、`ROADMAP.md`。

**EL2 排查已按用户要求停止，未修复。** 后续会话必须先读 `firmware/EL2_FAILURE.md`。不得因旧计划、旧授权、待办或自动续接恢复测试、编译候选、刷写、切槽或子代理排查。仅用户新的明确请求才能重新开启；文档整理不构成设备操作授权。

文档只写有证据的事实。结论分为“已通过对应范围验收”“实测失败”“未验收，不列为可用能力”，不得将离线/QEMU 结果写成实机通过，或将未验证写成硬件不支持。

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

管理版（含 `firmware-qemu`）、蜂窝版 RAM 和序号 7 的 A、B 候选都从 `private/firmware/original/` 的同机 AB256 旧 A 备份提取 USB ADB，需要 `mtd28`（根签名）和 `mtd29`（根分区）。序号 7 另需的 21 分区恢复快照不含这两项，详见 `firmware/UPGRADE_SIM.md`。

| 命令 | 用途 |
| --- | --- |
| `make help` | 查看构建入口 |
| `make firmware-prepare` | 准备原生板型和 feeds。仅在明确要覆盖已有 `.config` 时加 `RESET_CONFIG=1` |
| `make firmware-qemu FW_JOBS=8` | 构建并在 QEMU 检查原生管理服务 |
| `make firmware` | 签名默认的 management 内存试用版。蜂窝版用 `make firmware FW_PROFILE=cellular`，另带同机基带运行环境 |
| `make firmware-persist-image` | 用已验证的隔离实验快照副本演练并签名限时持久化镜像 |
| `make qemu` | 启动诊断版，无需签名材料 |
| `make source` | 导出源码包和 SHA-256 到 `dist/` |

## 协作方式

主动寻找更快完成任务的方法；有益时使用 omp 原生 subagent 并行，最多 12 个，无需另行请求许可。明确文件归属，避免重复调查和重叠编辑。未获用户明确要求时不用 Orca worker 替代原生子代理。

## Code Conventions & Common Patterns

- 默认采用最简单的正确实现。只针对实际可能发生的故障做防御性检查。已验证且未变化的内部数据不重复校验，不为不可达状态添加兜底分支。保留外部输入、验签、设备身份、写入和回退所需的安全检查。
- Python 用四空格、`snake_case` 和大写常量。复用 `firmware/__init__.py` 的路径及 `kernel.mtk.require()` 校验前提。外部命令检查退出状态，等待设备用 `time.monotonic()` 设置期限。可替换的依赖通过参数传入，如 `trial_image(path, verify)`。
- 主机构建脚本用 Bash，设备脚本兼容 BusyBox `/bin/sh`。设备端配置用 UCI，瞬时状态写到 `/tmp/rg500l/`，用临时文件加重命名发布。
- LuCI 用 `rpc.declare`、Promise 和 `poll`。操作进行时禁用重复点击。新增 `RG_*` 错误码时同步更新 `session` 和 `status.js` 的中文提示。

## Important Files

- `firmware/config` 是 OpenWrt 配置初值，`firmware/target/config-6.18` 是内核配置，`kernel/ab256.dtsi` 定义分区布局。
- `kernel/sourcekit.py` 按清单导出源码。新增需分发的文件时检查 `selected()` 的匹配规则，未覆盖的加入 `TOP`。
- 实机操作先读 `firmware/INSTALL.md`。沿用 `kernel/trial.py` 和 `firmware/install.py` 的写前检查、上传校验和启动控制保护。写入或 `sync` 失败立即停止，成功后不自动回读目标分区。保留已确认的 B 槽，勿用初装包覆盖已扩容的 A 槽。历史首次确认 A 须人工决定。v2 CLI 已实测升级和同步，LuCI 仍只读；当前 EL2 工作已停止，不据入口存在自行执行在线刷写。

## Runtime/Tooling Preferences

使用 Linux x86_64 普通用户和无空格路径。需要 GNU Make、Python 3.11+、`cryptography`、`dtc` 和 `fdtget`。模拟器用支持 Cortex-A55 的 `qemu-system-aarch64`。设备包使用 OpenWrt 构建树的 APK 工具和同源软件包。完整依赖见 `kernel/README.md`。

## Testing & QA

只保留能发现实际回归的关键测试，覆盖核心行为、已知故障和高风险边界。合并重复用例，删除只检查实现细节或没有有效断言的测试。每次修改只跑能覆盖变更的最小测试集，已通过且未受影响的用例不重跑。

优先用 `python3 -B -m unittest tests.test_install` 这类定向命令。参考 `tests/test_install.py` 用 `unittest.mock.patch` 隔离 ADB 和 NAND，卷表样本复用 `tests/test_persistcheck.py`。

`make test` 是可选的全套离线测试。默认不跑长稳、压测、循环重启或断电演练。网口测试暂停。报告时区分离线、QEMU 和实机结果。
