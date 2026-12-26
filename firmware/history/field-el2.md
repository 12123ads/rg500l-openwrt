# CCIF Q5 阻塞与 EL2 故障排查

本文为历史现场记录。设备当前状态见[实机状态](../EL2_FAILURE.md)。文中 `log/…` 均指仓库根目录下的 `work/firmware/log/…`。

## 历史基线

B35（批次 `c9fb486224589493ac45c563ce9c6285`，启动 ID `9fb13420-a5dd-4942-9a99-aaab758851f0`，根 MTD42）首次部署 Q5 滚动 32 包修复，30 秒首页会话取得 28 个系统与 28 个射频样本，有线双栈和 USB IPv4 验收通过。A34 的 ROM 为基带 r7、限速 r3、fw4 r3、libuci r2、LuCI 板型页 r13，可写层升至基带 r8、限速 r4、Bootstrap 0-r1、Argon 3.2.3 和独立首页 1.0-r9；A34、B35、A36 三个已验活动槽都恢复到 143 包，镜像对端不据此宣称附加包已装或已独立验收。r9 在 1280×900 与 390×844 同时打开 64 秒，系统样本 60 个（间隔中位 1.05 秒），射频响应去重后 61 个（1.06 秒）；原版 150 毫秒推帧属于另一种刷新方式。r8 曾因公开文件为 0600 使真实首页 403，r9 从最终签包核对 82 个文件及权限后，首页、入口 JS 与 CSS 均返回 200。34、35 其余有限验收的边界见下文各节。`log/q5-fix-7p8UymjG/result.json` · `log/webui-live-r9/result.json` · `log/webui-live-r8/field/asset-mode-failure.txt`

## 共享控制队列阻塞与蜂窝恢复

12 月 24 日 19:04（UTC+8），A34 的 CCIF Q5 收包返回 `-318`，随后反复报告 `port_full=0x04000000`。位 26 对应无人打开的 UART2 旁路 `ttyC0`，与 MIPC 共用 Q5。19:05 蜂窝 WAN 下线，SIM 状态查询超时却被记为 `RG_SIM_MISSING`。当次日志未见既有 MDEE/EL2 签名；r9 最近成功的射频采样早于首个 Q5 错误约 422 秒，通知来源和采样频率的影响尚未查明。`log/network-outage-HCLIBWvv/result.json`

19:15:04 单次只读打开并立即关闭该端点。A34 内核记录清除 32 个排队包，0.379 毫秒后 Q5 接收成功。netifd 自行恢复 `ccmni2`，同一启动下设备和有线客户端均解析到 A/AAAA，IPv4、IPv6 HTTPS 均返回 200；USB 的 IPv4 HTTPS 返回 200，当时无 USB IPv6 默认路由。

修复后的驱动在无人打开 `ttyC0` 时保留最近 32 个 CCCI 包：满队列收到新包时移除最旧的一个，并让 Q5 继续交付 MIPC；打开端口后按原顺序交付，满时背压。队列以 CCCI 包为单位，字符设备允许分次读取一个包；基带 HS1/HS2 握手由独立控制端口处理。[驱动](../../kernel/src/drivers/misc/mediatek/eccci/port/port_proxy.c) · [控制端口](../../kernel/src/drivers/misc/mediatek/eccci/port/port_ctlmsg.c)

同一隔离回归中，旧版处理 32 个包后停在 `-318`；修复版消费共享队列中全部 40 个 UART2 包，后续 MIPC 正常到达。首次打开读到 9–40，淘汰计数为 8；有读者时第 33 包留待重试，部分读取、关闭后重开及旧队列释放期间均保留新读者的数据。基带软件将失败、超时、空值及未知 SIM 回复报告为 `RG_SIM_QUERY`，明确缺卡和 PIN/PUK 仍分别处理。`log/q5-fix-7p8UymjG/check/q5-baseline.log` · `log/q5-fix-7p8UymjG/check/q5-green.log` · `log/sim-query-fix-q3m7kd/freeze.json`

## 基带重映射和有界验收

修正前，B 在负载下报告 `EL2 / 0x00000305 / 0x888802C2 / 0xCCCCCCCC`，AP 经 CCIF 收到 MD 异常。P84 v5 转储的 PC/LR 位于上报例程，支持一次 16 字节条目队列的容量检查失败；缺少队列身份及比较操作数，不能定位到某个 AP 环。`log/el2-reopen-f5_rzkd5/el2-overview-r57emkqf/`

移植曾漏掉 CCCI selector 8。在 HIF 初始化后、MD1 上电前恢复该调用，把九个硬件重映射配置字同步到 PCCIF1 SRAM。九字随后与健康 A 一致，direct 原始 PIT 恢复完整 MSG/PD，8 MiB 下载后的 12,794 项前缀未出现仅有序号的条目。修正了已观察到的交接差异；P84 内部失败队列的完整因果链尚缺。`log/direct-remap-45frwuih/` · `log/remap-load-euahmg_x/`

30 分钟隔离候选共 169 次采样，三个阶段完成 64、8、64 MiB 下载，中段主动重拨，未采到 EL2/MDEE，到期返回当时仍保留的 A 6.18.55。另一次两小时计划的汇总停在 `running`，连续采样到 uptime 1362.65 秒，同一启动另读到 1647.13 秒，末段、重拨与最终返回均缺回执。现有证据只覆盖已完成的负载和时间窗口。`log/direct-soak-cyrhfqku/` · `log/direct-twohour-z54o1tbi/`

## 已排查的路径

| 路径 | 结果与证据 |
| --- | --- |
| CCMNI GRO | 非 NAPI 的 WQ_GRO 和 RX_FLUSH 已补交 GRO_NORMAL 列表。重映射修正前，停止周期查询或把 GRO batch 降到 1 仍复现同签名 EL2；TCP 时延改善缺少定量实测。`log/el2-reopen-f5_rzkd5/el2-runtime-cohort-3rnngn2v/` |
| MIDR、MD/DSP 与运行集 | 修正 CDMR/MIDR 后 feature 43 匹配原厂 A，约 87 秒仍报告 EL2。MD/DSP 两槽同机读验摘要配对；更换已核对的用户态运行集仍复现。`log/el2-reopen-f5_rzkd5/el2-midr-zemk_a3p/` · `log/el2-reopen-f5_rzkd5/ab-pair-read-2jyc8_7_/` |
| 原始 PIT | 单次 PIT ADD=1 仅使硬件读游标和空闲计数各加 1，不支持用 STA12 作为消费边界或将归还数加倍。`log/el2-reopen-f5_rzkd5/el2-runtime-cohort-3rnngn2v/pit-credit-3k356ux8/` |
| 物理 MED | 握手后仍有 `MEDHW_INT_EXCEP_W1C` bit 15、`med.c:1386` 断言；原始 PIT 为 23，SSR1 完成游标和转换 PIT 仅为 4。前移 FE 初始化后仍未完成蜂窝传输；后续修改只经离线验证，热重启时 DMA 排空及实际收包待证。`log/med-mculog-72g4atsi/` · `log/med-order-3lu5knm4/` · [试验边界](med-bringup.md#med-实验边界) |
