# RG500L-EU 故障判断与恢复

先核对同机身份、最后一次操作和仍可达的管理入口。当前身份见[实机状态](EL2_FAILURE.md)。本机取证、备份和回执位于 `work/firmware/log/`（下文 `log/…`），不随仓库发布；日志和配置备份可能含设备标识或登录材料，只留在本机私有目录。

## 按现象选择路径

| 观察到的现象 | 可做的事 | 何时停止 |
| --- | --- | --- |
| 序号 36 手动 P1 探测返回超时或管理连接中断 | 保留内核日志，从另一管理口检查启动 ID、WAN、两试验模块、override、PCI 自动绑定及两个域的状态。成功清理后正常管理继续；若清理期限到达，入口会请求一次正常重启。正常启动不会自动装载试验模块。[入口与状态](INSTALL.md#手动-p1-试口) | 清理失败、内核异常或失联即停止绑定，等待可观察的恢复。硬挂可能需要现场物理复位；返回以后验证新启动 ID、配置与联网。 |
| Linux 可登录，设置有误 | 保存启动 ID、槽位、日志及当前配置，必要时仅恢复已核对的配置备份。 | 系统或槽位与预期不符、备份来源不明，停止覆盖配置。 |
| LuCI 或 WAN 失联，USB ADB 仍可用 | 用实际 ADB 序列号读取启动状态、LAN/WAN 地址及日志，分别判断管理和蜂窝问题。 | 设备身份或分区布局不符，停止升级，不补写控制记录。 |
| USB 重枚举，仅见下载口 | 保存 USB 物理端口、枚举和完整会话日志，区分 Preloader、Boot ROM 和 DA。 | 只有枚举或 DA 重启应答时，不能报告 Linux 已返回。 |
| 拒写、写入或同步失败、超时、介质报错，或完全不枚举 | 保存最后阶段、错误码和已有读回。记录供电、连接与本轮工具状态。 | 停止写入。失败可能发生在擦除之后，不补写、反复重启、擦空 misc 或重发被拒任务。进一步恢复按厂商支持的授权流程处理。 |

### USB 协议切换后主机没有管理地址

先用已核实独立可达的有线 LAN 登录（默认 `10.0.0.1`），在**设备**执行 `ubus call rgusb status` 与 `uci show rg_ports`。前者给出已绑定组合、主机连接状态和实际管理地址，后者是期望配置。可在「网络 → USB 接口」恢复默认 ECM、USB ADB 与只读 AT 开启，再用主机核对枚举和 DHCP 地址。LuCI 的普通「保存并应用」支持确认回滚。「USB 联网共享」首次启动默认关闭，保留配置升级沿用旧值。B37 已实测关闭共享后 USB 仍可获取管理租约并访问 `192.168.77.1`，DHCP 不发布默认网关/DNS，USB RA/DHCPv6 停用。[实机状态](EL2_FAILURE.md)

主机提示 USB 节点权限不足时，分别核对已枚举接口、主机访问权限和客户端授权。已登记的 ADB 客户端密钥与原厂设备端认证保持原样。主机角色还需要已核实的 VBUS 供电和接线，本设备模式菜单不切换供电。

## Linux 在线时

以下命令在**电脑**执行，沿用[安装说明](INSTALL.md#只读维护)的本机 `ADB_SERIAL` 和本轮私有目录 `RUN`：

```sh
adb -s "$ADB_SERIAL" shell cat /proc/sys/kernel/random/boot_id > "$RUN/boot-failure.txt"
adb -s "$ADB_SERIAL" shell /rom/usr/sbin/rg-ab status > "$RUN/status-failure.json"
adb -s "$ADB_SERIAL" shell ip addr > "$RUN/addresses-failure.txt"
adb -s "$ADB_SERIAL" shell ubus call network.interface.wan status > "$RUN/wan-failure.json"
adb -s "$ADB_SERIAL" shell logread > "$RUN/logread-failure.txt"
adb -s "$ADB_SERIAL" shell dmesg > "$RUN/dmesg-failure.txt"
```

旧系统可能没有本版 `rg-ab`。保留实际返回的错误及其他可读记录，不上传新管理器制造回执。

**只恢复配置**时，先按安装说明备份现有配置，再确认 `CONFIG_BACKUP` 是本机可信的标准 sysupgrade 配置归档，核对其日期及文件清单。可在 LuCI「系统 → 备份/升级」选择恢复归档，或在电脑逐步执行：

```sh
adb -s "$ADB_SERIAL" push "$CONFIG_BACKUP" /tmp/rg-config-restore.tar.gz
sha256sum "$CONFIG_BACKUP"
adb -s "$ADB_SERIAL" shell sha256sum /tmp/rg-config-restore.tar.gz
```

两端摘要一致并接受覆盖配置后，电脑执行 `adb -s "$ADB_SERIAL" shell /sbin/sysupgrade -r /tmp/rg-config-restore.tar.gz`。恢复会影响管理地址、登录及 APN。按当次安排加载配置并核对实际读值。配置包只恢复其清单内的文件，不能恢复 boot、根卷或启动控制区。

### 同发行选槽后管理连接中断

保留源槽标准备份、目标原检查点、`check-slot` 退出码及唯一一次 `boot-slot` 提交记录。旧 SSH 会话可能跨重启挂起；经有线或 USB 重新认证，核对新启动 ID、ROM、根 MTD、控制字及事务。提交超时且设备未返回时停止写入，记录最后可见阶段和 USB 枚举。

旧用量、前缀或配置不符时，先保存当前槽的新检查点，按[独立槽接续](INSTALL.md#接续独立槽的统计和前缀)处理累计量、逐日记录与 PIO，保留两槽各自配置。序号 34 的配置备份含本地短信归档、配额、统计及 PIO，排除付费待发账本和临时准入。稳定配置不一致时保留两份归档并停止；原 ROM 软件组合见[历史发行](history/releases.md#序号-35-与-34)。

### RTC 与面板

`/sys/bus/spmi/devices/0-04/rtc_status` 的 `before_release` 表示 PMIC 可读但日期早于发行。先核对系统、RTC 绑定与独立可信 UTC；`hwclock -w -u -f /dev/rtc0` 报错即停止 RTC 写操作。暖启动有 `/tmp/rg500l-rtc-applied/receipt` 才能确认 S11 当次从 RTC 向前校时。按键按当前面板策略处理；默认只记录事件，长按日志不能作为配置已重置的证据。

## 同机恢复材料

| 材料 | 本机位置及范围 |
| --- | --- |
| 改造前 AB256 快照 | 原记录在本机 `projects/` 下改造前工程副本的 `firmware/a-only-before/`（目录名含本机私有后缀，不随仓库发布）。21 项包括旧 B 的 16 区、主 Preloader、misc、PMT、lk_a、loader_ext_a，不含 A 的 MTD27/28/29。 |
| 同机原件 | `private/firmware/original/` 含 MTD3/27/28/29/30/40/41/42/49 及配置包。按来源和摘要配对，不将目录视为整机备份。活动 UBIFS 的原始快照不能当作已整理的离线根卷。 |
| 历史 A 恢复分区组 | 本机 `work/firmware/spft-cellular-v6-local/ab-a-repair/`、同级 `ab-a-repair-kernel/` 及 `a-cellular-6/root_ro.sig`。该次经 Preloader v3 写 MTD29 根卷、MTD27 boot、MTD25 LK，随后有启动回执；未写 MTD28。 |
| 历史旧 B 恢复分区组 | 同级 `original-b-ab256/` 和 `original-b-ab256-usb/`。该次经 Boot ROM 写 MTD30–37、12、13、39、42、41、40、38、44 共 16 区；有旧 B 5.15.150 启动及双栈 HTTPS 证据。写这组会替换 B 的系统和配置。 |
| 厂商工具输入 | `private/input/RG500L-EU_OpenWrt_23.05.3_AB256/` 中的 scatter、DA 与 XML，及独立的同机厂商工具、认证材料。布局和输入检查见 [spflash.py](full/spflash.py)。[受限读取模块](abtransport.py) 校验同机 PMT 和四份完整 32 字节控制记录。 |

配置 `BACKUP` 指向原始 21 分区快照，在**电脑离线**执行 `python3 -B -m firmware.abbackup "$BACKUP"`。校验器要求属主为当前用户、目录 0700、文件 0600，且目录仅含固定分区和 `SHA256SUMS`。成功表示这些文件通过同机快照校验；缺项、摘要或权限不符时保留原件，不以其他模组的材料替代。

另有一次在 stock A 上仅恢复同机 `md1img_b`（MTD30）的回执。该工具检查身份、misc、来源、挂载状态、几何和坏块标记后编程并同步；写入时没有自动回读，后续独立读验与备份摘要一致且未新增 ECC。它只证明该次同机 MTD30 恢复，不提供其他分区的写入授权。回执在 `log/el2-reopen-f5_rzkd5/md-restore-n7l0k5tf/`。

序号 31 同机原 B 曾独立启动，覆盖前另存 B31 根区压缩备份 `log/accept-136-xhSmBM60/b31-before.ubi.gz`。其解压后的 MTD42 为 268435456 字节，SHA-256 为 `d7c9cb4fba8e697afb78e1266998635151f79bfe5d0398a134c8514c271eaa98`。此份材料仅覆盖当次根区，boot、根签名和整机恢复另需配对材料。

## MED 临时启动与冷机隔离

本节仅用于历史 `med-peer` 隔离候选及其绑定现场。序号 39 已为持久常驻 MED 日用发行，正常整机软件重启已有实机回执，升级与确认走[标准安装流程](INSTALL.md)；不得对日用 39 重放旧 B38 的 `rearm/restage/restore` 工具或旧控制记录。日用状态与未验范围以[实机记录文首](EL2_FAILURE.md#当前状态)为准，写入或同步失败仍立即停止。

旧候选的冷机隔离、绑定工具与返回前提见[历史 MED 试验恢复说明](history/med-recovery.md)。它们不是日用 39 的操作步骤；不要因历史记录中的“当前”“待恢复”而重放任务。

## 厂商恢复与返回判据

1. 明确本轮是只读取证还是恢复写入。恢复必须先核对同机身份、AB256 PMT、目标槽、获准的分区组、文件来源及摘要，列明保留分区和配置。厂商历史组级完成回执只覆盖对应分区组和接入方式。
2. 电脑记录 USB 物理端口及 `lsusb` 枚举。历史 `0e8d:2000` 为 Preloader 窗口，`0e8d:0003` 为 Boot ROM 窗口；判定 DA 握手须有同一次会话的日志。不要让旧写任务在后台等待捕获设备。
3. 在厂商支持且本轮授权的流程内，先单独读取 PMT 及 misc。核对 PMT 524,288 字节及同机摘要，misc 1,048,576 字节及四份控制记录。全 FF 表示没有有效记录。厂商读任务没有 Linux 的 ECC/坏块计数，缺少时记为未核实。
4. [日志解析器](downloadtrace.py)可在电脑离线运行 `python3 -B -m firmware.downloadtrace "$SESSION"`，其中 `SESSION` 保存同一次运行的 `console.log` 和 `logs/` 内唯一的 `host.log`。它分类握手与任务、识别 DA 重启应答；分区范围须从本次任务和日志核对。`Security deny`、擦除、传输、写入、同步或介质异常出现即停，保留原始日志，不更改厂商保护。
5. 用新的 Linux 启动 ID、内核、实际根卷和槽位确认返回。核对实际系统的控制状态、介质错误、所需管理登录及配置；联网另记真实接口及公网出口。无 Linux 启动回执时保留“未返回”的结果，不能由工具退出码 0 推定恢复成功。

序号 18 拒写前后的两次完整读回支持先擦除、后拒写；较晚的 B 在线回执无法补出中间的恢复步骤。[原始证据与边界](history/field-slot-recovery.md#序号-18-网页升级与拒写)
