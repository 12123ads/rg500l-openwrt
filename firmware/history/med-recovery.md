# 历史 MED 隔离试验的恢复前提

本节只适用于历史 `med-peer` 候选及其当次绑定现场，不适用于常驻 MED 日用 39。旧任务和控制记录不得重放；任何新实机操作仍需本轮明确授权与新的前提核对。当前系统见[实机状态](../EL2_FAILURE.md#当前状态)，日常恢复见[恢复指南](../RECOVERY.md)。`log/…` 均指仓库本机 `work/firmware/log/…`，原始材料不随源码发布。

**重启修正版的新增实测范围：** `cc5eec46…` 候选已在用户明确授权下通过一次标准整机软件重启，无断电返回 A38。旧版本的 `-EPERM` 是试验内核禁令，不是平台复位失败；禁止在服务全部停止后重发同一请求。新版仍保留标准权限检查。一次性 B 试验正常重启后，LK 可自动选择 A，A retry 可为 1；必须以新 boot ID、实际根卷、四份控制及启动日志判断，不能只等待固定 USB 串号或要求 A retry 必为 0。此结论不授权任意旧镜像的暖退出，也不证明运行中 DMA 内存可以回收。

诊断期间保留已写入的 MED 候选时，可使用绑定到实际返回 A boot 的 `rearm`，仅提交四份启动控制、不重新读写固件分区。若需更新候选，只用同样绑定的 `restage` 写 B40，根卷与根签名保持不动；压缩输入及完整原始摘要必须先通过，擦写或同步失败后不重试、不继续 rearm。原有 stage/arm 回执和返回材料须保留，禁止用这些入口伪造原 B38 已还原的记录。

A38 实机曾发出一次正常 ADB bootloader 请求。原 USB 口 20 秒内未枚举 fastboot，最后呈现 `0e8d:2000` 的两个 CDC ACM 接口。又等候 75 秒仍未见原 ADB。用户确认切断所有供电（含 USB）再正常上电后，原口返回 A38 direct。该次未加载 MED。旧 dist RAM 镜像缺少 MED 选择条件。`log/med-cold-AueL2eVo/probe-receipt.md` · `log/med-cold-AueL2eVo/historical-ram.json`

**历史隔离 B 流程已迁移至 A38，已有一次有界 MED 收包及完整断电返回、还原的实机回执。** 本轮通过双栈 HTTPS 正文和 8 MiB 限量收包；冷回 A 后还原 B42/B40、原控制及 S99，日常 direct 联网检查通过。此结果不证明长稳、热重启安全或后续任意现场可恢复。`log/med-warm-entry-z_dulx1x/med-dual-stack-data.json` · `log/med-warm-entry-z_dulx1x/med-bounded-download-get.json` · `log/med-warm-entry-z_dulx1x/final-recovery-checks.json` 旧流程在保留 A 的情况下试用未确认的 B，曾收到 MED 握手，并在人工断电后返回当时的 A 6.18.55。序号 27 的镜像回执及旧 A 的返回记录只覆盖对应现场。新候选沿用签名 B38 的只读根与根签名，系统区部署只写 `boot_b`（MTD40）。返回后依次恢复原 B42（含 UBIFS 配置卷）、B40。B41 始终只读。现场须先取得当前同机 B40/41/42、完整 misc 和 A 的标准配置备份。`log/med-field-9160kha2/deployment.json` · `log/med-path-yih75d84/power-return-verified.json` · `log/med-port-UTXYLuWK/recovery-pair.json` · `log/med-peer-build-x5tgx0ff/signed-output-check.json`

另有两个独立的 MTD3 提交阶段。B40 同步成功后才能安排 B 的最后一次未确认启动，A 保留成功位。冷回 A 并恢复 B42/B40 后才能提交原控制。四副本各自写入、同步，不具跨块掉电原子性，成功回执也不证明 NAND 掉电耐久。任何写入或同步失败即停。A 的 S99 启用状态须在写前记录，原本启用则临时暂停，原本关闭则保持关闭，收尾恢复原状态。B 试验内核只允许 B42 写，不确认自己或同步 A。`log/med-peer-build-x5tgx0ff/FIELD.md`

试验须在用户能实际切断所有供电及 USB 时进行。进入 B 前须处于已核实未运行 MED 的日常 direct A；安排 B 的最后一次尝试后，用正常 Linux 重启进入，候选仍须实读四份 `0e0001000f060000` 才能继续。普通冷上电会保留计数 5，不满足该准入条件，不能替代进入时的正常重启。MED 退出必须完整断开所有供电及 USB，隔离旧 DMA 内存；发布 MED 前须通过实机看门狗停止读回。A 为同发行修复产生的可信 `confirmed/standby` 时，专用工具沿用正常 seed 校验和 `check-slot`，不伪造镜像完成回执。本轮已取得候选实际状态、接收快照和有界收包证据；另一次有界补测已覆盖每族 1 MiB 上行、正常 PDP 重拨和拨号会话进程异常退出后的自动恢复；持续吞吐、基带或 MED 硬件异常恢复、长稳和热重启安全仍未验收，详见能力对照。试验使用新 RAM upper 时 USB 序列可能变化。新绑定的 `observe` 按原物理口发现唯一管理连接，再核同机身份、绑定的 kernel/root/preinit 摘要、启动 ID、MTD42 和四份最后尝试控制；不再仅等待日常系统的旧串号。恢复写入仍使用原日常系统的串号及本轮绑定，不随试验串号变化。`log/med-dma-contract-9YjLnyX6/receipt.md` · [MED 实验边界](med-bringup.md)
