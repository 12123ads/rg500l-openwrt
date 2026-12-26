# 隔离 B 的整机重启与内建 VUSB 镜像

本文为历史现场记录。设备当前状态见[实机状态](../EL2_FAILURE.md)。文中 `log/…` 均指仓库根目录下的 `work/firmware/log/…`。

## 整机软件重启

**MED 整机重启失联的直接原因已定位并修正，标准整机软件重启已实测成功。** 旧隔离补丁在 `kernel/reboot.c` 对所有 `RESTART/RESTART2` 返回 `-EPERM`；procd 先停服务、最后重启被拒绝，因此旧实验从未进入平台复位，不能作为 DMA 或新内核启动失败的证据。本轮分别完成基带服务停止、网口关闭和卸载并保持 USB 可用，直接重启也捕获 `Operation not permitted`；随后移除该试验禁令，保留 Linux 原有权限和参数检查，重建并独立验签候选 `cc5eec46735e64289e6c11a33ebe3d4385135cdcd8b6c96225fd365f3f11414b`。

仅更新 B40，未覆盖 B41/B42 或 A。修正版 boot `82f11143-3c58-46a1-8a38-d18d7236472d` 上通过标准 `ubus call system reboot` 不拔电返回 A38，取得新 boot `c0f7da54-8826-4e3b-8a94-cc33754fc416`、根 MTD29、控制 `0f0101000e060000`、MD READY。pstore 保留 SIGTERM/SIGKILL、procd reboot 和内核 `Restarting system`，新启动无严重内核错误。LK 的 A retry=1 是正常暖返回计数；观察器先前要求为 0 的断言已按既有控制规范修正，没有重复提交重启。11 项定向测试通过，其中实际 syscall C 夹具验证授权重启、权限/参数拒绝，并证明重新插入旧禁令会失败。之后仅改控制再次进入修正版 MED，未还原 B38；最终 B boot `a88e4d78-14b8-436a-8ab2-ba61926b81fc`，MED logger-done/fault=none、MD READY、WAN 在线、内建 USB/ADB 正常。A 保留，仍是隔离 B 运行方式，未转换日常持久发行。`log/med-warm-accept-rz5ossmt/current-med.json`

单次整机重启通过不外推为驱动卸载时释放 DMA 内存、长稳或普通持久发行已默认启用。`log/med-warm-accept-rz5ossmt/fixed-reboot/complete.json` · `log/med-warm-accept-rz5ossmt/fixed-reboot/returned-pstore.txt` · `log/med-warm-accept-rz5ossmt/reboot-denial-confirmed.json`

**用户已拔电重启并恢复管理，继续 MED 排查，不回退 B。** 当前 A38 boot `c52038bb-9a1a-4c1a-a222-3d92f29fead6`、根 MTD29、控制 `0f0001000e060000`，B 上完整 MED 候选保留，`restore/finish/resume` 均未提交。已保存本次启动日志；冷断电后的 pstore 为空，不能补出上次关机日志。

**修正上次重启实验的时间线解释：没有观察到新的系统启动。** 串号 `025475b17abb` 属于原 MED boot `2bcc7885…`，在重启请求前 89.717 秒就已枚举；重启前内核日志也记录同一 USB MAC。请求后仅见网口掉线，没有新的 USB 枚举或 Linux boot ID。因此原记录“重新枚举新串号”错误；目前只能判定关机/最终复位未完成，不能把它当成重启后 DMA 损坏或 A/B 启动失败的证据。下一步取关机阶段日志，不重复收发基线。`log/med-warm-accept-rz5ossmt/reboot-chronology-correction.json` · `log/med-warm-accept-rz5ossmt/resumed-cold-return.json`

**用户要求暂停，后台只读启动观察已取消；等待用户返回后再继续。** 未追加重启、切槽或还原写入，B 上完整 MED 候选保留。最后一次检查中管理口失联，暖重启问题未解决；不能把任务暂停或待办移出执行队列标成 MED 验收完成。`log/med-warm-accept-rz5ossmt/paused.json`

**已按用户明确授权执行一次 MED 整机软件重启，随后管理口失联；未回退 B 候选。** 本轮 `log/med-warm-accept-rz5ossmt/` 从确认的 A38 进入完整 MED 候选，试验 boot `2bcc7885-887a-419e-a071-b92575ec4265`。重启前 MD READY、MED logger-done/fault=none、WAN 在线，Linux reboot mode 为 `cold`；仅提交一次标准 `ubus call system reboot`，命令退出 0，没有物理断电。最初观察器错误地只等待旧 A 串号，150 秒超时；实际原口重新枚举了串号 `025475b17abb`，但随后 ADB shell 超时/closed，未取得其启动 ID 或槽位，不能宣称成功返回 A 或 B。有线链路随后掉线，USB 网络无 carrier；AT 收到启动 URC，但新查询无回复。主机 ADB 服务重启未恢复，单次 USB 连接层复位返回 ENODEV，之后仍无 ADB。

复用的是上一轮刚还原且有绑定回执的 B38 返回材料，未重读整份 B 固件；本轮 `restore/finish/resume` 均未提交，B 上 MED 候选保留。已准备只读的实际串号发现及启动日志观察器，等待实际断电恢复管理，不自动还原分区。此结果是正常整机重启实验未通过，尚不能单凭现象认定 DMA 为根因；先前基带停启及收发的通过范围不变。`log/med-warm-accept-rz5ossmt/authorization.json` · `log/med-warm-accept-rz5ossmt/warm-reboot-failure.json` · `log/med-warm-accept-rz5ossmt/host-reboot-events.txt`

## 内建 VUSB 镜像

**用户已确认本次完整断电，本轮 B38、原启动控制和自动维护已还原。** 返回 boot `b886868a-e5e7-4a3e-98e3-58048ac54703`，根 MTD29，绑定工具的 `restore/finish/resume` 均完成，B42/B40 已同步、四份控制恢复 `0f0001000e000100`，A S99 已启用；未回读目标固件。当前同次 A38 启动仍标记 `recovery / standby / verified`，WAN 在线。按用户要求，不再为重复基线切槽或重启；接下来集中核对 MED 整机停止流程。完整镜像的两次基带自动恢复验收仍有效，整机暖重启未验收。`log/med-complete-n5wlu36u/cold-return-confirmed.json` · `log/med-complete-n5wlu36u/restored-firmware-control.json` · `log/med-complete-n5wlu36u/restoration-held.json`

**完整镜像试验后已观察到 A38 返回，尚待本次完整断电的实际确认，未开始还原写入。** 新 boot `b886868a-e5e7-4a3e-98e3-58048ac54703`，Linux 6.18.67、根 MTD29、`recovery / standby / verified`，控制 `0f0001000e060000`，无 MED 试验节点；只读复核与观察器回执一致。尚未收到用户对这一次全部供电和 USB 断开至少 10 秒的确认，不以枚举和新 boot 代替该前提。`restore/finish/resume` 三项本轮请求均不存在，A S99 和原 B38 仍待收尾恢复。`log/med-complete-n5wlu36u/return-awaiting-confirmation.json` · `log/med-complete-n5wlu36u/return-arrival.json`

**完整内建 VUSB 的 MED 镜像现已实机启动，尚未完成整机暖重启及最终日常部署。** 本轮目录 `log/med-complete-n5wlu36u/`，候选摘要 `42727f81c5a3274a541321d8d06116c26a42cf6c6d89260ab2d2ce8371e57091`，当前隔离 B boot `699841cd-5f20-4a5b-99dd-0c80f9f0e48c`。USB/ADB 由内建驱动直接上线，VUSB 3.0 V enabled，无临时模块；同机身份、MTD42、最终尝试控制和 kernel/root/preinit 绑定核对通过。两次正常基带重启均在同一 boot 内完成，RIL/netd、WAN 自动恢复；双栈正文和 256 KiB 上传回显已验证。第二轮第一次有线 IPv4 上传连接曾在 3 秒超时；保留失败回执，随后单独核对目标可达并完成上传，不重复基带重启。IPv6 上传仍是保持 TLS 校验的有线 SSH 转发到固定 IPv6 WAN 目标，不等于电脑默认 IPv6 路由验收。

整机退出仍受硬件定义缺失阻塞：本轮关机代码检查未发现 `device_shutdown` 提前释放 MED/DPMAIF 内存，但保留分配并不能证明 TOPRGU/WDT 复位覆盖 FDMA/MDMA 或完成在途写入。当前源码/设备树没有 MT6890 复位域映射，未借用其他 SoC 位号或修改停止判据。尚未发出整机暖重启，A38 与本轮 B38 返回备份保留，A S99 为试验暂停；当前 MED、WAN 与 ADB 在线。完整默认启用和日常还原均未标为完成。`log/med-complete-n5wlu36u/progress.json` · `log/med-complete-n5wlu36u/builtin-startup.json` · `log/med-complete-n5wlu36u/complete-image-acceptance.json`
