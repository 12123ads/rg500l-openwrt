# MED 实验边界

本文记录序号 39 日用发行之前的 MED 隔离候选，验收只覆盖所列镜像、启动和测试窗口。`log/…` 指仓库 `work/firmware/log/…` 下的本机回执。日用发行与当前实机状态见[实机记录文首](../EL2_FAILURE.md#当前状态)。

## 旧参考的启动、收包与停止路径

以下启动、收包与停止条目来自旧 6.18.55 参考和既有实测，保留原出处，不随主参考切换改写。 [V1.21 与旧参考包的差异](vendor-reference.md)

启动路径按该调用链对齐：MED 平台设备作为流式 DMA 提供者并保留已发布映射，Ethernet 保留 FE 寄存器、时钟与锁引用；只接受启用的 core 0，IPI28 先发 op9、随后 IPI22 走调度 logger 工作项且不依赖 9/29，提前的 logger 完成被保留。`log/med500l-startup-wGQJnsCp/receipt.json`

收包路径：末片 frag 先补入 FIFO2 再交付 skb，head 补成功后才归还当前 PIT；低内存重试不重复交付已完成的包；MSG 校验结果仅在 checksum 位为零时标记，并保留到 CCMNI 网络接收入口，direct 路径不变。`log/med500l-rx-INdcfcTj/receipt.md`

故障与停止：精确 5/5 立即毒化 link、同拍 RX 不派发，并经 FSM 处理；强停请求随命令完成清理，停止路径配对持有和释放唤醒源；只有尚未写门铃且仍忙时重试（至多 11 次），5/5 不构成成功 ACK，且仅在 MD1 READY 且无已投递 STOP 时发 0x700。`log/med500l-lifecycle-X83TyvFJ/receipt.md`

## 隔离 B 的双栈收发、重拨与 PPE

上述修改已通过定向离线用例及 12 个 AArch64 对象变体编译。随后按历史隔离 B 流程构建了独立的 A38 `med-peer` 候选。B40 成品为 6,542,976 B，SHA-256 为 `05a3560247e646eb01c460f579f573db77ae56251d26ce8bef241f7d8788e6ab`，已通过主机端镜像验证和原机维护公钥的清单验签。原 B38 逻辑根与 B41 根签名继续使用，部署仅写 B40，冷回 A 后恢复 B42、B40。内核产物的 12 项定向检查与维护工具的 8 项定向检查通过。本轮已有实机启动与有界收包记录，范围见下段。`log/med-peer-kernel-a38/artifact-check.json` · `log/med-peer-build-x5tgx0ff/signed-output-check.json` · `log/med-peer-build-x5tgx0ff/reviewed-field-tests.txt` · `log/med-peer-build-x5tgx0ff/final-resume-and-busy.txt`

2026-12-25，同一 `med-peer` 启动上，MED 达到 `logger-done`、`fault=none`；IPv4/IPv6 HTTPS 正文各收 17,143 字节，另完成本机截断至 8 MiB 的正常 GET，接收、转换、消费与归还计数推进，结束仍无 MED fault。限量 GET 的管道主动关闭导致 Broken pipe，不作为完整文件下载成功。用户完整断电后返回 A，已还原原 B38 根卷/boot、控制和 S99，日常 direct 的双栈检查通过。该次仅为基本功能与有界收包验收，不证明上行吞吐、重拨、异常恢复、长稳或 HNAT。`log/med-warm-entry-z_dulx1x/med-live-discovery.json` · `log/med-warm-entry-z_dulx1x/med-dual-stack-data.json` · `log/med-warm-entry-z_dulx1x/med-bounded-download-get.json` · `log/med-warm-entry-z_dulx1x/final-recovery-checks.json`

随后另一独立 MED 启动补测通过：curl 在试验 RAM upper 中执行，IPv4/IPv6 各两次 512 KiB POST，服务器逐次确认完整接收，每族合计 1 MiB；一次正常 PDP 重拨、一次空闲拨号会话进程 SIGKILL 后的自动恢复均重新取得双栈正文，基带代次和 LAN 接口编号不变，MED 无 fault。这里的异常恢复仅指用户态 WAN 会话退出，不涵盖 MD/MED 硬件异常。大块 uclient POST 失败和另一测速端点 403 的原始记录保留，独立 curl 成功不能锁定客户端失败的唯一根因。该轮已由用户确认完整断电返回 A，依次还原 B42/B40、原控制及 S99；日常 A 的双栈联网、配置和软件基线检查通过，还原后未再次独立启动 B。当前身份见[实机状态文首](../EL2_FAILURE.md#当前状态)，收尾回执为 `log/med-remaining-g9d6bfms/final-recovery-checks.json`。`log/med-remaining-g9d6bfms/bounded-acceptance.json` · `log/med-remaining-g9d6bfms/curl-confirmed-upload.json` · `log/med-remaining-g9d6bfms/redial-accepted.json` · `log/med-remaining-g9d6bfms/session-loss-actual.json`

后续对原厂 5.15.150 和 500L V1.21 的 TX/停止指令独立复核，保留两者“门铃写前失败可退回、写后已提交不能撤销映射”的语义。源码已修复 MED 故障或冻结与最后一次门铃写入之间的竞态，并唤醒满环等待者；11 项发送/停止定向检查、provider 的 13 个场景以及 MED/direct 共四个 ARM64 对象编译通过。已为此修正重新链接并签发隔离候选，原机维护公钥独立验签通过，生产校验器仍拒绝该试验镜像。新 boot 摘要为 `ad352584fe3f810029c7a349ac9f7a21d27bcd0767f97b8dcd15193292ce2078`；本轮已独立启动此新候选，电脑经有线 LAN 完成 IPv4/IPv6 各 8 MiB 下载和 512 KiB 上传，服务器确认上传字节数。与测试连接匹配的两个地址族均取得 PPE 双向硬件计数推进，discarded 未增长，MED 无 fault。另完成 PPE 关闭/开启短窗对照并恢复原值，尚不能据短窗量化持续吞吐或加速收益；没有注入硬件故障或验证热重启。该轮完整断电返回 A 后，已还原 B38、控制与自动维护服务，四项联网检查通过；当前身份见[实机状态文首](../EL2_FAILURE.md#当前状态)。原始转发证据为 `log/med-completion-G8nysR/field-run/forwarding-summary.json`，完整收尾为 `log/med-completion-G8nysR/field-run/completion.json`，离线签发时的记录为 `log/med-completion-G8nysR/completion.json`。该次已测候选保留 `rg500l,ppe-forward`，FE lease 不整体阻断 LAN；direct/PPE 的历史成绩不计为 MED/PPE 转发成绩。`log/med-tx-stop-QtUpTr6q/receipt.md`

## 正常基带停启与整机软件重启

原生停启候选 `e91d896e33c28a3f9d8ff08e4d379719d67ba3a1b68f130a0c65a6d388cc675a` 在隔离 B 完成首次正常基带重启：MED 核心重新 ready、logger 完成新一轮握手；原生 FE 映射保持，未把会话重启当作最终 DMA 回收。初始双栈正文和有线 256 KiB 上传通过；重启后拨号需单独恢复 RIL/netd，随后双栈收发通过。源码监督脚本已增加 FSD 代次变化后的 RIL/netd 重建，26 项定向测试通过。第二次未先撤销 WAN 的正常基带重启报 `MD_BOOT_HS1_FAIL`，MED 当时仍为 `logger-done / fault=none`，该次自动恢复未能验收。两次测试的 WAN 前提不同，尚不能判定是重复次数还是在途会话导致失败；不宣称可稳定重复停启或默认启用。退出与还原记录见[实机记录](../EL2_FAILURE.md)。`log/med-stock618-_yv7s_yk/native-test/acceptance-partial.json`

补齐原厂 PMIF-P 三路启动供电及客户端代次恢复后，隔离候选 `d7f41d8d…` 已在同一系统启动内完成两次正常基带重启，两次均自动恢复 RIL/netd、WAN、双栈正文下载与有线 IPv4 上传；第二次后完成 IPv6 256 KiB 服务器完整回显验证（有线 SSH 转发至固定 IPv6 WAN 目标，非电脑默认 IPv6 路由验收）。每次 MD 上电前均重新设置、同步并读回 825000/825000/700000 µV 的 P 侧选择值。不能用 M 侧电压监测替代 P 侧供应者。新增 regulator 依赖暴露的 USB VUSB 供应者缺失已有实际驱动修正，并已通过绑定当前内核的模块恢复实际 USB/ADB；包含该驱动的完整候选 `42727f81…` 已从未运行 MED 的 A38 进入隔离 B，内建 USB/ADB 直接上线，并完成两次自动基带恢复及双栈载荷核验；第二轮一次 IPv4 上传连接超时已保留，随后独立检查目标可达并完成传输。该次完整镜像首次启动不等于 MED 整机暖重启验收。该阶段两次基带停启不证明整机暖重启、最终 DMA 回收或长稳，当时未默认启用 MED。`log/med-rail-start-y3b1fv7u/two-cycle-result.json` · `log/med-complete-n5wlu36u/complete-image-acceptance.json`

旧修正版候选 `cc5eec46…` 已通过一次标准整机软件重启：MED 就绪时执行 `ubus call system reboot`，无断电返回保留的 A38，pstore 记录完整 procd 退出和内核 `Restarting system`，新 boot 与 MD READY 均实读确认。此前“暖重启失联”源于试验补丁自己拒绝 reboot 系统调用，旧串号也被误当成新启动；这两项已修正。该验收不等于运行中卸载 MED、释放 DMA 映射或长稳已通过。该阶段 B 上修正版保留，随后已由日用 39 替换。`log/med-warm-accept-rz5ossmt/fixed-reboot/complete.json`

## 历史断言与 DMA 排空边界

历史实机在 MED 握手后出现断言，前移 FE 初始化后仍未完成蜂窝传输。故障启动的 raw PIT 生产、SSR1 raw 完成、转换 PIT 生产游标分别为 23、4、4。`med.c:1386` 是通用 EXCEP 扫描发现 bit 15 后的断言；FIFO2 软件映射越界对应 NOTIF bit 30，该次 NOTIF 为零，EXCEP15 不能归因为 NOTIF30。定位故障事务还缺同次启动 raw PIT 索引 4 的四个字与 EXCEP bit 15 的硬件子状态定义。[故障签名](field-el2.md#已排查的路径) · `log/med-mculog-72g4atsi/` · `log/med-order-3lu5knm4/` · `log/med-rx-assertion-3RMQCxT7/receipt.md`

进一步离线追踪已将本机 MCU 调试 ELF 的代码/数据、BL31 的 ro/data 与 A38 已签发行中的对应载荷逐字节匹配。既有 MCU STOP 链是删除八个软件任务后回复；另外的 IPI15 空闲查询比较七组环索引并暂停任务、处理中断，回复 IPI25，不等于 STOP 或双 DMA 写完成。BL31 中 AP 包装为 full reset 的 op3 实际是 `medmcu_smc_l2tcm_restore`，清理并恢复 TCM 后固定返回 0；op1、op12、op2 分别执行核心复位写、重启状态写和核心释放。普通整机复位末端也仅发 RGU 复位请求，所审代码没有提供双 DMA 排空回执。硬件复位是否隐式覆盖 FDMA/MDMA 及旧事务仍需同型号定义，不据此宣称硬件不支持，也不以零返回、索引相等或 CPU 屏障放行缓冲区回收。该轮无设备命令或驱动修改；部分 RV33 getter/中断指令未解码的限制保留。`log/med-firmware-stop-followup/result.json`

正常应答及原厂 AP 的软件事件 2 尚未证明 FDMA、MDMA 停取旧描述符且在途写已完成。物理提供者发布描述符后保持 `stopped=false` 并保留映射。旧隔离 B 实测须使用现场备份，从未运行 MED 的日常 direct A 正常重启进入，并核实最后一次尝试计数为 6；普通冷上电不递增计数，不能替代该入口。旧候选退出按当次冷机要求完整断电，不把这套试验选槽流程用于日用 39。看门狗读回、握手、raw PIT 索引 4 四字、SSR1 和实际收包须关联同一次启动。本轮有界窗口未见旧断言，项目 PPE 的有线双栈双向命中已有实测；长期表现、持续性能收益、原厂专用 HNAT 通路及异常复位场景仍未验证；正常整机软件重启已有上文所述有限实测。`log/med-stop-protocol-gvt2t8E8/receipt.md` · `log/med-dma-contract-9YjLnyX6/receipt.md` · [恢复前提](../RECOVERY.md#med-临时启动与冷机隔离)
