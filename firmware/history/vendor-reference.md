# V1.21 与旧参考包的差异

本文归档两份同平台二进制包的离线对照。`log/…` 指仓库 `work/firmware/log/…` 下的本机回执。板上功能的验收范围另见[能力矩阵](../COMPARISON.md#能力矩阵)。

V1.21 与旧 6.18.55 OTA 是同一平台的二进制包；同版本号不等于同一构建。完整逐路径摘要与本地回执见 `work/firmware/log/cyber121-package-V121/`（`receipt.md`、`meta.json`、`changes.tsv`）。

| 方面 | V1.21 相对旧 6.18.55 OTA |
| --- | --- |
| 版本与基线 | 内核仍 6.18.55，但 ABI 由 `6.18.55~a95631b6…-r1` 变为 `6.18.55~1af68746…-r1`；OpenWrt SNAPSHOT `t750-main-port5-e4974473dbae` 与构建时间相同。apk 包 509→554：新增 45、7 个版本变化、0 删除。 |
| 驱动与模块 | 旧 177 个 `.ko` 逐字节相同（含 `hw_nat.ko`）；新增 30 个 `.ko`，覆盖 WiFi（ath/ath11k/ath12k、mt792x）、USB 网卡（rtl8152、ax88179）、MHI/QRTR 与 EHCI/xHCI host；`modules.builtin` 仅增 `xhci-pci.ko`。boot 与 LK 内嵌 DTB 均与旧包逐字节相同。 |
| 固件边界 | 两包均不带 MED MCU、MD 分区或独立 SCP 固件；原有 `EthMD32.DSP.bin` 等逐字节相同。新增 59 个 firmware 路径均为 WiFi/NIC；未携带不等于不兼容。LK 三个有效载荷相同，仅 3 个 cert2 尾部不同，不据此下启动结构结论。 |
| USB 角色 | 新增 `/etc/cmodem_usb_mode`（出厂 `auto`）与保存界面；保存只写偏好，RC/EP 在下次启动由 `usb.init` 读取，默认 `auto` 仍按 device 启动。未见实机切换或物理插拔结论。 |
| CModem 与短信 | 五个 CModem 页面重排（导航、卡片、共享 CSS/ucode 外壳）；蜂窝网络概览子页自动刷新 3 s→5 s（手动按钮旧已有）；锁频增加范围校验与全选；AT 终端增加常用查询/超时/键盘操作；短信增加搜索、字数计数与空态，事件按 `instance/revision` 更新，全量补查 300 s、事件轮询仍 3 s。主题与独立 `www/index.html` 未变；状态页两包均不显示存储卡。 |
| 在线升级 | 新增 `luci-app-online-upgrade` 与 `cyber500l-ota`：可选版本、通知、手动升级或回退并保留/清除配置，最终交原 `/sbin/sysupgrade`。新脚本未见创建或调整闪存分区；升级/回退的实际刷写与恢复未实测。 |
| Web 服务与无线 | `uhttpd`/`uhttpd-mod-ubus` 升级并新增同源并发可配置项，配置仅注释变化、监听未变；`wpad` 包标签未变但二进制与 `.text` 变大，新增 802.11be/MLD 配置字符串，未实测，不构成 WiFi7 可用结论。 |
| 基带与 MED | 105 项基带运行集（73 文件、32 链接，含 `ccci_mdinit`、`libccci/libmipc_msg`、`mipc_submonitor`、`ql_*`）逐项相同；MED 十块初始化表 320 B 全同，核对 62 个 AP 函数的 1,983 个直接分支目标均匹配；所查差异与重链接相符，未发现新增 MED 控制流程（并非全内核等价证明）。缺 MCU/MD/SCP、索引 4/bit 15 与 DMA 排空证据，不能推断修复。 |

以上为两个包的离线文件核对；未运行固件程序、未连设备，现机与功能源码未改。

## MED 参考证据

主参考 V1.21 的同套证据覆盖 AP 侧 Image、DTS 与内置 CCCI/DPMAIF；MED 十块初始化表全同，核对的控制函数直接分支目标均匹配，所查差异与重链接相符，未发现新增 MED 控制流程，但并非全内核等价证明。两包均未带 MED MCU 或 MD 分区，这本身不构成不兼容结论。新参考证据见 `log/cyber121-med-t3txHHgV/receipt.md`、`log/cyber121-package-V121/receipt.md`；旧 6.18.55 OTA 及 `log/med500l-*` 保留为历史证据，旧出处 `log/med500l-package-MTRjlj/receipt.md`。
