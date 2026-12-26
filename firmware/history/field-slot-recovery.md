# 槽位恢复与 misc 拒写

本文为历史现场记录。设备当前状态见[实机状态](../EL2_FAILURE.md)。文中 `log/…` 均指仓库根目录下的 `work/firmware/log/…`。

## B38 返回与 misc 拒写

**2026-12-25 17:30 起，同机已实际返回 B38 日常 direct，保持 B 在线排查 A。** 启动 ID `1d91c538-53a9-48e2-b017-c8e0a58c0bfc`，Linux 6.18.67，`bootslot=b`、`action=ab-b`、根 MTD42；序号 38、批次 `8762b30ebcc98de6a06441bf19a8e275`，`confirmed / complete / verified`，控制字 `0e0001000f000100`。WAN 为 `ccmni1`，IPv4/IPv6 的 HTTPS spider 请求与本机首页请求均成功；保持同一启动，未进行吞吐或长期验收。此前一次 B 分区只读捕获在设置串口时以 `errno 19 / No such device` 退出，未进入 DA；下一次捕获在启动扫描器前发现正常 USB/ADB，因而没有运行。此期间没有新增下载写入或软件重启。`log/med-onsite-TaoF6RYu/linux-return-identity.json` · `log/med-onsite-TaoF6RYu/b38-network-verification.json`

B38 本次启动的 `transaction.json` 记录 `purpose=repair`、`source=b`、`target=a`、`phase=complete`，boot ID 与当前相同，S99 退出 0。代码在对端重试计数超过 3 时执行全分区组修复，因此 A 的故障前现场已经被这次自动修复改变；不能把当前 A 当成写前原样。MTD3、27、28、29、40、41、42 的 ECC 失败、纠正位和坏块计数均为 0。当前 B 有 126 个基础包，modem r9、WebUI r10，尚未恢复试验前 A 上的 40 个附加包及 modem r13/WebUI r17；9 项稳定摘要中 6 项相同，firewall、uhttpd、luci 三项不同。原 A 标准配置备份与本轮 B38 原始快照仍保留。A 独立启动尚未再次验收，旧的本轮 field 恢复/选槽任务不能重放。`log/med-onsite-TaoF6RYu/b38-repair-evidence.json` · `log/med-onsite-TaoF6RYu/b38-packages.txt` · `log/med-onsite-TaoF6RYu/b38-stable.sha256`

**A 循环启动的明确源码拦截条件：** 拒写后读到的 `0f00010000000100` 表示 A 优先级 15、B 优先级 0。当前 [早期 PID1](../nand/persistboot.c) 的 `check_control()` 要求活动槽优先级 15、对端 14；在挂载根卷和启动管理服务之前，这个状态便会失败，`fail()` 随后请求重启。[preinit](../nand/01_rg500l_ab) 也不接受这组控制状态。该恢复态兼容性缺口与本轮重复 Preloader 现象相符；没有故障 A 的启动日志，不能据此认定它是唯一原因，更不能将它当成最初 MED 候选未返回的根因。现在控制记录已经变化且 A 已被 B 修复，后续须按新的现场重新验收。

**2026-12-25 17:15–17:18（UTC+8），一次普通上电观察仍未取得 Linux/ADB。** 下载读取进程已结束后，仅运行宿主被动 USB/ADB 监听。150 秒窗口内，原口记录 8 次 `0e8d:2000` 接入，相邻接入约隔 14 秒，每次约 1 秒后断开；ADB 始终未出现。监听未发送重启、下载或配置写入命令，已正常退出。该现象与重复启动相符，但没有设备启动日志，尚不能确定具体失败阶段。已要求停止继续反复上电；A38、B38、S99 和联网恢复均未验收。`log/med-onsite-TaoF6RYu/normal-return-after-denial.json`

**2026-12-25 17:12（UTC+8），拒写后的独立只读检查成功，系统恢复仍未完成。** 原口 Preloader v3 返回匹配同机基准的 524,288 字节 PMT，以及完整 1,048,576 字节 misc。四份控制字均为 `0f00010000000100`，头部一致、非全 FF；misc 摘要为 `73af9428a61b0ac664f3e2b6ab8a00553646603020568ffbb6f256a0dad47a53`，除四份控制字段外与试验前完整备份相同。该内容与 12 月 16 日旧 A-only 启动后的历史读回相同，不等于 A38 已恢复；当前早期引导源码要求对端优先级为 14，此处 B 为 0，不满足该条件。此次记录不能确定控制由哪个启动阶段重建。读取使用当前普通用户已有的串口访问权限，未提权、未修改权限或沙箱；任务只读 PMT/misc，退出 0，无 REBOOT，无新增写入。未取得 Linux 启动、S99 或联网回执，原备份继续保留。`log/med-onsite-TaoF6RYu/vendor-read-after-denial/readback.json` · `log/med-onsite-TaoF6RYu/vendor-read-after-denial/usb-events.json` · `log/med-onsite-TaoF6RYu/vendor-read-after-denial/current-user-check.json`

**2026-12-25 16:53（UTC+8），下载口恢复失败，尚未确认返回 A38。** 本次正常厂商任务只指定原 B38 `boot_b` 和试验前完整 `misc`。原口 Preloader v3 连接及 DA 进入成功；host 日志记录 6,522,496 字节 boot 传输结束，随后进入 misc 阶段，先报告擦除进度，再记录 1,048,576 字节传输结束，最后返回 `Security deny for [misc]`，进程退出 1。整个写命令未成功完成，不能据传输结束断言 boot 已正确落盘，也不能断言 misc 保持原值。该次拒写刚结束时 misc 内容尚未读回；此前 16:47 的 PMT/misc 回执不代表这次写入后的状态。任务没有 REBOOT，之后未重试写入；原始备份与失败日志保留。`log/med-onsite-TaoF6RYu/vendor-restore-1/failure-summary.json` · `log/med-onsite-TaoF6RYu/vendor-restore-1/console.log` · `log/med-onsite-TaoF6RYu/vendor-restore-1/usb-events.json`

**2026-12-25，隔离 B 槽 MED 实测两次完整断电上电后，仍未确认设备返回 A38。** 试验从已确认的 A38 开始，已保存 A 的计量检查点和标准配置备份，以及完整的 MTD3、B40、B41、B42 快照（共 290 MiB）。A 的 S99 原本启用，试验前已临时停用。候选只写入 B40 并完成同步。随后独立提交四份 misc 控制记录，副本 3、2、1、0 均取得写入和同步回执。提交前实读为 `0f0001000e000100`，提交后预期为 `0e0001000f050000`，写后未回读控制字。`log/med-onsite-TaoF6RYu/backup-check.json` · `log/med-onsite-TaoF6RYu/field/protect.complete.json` · `log/med-onsite-TaoF6RYu/field/stage.complete.json` · `log/med-onsite-TaoF6RYu/field/arm.complete.json`

用户确认首次断开全部供电与 USB 并重新上电。从记录确认到最后一次采样为 150.11 秒，46 次采样均未见原 USB 口 `1-11` 枚举 VID/PID，也未见 ADB。没有取得 B 的启动身份、MED 状态或收包快照，未发起流量探测。`log/med-onsite-TaoF6RYu/first-cold-ack.json` · `log/med-onsite-TaoF6RYu/b-window-ended.json`

用户已确认第二次断开全部供电与 USB 并重新上电。从记录确认到最后一次采样为 89.008 秒，46 次采样均未见原口 USB 或 ADB。电脑随后枚举所有 USB 口，也未见同机管理口。当时槽位、四份控制、S99 和联网状态均未确认。`restore`、`finish`、`resume` 均未执行。原 B38 完整备份和本次绑定的现场工具保留在电脑上。`log/med-onsite-TaoF6RYu/second-cold-ack.json` · `log/med-onsite-TaoF6RYu/return-window-ended.json` · `log/med-onsite-TaoF6RYu/return-host-topology.json`

**随后通过原口 Preloader v3 成功读回 PMT 和完整 misc，未附带重启或写入。** PMT 为 524,288 字节，摘要与同机 AB256 基准一致；misc 为 1,048,576 字节，四份记录相同，控制字均为 `0e0001000f050000`，仍是安排试验时的值。除四份控制字段外，内容与试验前完整备份逐字节相同。未观察到预期的尝试计数更新，不能据此确定启动停在哪一阶段。该次只读结束时正常 Linux/ADB 尚未返回，恢复写入尚未执行。宿主内核日志另确认北京时间 16:17:54 和 16:24:02 曾短暂枚举 `0e8d:2000`；这些事件发生在上述轮询窗口之外。随后据此准备了只写原 B38 boot 和原 misc 的任务，其实际拒写结果见文首；该任务未指定 A 系统分区、B41 或 B42。\
`log/med-onsite-TaoF6RYu/vendor-read-3/readback.json` · `log/med-onsite-TaoF6RYu/vendor-read-3/console.log` · `log/med-onsite-TaoF6RYu/usb-history.json`

## 序号 18 网页升级与拒写

序号 18 的 B 首启曾同步覆盖旧 stock A。随后从 B 的标准 LuCI 提交保留配置升级，重启后 USB/SSH 未返回。拒写前四份控制记录均为 `0f0400000e000100`，A 优先待确认，B 保留成功位。厂商 DA 对 misc 报告擦除完成，随后返回 `Security deny for [misc]`（退出 1）。再次读取的完整 1,048,576 字节均为 FF，SHA-256 为 `f5fb04aa5b882706b9309e885f19477261336ef76a150c3b4d3489dfac3953ec`。`log/standard-upgrade-fa9akvmg/` · `log/upgrade-recovery-_dwuc0w3/session-4/` · `log/boot-recovery-ewrz0c2f/read/`

后来独立观察到序号 18 B 在线。缺少由全 FF 恢复到有效控制记录的过程，也缺当次网页升级后 A 的启动证据。历史 B 成功位和较晚的 B 在线均不足以证明自动回退，当前材料不能据此还原操作步骤。`log/recovered-b-4ca5b9d2/` · [恢复材料与停止条件](../RECOVERY.md)
