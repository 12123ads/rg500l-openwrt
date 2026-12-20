# Repository Guidelines

## Project Overview

本分支（`XZH/stock`，worktree `stock/`）为移远 RG500L-EU（MT6890、1 GiB NAND、AB256）做 500L 出厂 Linux 6.18.55 整套迁移，保留原厂 LK。当前 A 槽 6.18.55 单槽系统已确认，B 槽保留序号 15（6.18.67）回退系统。现状与验收范围见 `README.md`、`firmware/INSTALL.md`。

**本分支不包含、不构建、不引用 6.18.67 自编译内核。** 需要内核、驱动、设备树或原生 OpenWrt 构建的改动去分支 `XZH/wrt`（worktree `wrt/`）。两线只共享 git 历史，不共享代码。

文档只写有证据的事实。结论分为“已通过对应范围验收”“实测失败”“未验收，不列为可用能力”，不得将离线/QEMU 结果写成实机通过，或将未验证写成硬件不支持。

## Architecture & Data Flow

- **固定输入**　`firmware/stock618.py` 只读核验 `private/firmware/reference-500l-6.18.55/ota/` 的固定 OTA（SHA-256 写死），校验 Android 头、来源签名、177 个模块和 LuCI 首页。
- **候选**　`firmware/stockroot.py` 从完整根组装候选树，`firmware/stockmedia.py` 生成 AB256 单槽 UBI 镜像，`firmware/stockboot.py` 处理 boot 与签名，`firmware/stockrelease.py` 产出设备绑定的目录包。
- **写入**　`firmware/stockinstall.py` 在 B 槽已确认的现场执行一次受保护写入（`preflight → apply`），写与 `sync` 全部成功后才变更启动控制。
- **回退**　`firmware/stock/trial.c` 在 A 槽提供 300 秒试启回退与显式确认；`firmware/stockrollback.py` 保护 B 槽启动时不自动重写 A。
- **共享工具**　`kernel/mtk.py`（签名、`check_host`）、`kernel/pack.py`（Android v2 头）、`firmware/ubi.py`、`firmware/squash.py`、`firmware/persistcheck.py`、`firmware/upgrade.py`、`firmware/mtdpolicy.py`。

## Key Directories

- `firmware/stock/` 是设备端资产（`trial.c`、`install.c`、`preinit-mount-root`、`sysupgrade`/`upgraded` 桩）。
- `firmware/qemu.py`、`tree.py`、`toolchain.py` 指向 `work/firmware/sim/linux` 和 `work/firmware/openwrt`，本 worktree 内是指向 `wrt/` 的符号链接。
- `private/`、`work/` 受 `.gitignore` 保护；本线输出（`work/firmware/stock618-migration/` 等）落在 `stock/work/`，与 `wrt/` 隔离。

## Development Commands

在 `stock/` 根目录运行。下列目标只操作主机。

| 命令 | 用途 |
| --- | --- |
| `make help` | 查看全部入口 |
| `make` / `make verify` | 只读核验固定 500L 6.18.55 原包；不编译、不写入设备 |
| `make test` | 本线离线测试；需 staging 工具链的用例无工具链时跳过 |
| `python3 -B -m firmware.stockrelease build <输出目录>` | 生成 A 槽候选包 |
| `python3 -B -m firmware.stockinstall <命令> <批次目录>` | 实机受保护写入；先读 `firmware/INSTALL.md` |

## 协作方式

主动寻找更快完成任务的方法；有益时使用 omp 原生 subagent 并行，最多 12 个，无需另行请求许可。明确文件归属，避免重复调查和重叠编辑。未获用户明确要求时不用 Orca worker 替代原生子代理。

## Code Conventions & Common Patterns

- 默认采用最简单的正确实现。只针对实际可能发生的故障做防御性检查。已验证且未变化的内部数据不重复校验，不为不可达状态添加兜底分支。保留外部输入、验签、设备身份、写入和回退所需的安全检查。
- Python 用四空格、`snake_case` 和大写常量。复用 `firmware/__init__.py` 的路径及 `kernel.mtk.require()` 校验前提。外部命令检查退出状态，等待设备用 `time.monotonic()` 设置期限。
- 设备端 C 和脚本兼容 BusyBox `/bin/sh`；瞬时状态写到 `/tmp/`，用临时文件加重命名发布。
- 不要从 `wrt/` 复制 6.18.67 模块过来"借用"；缺什么就在本线写最小实现。

## Important Files

- `firmware/stock618.py` 固定输入与指纹；改动 OTA 或期望摘要必须同步 `tests/test_stock618.py`。
- `firmware/stockinstall.py` 是唯一写设备的入口，`observe` 只读、其余子命令会连设备；写与 `sync` 失败立即停止，成功后不自动回读目标分区。
- `firmware/stockrollback.py` 保护已确认的 B 槽；不得解除保护后让旧系统重写 A。
- `kernel/ab256.dtsi` 定义分区布局，`mtdpolicy.geometry()` 按固定摘要读取。
- 实机操作先读 `firmware/INSTALL.md`。没有新授权时不执行确认、切槽、恢复或重放历史命令。

## Runtime/Tooling Preferences

使用 Linux x86_64 普通用户和无空格路径。需要 GNU Make、Python 3.11+、`cryptography`、`unsquashfs4`/`mkfs.ubifs`/`ubinize`（来自 OpenWrt staging，或 PATH）。编译设备端 C 用 OpenWrt 的 `aarch64-openwrt-linux-gcc`。QEMU 验收用 `qemu-system-aarch64`。

## Testing & QA

只保留能发现实际回归的关键测试。每次修改只跑能覆盖变更的最小测试集，已通过且未受影响的用例不重跑。

优先用 `python3 -B -m unittest tests.test_stockinstall` 这类定向命令。`tests/test_stockmedia.py`、`tests/test_stockrelease.py` 依赖 `work/firmware/stock618-migration/` 的实机证据和 QEMU 内核树，缺材料时跳过。默认不跑长稳、压标、循环重启或断电演练。报告时区分离线、QEMU 和实机结果。
