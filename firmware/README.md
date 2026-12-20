# RG500L-EU 固件架构与源码导航

本机为 MT6890、1 GiB NAND、AB256 双槽。**当前 A 槽为 500L 出厂 Linux 6.18.55 单槽迁移系统，已确认；B 槽保留序号 15（6.18.67）回退系统。** A 槽四份控制为 `0f0001000e000100`，已通过启动、根/写层、配置持久化、LAN 管理、USB 枚举、5G 下载和一次重拨的对应范围验收；长期稳定性、USB ADB/AT、硬件 NAT、双槽 6.18.55 和回退 B 仍未验收。B 槽未迁移到 6.18.55，系统分区未改写。6.18.67 的 EL2 排查保持停止，未修复；本次迁移不构成重启该排查的授权。部署与只读查询见[安装指南](INSTALL.md#只读维护)。

原厂包、500L 包、工程包和本项目的对应关系见[固件名称](../README.md#固件名称)。实机、双槽候选、RAM 试用和历史包见[版本和用途](../README.md#如何区分版本)。新旧镜像的密码来源与 SSH 登录方式见[管理与验证](../README.md#管理与验证)。源码默认登录已固定（[identity.py](identity.py) 的 `DEFAULT_LOGIN`）；A 槽当前 root 凭据来自本次迁移，B 槽沿用序号 15 批次，两槽不持续同步配置。两槽当前生效的 `/etc/shadow` 未在本轮逐槽复验，本文不据此推断具体槽位；恢复出厂所用哈希取决于对应签发批次。

## 状态分界

**当前状态以首段为准。** A 槽 6.18.55 是单槽迁移系统，B 槽 6.18.67 序号 15 是未迁移的回退系统；两槽不是同一发行版。序号 13 及更早的双槽部署、密码、回执与验收只对应各自批次；文中的历史命令、回执和验收记录不代表当前设备状态，也不构成重放授权。以下源码布局、构建路径和软件包说明以 6.18.67 主线为主，不自动适用于 A 槽 6.18.55。

[实机只读双槽维护页](MODEL.md#双槽维护页)支持查看启动记录及本地文件比对。[共享虚拟 NAND 演练](UPGRADE_SIM.md#共享虚拟-nand-回退)覆盖 A 写入试验 B、配置迁移、超时和 A 恢复。板级诊断和签名输入见 [MODEL.md](MODEL.md)。[RAM 试验清单](RAM_LAB.md)包含独立验签、USB3、[开发版 ADB](RAM_LAB.md#开发版-usb-adb)、SPMI 和 GPIO 模拟。

“原 B”指[旧双槽流程](INSTALL.md)中曾验收的 AB256 回退环境。当前 B 槽保留序号 15（6.18.67），未迁移到 6.18.55；A/B 同版双槽同步和回退尚未执行，不能把旧版流程或当前单槽状态描述为同版双槽。
构建入口见[仓库首页](../README.md)，实机验收范围见[当前基线和写入保护](../ROADMAP.md#当前基线和写入保护)，差异和证据见[三方固件对比](COMPARISON.md)。

## 硬件 NAT 试用

序号 13 起，6.18.67 常驻镜像在构建时配套安装 PPE 内核、`nf_flow_table.ko` 和 `nf_conntrack.ko`，首次配置同时开启软件与硬件流卸载。该历史批次两槽同版 13，B 首启后由 S99 回写 A，并通过一次普通重启；当前 A/B 状态见文首。[现场基线](../ROADMAP.md#当前基线和写入保护)

以下构建命令用于独立 RAM 试验。

用 `make firmware FW_PROFILE=cellular RG_TRIAL_PPE=1` 构建带 PPE 的 RAM 镜像，需要同机基带材料。省略 `RG_TRIAL_PPE=1` 恢复普通构建。试用版在首次启动时打开防火墙的 `flow_offloading` 和 `flow_offloading_hw`。试验内核须配套使用同次构建的 `nf_flow_table.ko`。CPU 送入 PPE0 的帧携带内部 VID 7，未命中回到软件入口时驱动移除该标签。序号 9 的临时 A 槽已实测有线 IPv4 TCP 和 UDP 双向硬件命中。[实机记录](RAM_LAB.md#预绑定-snat-和有线业务实测)

**2026-12-16 实测**　当时的常驻 A 经 LAN 下载 2 MiB、上传 512 KiB，HTTPS 均返回 200。试用版 `68a27cf2` 上电时 PPE0 的 GLO、FLOW、TB_CFG 分别为 `0x20d`、`0xe`、`0x2f000`，FOE 和 MIB 基址均为零。驱动先前因使能位为 1 跳过初始化。试用中手动关闭再打开双口出现发送看门狗超时，勿用这种办法重启引擎。

修正版 `890531bf` 在网口首次启动时只接管上述空闲状态，同时要求 MIB 未启用且两个 GDMA 的目标仍为 PDMA。实测 `running=1`，常规桥 MAC 下首次下载超时，上传 512 KiB 成功，下行探测回退。临时让客户端经 eth1 自身 MAC 发送后，上行也进入 PPE。驱动向上行槽 14576、下行槽 17188 各提交 1 包，均为 `misses=1 failed=1 mib_valid=1 packets=0`，未见已翻译回包。两个方向均回退到软件。恢复原邻居映射后，重载防火墙并断开 WAN，测试连接归零。重拨后 nft 流表从 ccmni1 更新到 ccmni2，LAN 下载 256 KiB、上传 128 KiB 均返回 200。未测性能收益。该版把所有按原始流匹配的回退包都计入 `misses`，没有记录 RXD4，无法据此判定具体原因。

**后续离线排查**　发往网桥 MAC 的单播帧在成员口可被标为 `PACKET_OTHERHOST`。nft ingress 先于网桥收包处理，旧版只接受 `PACKET_HOST`，因而会跳过这些帧。新版仅对已建流的上行放行这种例外，核对当前桥、成员口、反向流记录的两端 MAC 和转发表，拒绝端口锁定或开启 VLAN 过滤的桥。回退到 LAN 时重新按成员口判定包类型。

在 QEMU 中对照原厂 `get_hash_ipv4` 与[试用哈希](../kernel/src/drivers/net/ethernet/mediatek/mt6890_foe.h)，131,072 组输入覆盖全部 8,192 个桶，结果一致。另在 Linux 6.18.67 虚拟网桥上验证收包准入，用合成 RXD4 验证原因码、索引和回退分支。[网桥与流表演练](RAM_LAB.md#网桥与流表回退)已使用签名镜像的 netfilter 模块核对双向改写、重拨和撤表时的记账。

[原厂表项对照](../tests/test_foe_factory.py)使用已核验的 AB256 旧 B 三件套作为 `RG_FACTORY_B`，在用户态 QEMU 中执行固定摘要模块的 IPv4 静态填表代码，时间戳来自模拟 FE 寄存器。131,072 组 TCP/UDP 输入覆盖 ADMA、两个 GMAC 和全部 8,192 桶。试用驱动设置原厂表项的缓存位，在写入和撤销时清理 PPE 流缓存。96 字节表项仍有一位差异：试用版关闭保活，由 nft 管理表项生命周期。

**原厂包依据**　核对 013424 原机备份中 A 槽的 boot、medmcu 和 280 MiB rootfs 摘要。5.15.150 启用 `CONFIG_HW_NAT` 和 `CONFIG_MTK_TINYSYS_MEDMCU_SUPPORT`。卷 0 的 `hw_nat.ko` 摘要为 `6d49fd844389b35fb0072c6b34c499c6da68aca4c851558795098dbef243ee46`。后来的 AB256 启动内核配置不同，根里有同一模块不能证明它已工作。

| 原机依据 | 试用实现 |
|---|---|
| `ppe_setfoe_hash_mode`、`ppe1_setfoe_hash_mode`、`get_hash_ipv4` | FE 基址 0x15100000，表地址寄存器偏移 0xe20 和 0x1220，每表 32768 × 96 字节，四路哈希。只用 PPE0，模式 1，种子 0x12345678 |
| `mtk_start_xmit`、`foe_format_create`、`hitbind_force_to_cpu_handler` | QDMA 的目标端口 3，RXD4 的第 29 位补足表索引高位，原因 0x16 表示绑定后回 CPU |
| `set_modem_info`、`ppe_rx_modem_handler` | 原机直通端口 10 依赖 MED-MCU、PIT_NAT、独立发送队列及 IPI。试用版不向该端口投递，不改 DPMAIF 队列 |
| `ppe_mib_dump_ppe0` | 从硬件串行窗口取 40 位包计数，读取有超时 |

[试用补丁](target/mt6890-ppe.diff)在 nft 流表检查 MTU、连接状态和路由后、软件改写之前调用 [PPE 驱动](../kernel/src/drivers/net/ethernet/mediatek/mt6890_ppe.c)。只接收 LAN 发起的无封装 IPv4 TCP/UDP 源 NAT 流。上行由 PPE 改写后回 CPU，经实际拨号的 CCMNI 发出。下行由 CPU 送入 PPE，改写后直达流表解析出的 GMAC。网卡默认入口仍走 PDMA。USB、IPv6、分片、带标记、GSO 和不兼容的流量继续走软件。流表销毁和重拨引发的接口关闭会回收对应表项。已提交的表项回收后，同一地址端口组合在整个四路桶中等待一秒再绑定，避免迟到的未命中回包被同桶新流接收。

[MED-MCU 队列交接](RAM_LAB.md#med-mcu-队列交接)已通过隔离链接和模拟停机验证，未接管物理邮箱或共享内存。建议先用 `ppe-forward` 单独核对转发路径。此配置和 `ppe-probe` 各有独立的设备树标记及[验签入口](RAM_LAB.md#独立验签)。[隔离内核测试](RAM_LAB.md#固定报文仿真)只验证诊断程序。

**新版诊断**　读取 `/sys/class/net/eth0/device/rg_ppe`，保留探测前、探测后和重拨前的结果。引擎重新启动会重置统计。

| 字段 | 判读 |
|---|---|
| `flow_packets`、`before`、`translated`、`ready` | 仅显示最后一次提交且尚未释放的表项。分别为本流已提交包数、首次提交前的 MIB、通过匹配的上行翻译回包数、是否通过该流首包门限。撤销后旧计数不能授权下一条流 |
| `bridge_submitted` | 从成员口按桥 MAC 例外提交成功的上行包数。桥和成员口同 MAC 时可能走普通本机收包路径 |
| `fallback`、`misses` | 前者统计按原流匹配并交还软件的回包，后者仅计 `0x0d`。无回包也可能超时停用，检查 `failed` |
| `rx_valid=1`、`rxd4`、`sport`、`reason` | 该方向最后一个通过归属检查的回包描述符、来源端口和原因码。`0x07` 未分配流，`0x0d` 查表未命中，`0x0e` 命中未绑定项，`0x16` 绑定后送 CPU。丢弃的回包单看 `last_drop_rxd4` |
| `rx_index`、`matched_slot`、`slot` | 分别是描述符索引字段、匹配该回包的表项和最近提交的计数槽。回退按原流查找，描述符索引可能无效，不能仅凭差异认定哈希错误。上行 `0x16` 按索引和翻译后的流校验，下行直达 GMAC 可无 CPU 回包 |

**验收方法**　保留默认桥 MAC，先验证客户端普通转发，再在相同条件下对照软硬件路径。每条流的每个方向先投一个包，同方向只允许一个待判定首包。等待至少 250 毫秒，后续合格包要求该槽硬件计数恰好增加 1，上行另查同一槽的翻译回包。收到能匹配表项的 `0x0d` 未命中回包后，该流的这一方向改走软件，新流仍可探测。首包计数或翻译校验失败时，整个方向停用到网卡引擎重新启动。首个探测包在硬件无返回时可能丢失。只有同一方向、同一条流在同一槽位、`mib_valid=1` 时的 `packets` 增量才是硬件证据，`submitted` 只算提交。同步检查 `returned`、`misses`、`discarded`、`failed`、客户端双向收发、吞吐及 CPU。重拨、重载防火墙、改变桥端口后确认旧流失效。不能凭 `HW_OFFLOAD` 标记验收。

### 独立查表诊断

单独构建 `make firmware FW_PROFILE=cellular RG_TRIAL_PPE=1 RG_TRIAL_PPE_PROBE=1`。已通过 ARM64 编译、签名和 QEMU 管理检查。该版不打开 nft 硬件转发，不接收客户流作为探测样本。没有授权的网口测试窗口时保持静默。普通 PPE 试用和测温试用是另外的构建。

原厂 `ppe_setfoe_hash_mode` 在 TB_CFG 的 5:4 位写入 3，用于未命中时建表。普通转发试用保留 2，避免硬件学习与软件表项写入冲突。诊断版选 3，禁止绑定业务流。管理员向 `/sys/class/net/eth0/device/rg_ppe_probe` 写入 `learn` 或 `learn-vlan` 加换行。每次诊断试启只接受一种学习命令，提交前检查整张表为空。返回的探测帧在驱动内终止。

对照时使用同一诊断镜像的两次独立试启。一次用 `learn` 提交 66 字节原帧，另一次用 `learn-vlan` 提交 70 字节帧。后者只在两端 MAC 之后插入 `81 00 00 07`，IPv4、UDP 和载荷逐字节相同。两次各保存启动 ID 和学习回执。[固定样本](../kernel/src/drivers/net/ethernet/mediatek/mt6890_probe.h)

回执的 `tx_vid=0` 表示原帧，`tx_vid=7` 表示线内 802.1Q 标签。仅当内部端口返回的整帧与所选样本一致时记录 `rx=1` 及 RXD4。若恰好收到另一种完整帧形态，会计入 `discarded`，并用 `other_vid` 和 `other_rxd4` 记录首次观察。`learn-vlan` 只做学习对照，原样 `learn` 可继续执行下述 `translate`。

读取同一属性时比较软件预测桶 `predicted` 和全部 32768 项。仅对状态为 UNBIND、协议和原始地址端口完全一致的唯一条目输出 `learned`、`same_bucket` 及控制字。多条匹配、零匹配或没有回包均不能用 RX 索引代替。即使同桶也只能证明这个样本的学习位置，还要在普通 PPE 试用中验证实际 NAT 改写、两个方向的硬件包计数和端到端传输。

**固定报文改写检查。** 仅新版诊断镜像提供第二步。仍须有网口测试窗口。只有学习表里恰好一个有效项、该项为样本的未绑定记录、原帧已从 CPU 路径以未命中或未绑定原因返回且无丢弃时，才接受向同一属性单次写入 `translate` 加换行。它在硬件实际学到的位置绑定固定的源地址和端口改写，出口限定为 ADMA，再提交相同的帧。两个步骤都不会把诊断回包交给 LAN 或基带。后续读取 `rg_ppe_probe` 保留首次扫描记录，读取同目录的 `rg_ppe_verify` 获取第二次回包及同一槽的计数。不要通过重新开关网口重试。

把 `rg_ppe_verify` 的单行交给 `python3 -B -m firmware.ppe`。仅当来源、绑定送 CPU 原因、索引和整帧 66 字节（包括 TTL、两项校验和）都符合预期、同槽 40 位计数增加 1 且无额外丢弃时，才输出 `fixed-snat-verified`。该项只验证一个固定 UDP 样本。正式转发仍须独立测量两向业务包和端到端效果。

在 ARM64 用户态模拟中直接回放原厂哈希函数，固定 66 字节样本与驱动均算得四路桶起点 18656。可将单份属性输出交给 `python3 -B -m firmware.ppe < snapshot` [离线判读](ppe.py)，不会触发探测。诊断样本输出 `same-bucket`、`different-bucket`、`ambiguous` 或 `not-observed`。普通 `rg_ppe` 计数也可单独输入。旧实机样本两向均为 `software-fallback`，不具备新的 RXD4 字段。单张快照中的非零累计值不证明当前流量命中。

**VID 7 静态绑定检查。** 两次空表实测中，原帧返回 `0x2028ffff`，VID 7 帧返回 `0x202b48e3`。两次均为 `occupied=matches=0`。后者的原因码为 `0x0d`，未命中回包中的索引 18659 不能作为学习槽或命中记录。

在另一次独立的诊断试启中，向 `rg_ppe_probe` 写入一次 `bind-vlan` 加换行。命令要求整表为空，在预测桶的第一个槽 18656 读取计数基线，预装一项只回 ADMA 的固定 SNAT 映射，随即提交一帧 70 字节的 VID 7 样本。写入绑定项后，本次试启的提交机会即已用完。入队失败会撤销该项。

单独读取 `rg_ppe_verify`，将这一行交给 `python3 -B -m firmware.ppe`。成功须同时满足内部源端口 0 或 5、绑定回 CPU 原因 `0x16`、返回索引恰为 18656、该槽 40 位计数相对基线增加一、无额外丢弃，以及整帧 MAC、TTL、地址端口、校验和与载荷均匹配。CPU 收到完整 VID 7 帧时输出 `static-snat-tag-preserved` 和 `rx_vid=7`，收到完整无标签帧时输出 `static-snat-tag-stripped` 和 `rx_vid=0`。

对于原样 `learn` 后执行 `translate` 的两步试验，同轮保存的 `rg_ppe_probe` 和 `rg_ppe_verify` 可依次送给 `python3 -B -m firmware.ppe --pair`。要求唯一占用、原包来源及原因合法，且学习槽和绑定槽相同。若改写通过但学习桶与预测不同，将报告 `snat-at-unexpected-bucket`。判读器不能鉴别两份文件是否确实来自同次启动，须随原始记录保留启动 ID 和 boot 摘要。

## 原厂 Preloader 免短接记录

本机曾在未短接的情况下经原厂 Preloader 进入 DA。原 USB 端口的 host.log 记录了 `preloader exist. connect.` 和 `preloader version: 0x3`，控制台随后报告进入 DA 成功。单看 USB 枚举不足以确认握手。

既有完整记录可用 `python3 -B -m firmware.downloadtrace "$SESSION"` [离线判读](downloadtrace.py)。输入为同一次厂商工具运行的目录，含 console.log 和 logs 下的唯一 host.log。工具比对启动时间、线程标识、串口、实际握手及命令完成顺序。两种握手的控制台都会打印 `connect brom successed`。本机历史的两次 PMT/misc 读取和一次 B 恢复均为 BROM，A 修复为 Preloader v3，失败的写入被拒绝。仅支持已知格式，无法复核的记录直接停止。日志不能证明是否短接、系统实际返回或本次维护可以写入。即使 `da_reboot_ack` 为真也保持 `system_return=unverified`。

[离线回放](../tests/normal_boot.S)从指定 GFH 中仅装入普通启动的字符串处理代码。完整的 8 字节请求 `AT+NBOOT` 在模拟输出端收到 `AT+OK`，处理函数返回 1。末字节换成回车后拒绝。实机旧记录未收到确认，不能从模拟推断设备收到过完整请求。

### 双槽下载与正常返回计划

**当前限制**　下载重启与自动返回未验收：6.18.67 序号 15 的历史实测失败，6.18.55 A 槽未验收。历史序号 6 的 resident A 上仍能看到下载入口，但当时实机只读预检拒绝请求。用户已停止 EL2 排查，不得借下载任务重启设备。不要绕过保护或重放被拒写的 misc 任务。恢复期间，原 B 普通重启也曾被等待中的下载工具接管。普通重启前须确保没有等待写入的工具。下列为已归档的验收计划，不执行，也不列为当前可用能力。

[序号 7 的离线候选](UPGRADE_SIM.md#序号-7-双槽候选)已单独接入异步预检。QEMU 上缺实机绑定时请求被拒绝。序号 7 的成功分支仍只用模拟回调计数。另在[独立 RAM 试验](RAM_LAB.md#重启原因演练)中用实际 Linux 通知链复现并处理普通重启时低四位残留 9 的情况。该处理不能在 DA 阶段运行，未让实机重启进入下载模式。

1. **检查双槽状态。** [计数保护](INSTALL.md#现行-a-的启动计数保护)提供独立预检。已验证原 B 的逻辑根和本机的两套启动链。分别验证 resident 选择器、实际启动槽、A/B 引导来源与完整性、PMT、四份一致的记录、确认状态、计数余量、介质健康、无升级事务和有效下载驱动。拒绝试启、未知布局或无可用备用槽。
2. **先离线验证。** 计数保护在 Preloader 回放和隔离 ARM 测试中覆盖 15/14、14/15、临界计数、记录冲突、NAND 介质错误及并发升级。验证拒绝路径不关机，成功只提交一次下载重启，普通重启仍走正常路径。
3. **验证返回系统。** 维护窗口内先在唯一 USB 口挂仅含读取项的任务，再请求下载，分别记录 2000、0003、握手类型和 DA 结果。核对下载原因是否在交接后清除，区分 DA 的立即重启与断开后重启。以管理网卡返回、启动 ID 改变、仍为预期槽且 SSH 指纹、配置、5G 正常为通过条件。如果又停在下载等待，留存事件时间线，不连续重启。未收到确认的 `AT+NBOOT` 不作为恢复方案。
4. **另行验证真实回退。** [双向模拟](UPGRADE_SIM.md#签名镜像和双向-nand-演练)已验证两套签名输入和回退控制记录。 在独立救援入口可用时验证未确认 A 超时返回健康 B。升级应只写非活动槽，校验槽位绑定、根签名、配置迁移和回退状态。拒绝目标槽不匹配的包。

### 下载前后只读核对

[返回检查](downloadreturn.py)仅适用于具有签名健康检查器的序号 7 常驻 A；该候选只做过离线与模拟验证，未实机部署，当前 A/B 槽均不适用。当时的序号 6、未确认的试用系统和原 B 也不符合。以下命令不会请求下载、重启或写分区。独立维护过程只允许读 PMT 和 misc；此工具不启动厂商程序。

```sh
python3 -B -m firmware.downloadreturn capture "$KNOWN_HOSTS" "$USB_IF" "$BEFORE"
# 完成独立维护并正常返回后，另存第二份记录
python3 -B -m firmware.downloadreturn capture "$KNOWN_HOSTS" "$USB_IF" "$AFTER"
python3 -B -m firmware.downloadreturn verify "$SESSION" "$BEFORE" "$AFTER"
```

使用本机原有的专用 SSH 信任文件，要求管理地址唯一固定的 Ed25519 公钥。两次都要从直连的 USB 管理口登录，等待启动超过 300 秒。检查器在 tmpfs 验签后只执行 `--check-download`，不占用下载标记。主机记录含启动 ID、内核、配置与 MAC 摘要，保存在私有路径。厂商日志时间按运行该工具的主机本地时区解释。

比对检查同一 USB 物理口、握手类型、启动 ID 改变、计数仅增加一次、内核和配置未变、SIM 就绪及 5G 注册在线。允许重拨后 CCMNI 编号改变。计数已被健康服务清零、时间不可信、跨越半小时或证据不全时停止判读。即使得到 `observed-confirmed-a`，也只能说明相符记录里再次观察到 A，不能证明自动返回、是否短接或公网可达。此项仅以模拟记录测试。

## 一套板级源码，两条构建路径

[设备树](../kernel/rg500l.dts)描述 NAND、USB、双网口和基带，[AB256 分区表](../kernel/ab256.dtsi)默认全只读。
[驱动](../kernel/src/)、[时钟](../kernel/clock/)和[内核补丁](../kernel/patches/)供两条路径共用。
[Makefile](../Makefile) 的默认目标是 `firmware-stock618-verify`，只读核验 500L 6.18.55 原包；原生 6.18.67 系统从 `firmware-build` 进入 OpenWrt 构建流程，`make kernel-probe` 是历史诊断入口。

```mermaid
flowchart LR
    BSP["MT6890 板级源码"] --> OW["OpenWrt mediatek/mt6890"]
    BSP --> DIAG["独立 Linux 6.18.67 + SDK"]
    OW --> RAM["完整 initramfs"]
    OW --> DISK["小型 initramfs + 独立 UBI 根"]
    DIAG --> PROBE["22-clean 诊断 initramfs"]
```

**原生路径。** [prepare.py](prepare.py) 固定 OpenWrt、packages 和 LuCI 版本，[board.sh](board.sh) 把板级文件、
[子目标](target/)、[系统默认文件](files/)和[软件包](packages/)装入生成树。开发时修改这些源文件，避免直接改生成树。
[网络准备脚本](target/prepare-network.sh)单独处理以太网驱动与 OpenWrt 接口的差异。
[镜像规则](target/mt6890.mk)导出原始 Image。主机用 [image.py](image.py) 和 [pack.py](../kernel/pack.py) 将内核与设备树封装为 LK 支持的 Android boot v2，再签名、验签。

**诊断路径。** [prepare.sh](../kernel/prepare.sh) 独立准备内核与工具链，
[image.sh](../kernel/image.sh) 将[诊断 init](../kernel/init.c) 和 [APK 用户空间](../kernel/packages.sh)编入内核。
[22-clean](../kernel/README.md) 的基带测试依赖原始 A 根卷，不能覆盖已安装原生系统的 A 来复用这条路径。

## 软件组合与启动方式

`FW_PROFILE` 只决定是否携带蜂窝基带运行环境。[默认配置](config)包含 LuCI 和基带控制软件包。
[stage.py](stage.py) 在默认 `management` 下移除蜂窝基带运行环境，首次配置关闭 WAN 自动启动。
`cellular` 由 [vendor.py](vendor.py) 从同机 AB256 旧 A 的验签根卷提取基带程序及依赖。
两种配置及 `firmware-qemu` 都保留[开发版 USB ADB](RAM_LAB.md#开发版-usb-adb)。[打包程序](adb.py)另从同机旧 A 的 `mtd28`、`mtd29` 校验并提取 `adbd_usb` 和两份专用库。
两种组合都能构建 RAM 版，初装独立根卷使用 `cellular`。配置能否跨重启保留取决于下表中的写层。

| 原生 A 启动方式 | 系统来源与写层 | 启动策略 |
| --- | --- | --- |
| RAM 试用 | 内核内置完整 OpenWrt，改动留在内存 | 限时，RAM 指系统运行位置，部署仍会替换 `boot_a` |
| [独立根试用](early.c) | 只读附加 UBI，SquashFS 上叠加 tmpfs | 限时，配置不保留 |
| [持久化试用](persistimage.py) | 同一只读根，已初始化的 UBIFS 写层 | 限时，配置保留 |
| [旧双槽常驻候选](resident.py) | 复用当时的只读根和 UBIFS，使用专用启动包 | 待确认时限时，人工确认后常驻 |
| [历史双槽 A（序号 6 签名根）](dual.py) | 序号 6 签名根和扩容后的 UBIFS，单独构建 resident boot | 当时已人工确认，保留原 B 回退 |

前三种使用[试用钩子](files/lib/preinit/01_rg500l_trial)，实机约 300 秒后主动重启，管理登录不会取消计时。
[初装打包](disk.py)分别生成 `boot_a`（MTD 27）、`rootfs_sig_a`（28）和 `rootfs_a`（29）所需的三份文件。
[root.py](root.py) 把 SquashFS 放入 UBI 卷 0 `rootfs`，卷 1 `rootfs_data` 留给配置。**已扩容的 A 不能用初装包覆盖。**

持久化试用与常驻共用 [persistboot.c](nand/persistboot.c)。早期 init 核对板型、分区权限和卷布局，附加 UBI 前后按签名内核中的摘要校验根卷，再经 ubiblock 只读挂载 SquashFS。
常驻分支按逻辑块识别搬移后的根数据。旧版将签名启动包内的[常驻钩子](nand/01_rg500l_resident)只读绑定到原试用钩子的位置。序号 6 签名根构建的 A 没有试用钩子，[独立引导](nand/persistboot-model.patch)将常驻计时逻辑与原 `02_default_set_state` 合并后只读绑定。
`switch_root` 后由 procd 接管看门狗，fstools 在 preinit 阶段把 `rootfs_data` 以 UBIFS 挂到 `/overlay`。
OverlayFS 将 `/rom` 的只读 SquashFS 和 `/overlay` 中的写层合成根目录 `/`。该批 A 的 `rootfs_data` 已扩至 916 个逻辑擦除块。
不同启动方式的写入权限如下。只读挂载根目录不能防止裸写。

| 启动方式 | 可写范围 |
| --- | --- |
| [历史双槽 A（序号 6 签名根）](dual.py) | 仅 `misc` 和 `rootfs_a`，使用 [resident 引导补丁](nand/persistboot-model.patch)和[扩容卷表](sim/expanded.py) |
| 原 B 和沿用原厂权限的旧版常驻 A | 原厂策略下 50 个 MTD 均可写，见[权限核对](mtdpolicy.py) |

## 管理、拨号与转发

新构建的 `/` 由原生 LuCI 提供：`www/index.html` 的 meta refresh 和备用链接都指向 `/cgi-bin/luci/`，登录由 `luci-base` 处理。状态总览、蜂窝状态卡片和重拨由 `luci-base` 与 [luci-app-rg500l](packages/luci-app-rg500l/) 提供，[link.js](packages/luci-app-rg500l/files/www/luci-static/resources/rg500l/link.js) 仍供蜂窝状态页和 LuCI 概览卡片调用。构建只使用源码清单，不需要 Node.js 或 npm；Node 仅用于已有 LuCI JavaScript 行为测试。保留 luci-ssl 和 luci-app-rg500l 的选项。

[rg-usb](files/etc/init.d/rg-usb) 创建 USB ECM 网卡 `usb0`。[板级网络](target/base-files/etc/board.d/02_network)
把 USB 管理网（192.168.77.1）和双口 LAN（`eth0`、`eth1`，192.168.78.1）分开。
[UCI 默认值](files/etc/uci-defaults/98-rg500l)为 USB 独立设区。蜂窝版通过 DHCP 下发 IPv4 网关和 DNS（均为 `192.168.77.1`），只允许 USB 向 WAN 转发 IPv4，沿用 WAN 的地址转换。管理版不下发网关和 DNS，不开放转发。两版均不在 USB 与 LAN 间转发。
新开发镜像允许从 USB ECM 和有线 LAN 登录 SSH 和 LuCI，不依赖 WAN，蜂窝侧仍拦截管理访问。早期的序号 6 A 通过 USB ECM 管理，AB256 旧 B 通过 USB ADB 维护。

**开发版 USB 直连可取得 root shell。** 新建 RAM 镜像和序号 7 候选默认启动原机 `adbd_usb`，不配置网络 ADB。原机程序在端点不可用时可能回退到 TCP 5555。[启动脚本](adb/gadget.sh)挂载 FunctionFS 并确认控制端点 `ep0` 存在后才启动守护进程。[隔离测试](RAM_LAB.md#开发版-usb-adb)未观察到设备监听 TCP 5555，物理设备仍待验收。

**基带环境。** [rg-modem](packages/rg500l-modem/files/etc/init.d/rg-modem)把每个厂商程序交给独立的 procd 实例，
[分步脚本](packages/rg500l-modem/files/usr/libexec/rg500l/modem)只负责启动顺序：NVRAM 就绪后启动 `ccci_fsd`，
再启动持有监控节点的 `ccci_mdinit`，基带就绪后拉起其余服务。基带异常时原厂程序自主恢复，单个进程退出不停止其他服务。
只有监控实例发布 `ready` 和就绪代次，离开 `ready` 即暂停对基带的访问。
[挂载脚本](packages/rg500l-modem/files/usr/libexec/rg500l/mount)为厂商程序建立 `/modemroot` chroot，
引入所需设备节点，校准文件系统只读挂载，厂商写入落在独立内存层，无需挂载原厂根卷。

**控制路径。** [LuCI](packages/luci-app-rg500l/) 的 WAN 表单配置 UCI，状态页通过 ubus 调用
[rpcd 后端](packages/rg500l-modem/files/usr/libexec/rpcd/rg500l)。后端返回脱敏状态，将连接、断开和重拨转给
`network.interface.wan`，不开放任意 AT 命令。[netifd 协议](packages/rg500l-modem/files/lib/netifd/proto/rg500l.sh)
只管理一个 WAN，[会话脚本](packages/rg500l-modem/files/usr/libexec/rg500l/session)检查 SIM、注册和漫游策略，再调用 `ql_datacall`。
基带离开就绪或代次变化时撤销原 WAN，恢复后重新拨号，LAN 和管理服务不受影响。

**数据路径。** 会话向 netifd 上报拨号返回的 `ccmni*`、地址、DNS 和路由。蜂窝版的 USB 和 LAN 客户端经系统路由和 firewall4 转到蜂窝接口。若模组可上网而 USB 客户端不通，先核对租约中的网关、DNS 和 `usb → wan` 转发，修改后让客户端续租。
重拨可能换接口，排查时看 WAN 当前的 `l3_device`，分别核对 IPv4 和 IPv6 路由。基带就绪、获得地址和公网可达需分别验证。


## 旧双槽验包与验收范围

以下仅说明 6.18.67 旧双槽流程，不适用于当前 A 槽 6.18.55 或 B 槽序号 15。旧版首次试启超时后回到原 B，续试时复用已装候选。人工确认仅在同次启动就绪后、开机不足 240 秒时有效。未确认约 300 秒后重启，回到 B 不会恢复旧 A。

[upgrade.py](upgrade.py) 校验[离线试用包](UPGRADE.md)的 usign 发布签名、启动与根签名、板型及根摘要绑定。
它只接受内存写层的独立根试用包。旧流程的[通用 sysupgrade](files/lib/upgrade/platform.sh) 入口拒绝此格式；序号 15 使用的 v2 `sysupgrade` CLI 另行实测，`-T` 只验包，去掉 `-T` 提交。该 CLI 只适用于 6.18.67 序号 14/15，不得用于 6.18.55 A 槽。

[residentupgrade.py](residentupgrade.py) 仅支持从已验收的首版 A 到同根候选。缺少独立于 B 和 USB ADB 的恢复手段时禁止写入。

1. 主机先核对新旧启动包，要求根卷和分区权限相同、启动镜像不同，再通过已核实身份的 USB SSH 备份白名单配置。[旧版 LuCI 上传页](packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/upgrade.js)只在维护窗口暂存文件到内存，不能直接写入 NAND。现行 LuCI 双槽页也只读，网页端不提供写入入口。
2. [返回 B](returnb.py)仅交换启动优先级，保留两槽成功位。必须核实 B 已运行、A 未挂载、扩容卷状态符合预期。旧流程另获写入授权后只替换并同步 `boot_a`，不自动回读，保留根签名、根卷、配置卷和 B。写入或同步失败立即停止。
3. 试启动由四份控制记录共同约束。[USB 检查](residentusb.py)通过后，首次常驻仍须人工决定，且只能在同一次启动内[确认一次](nand/confirm.c)。[重启验收](residentaccept.py)另行核对新 A 和主机名持久化。历史验收不能替代当前设备的写前检查。

[resident.py](resident.py) 在主机为每次尝试单独保存[状态日志](residentstate.py)，`state.json` 的 `phase` 依次为 `prepared` → `pending` → `confirmed` → `verified`。
设备上的 `/tmp/rg500l-resident-state` 只标记本次开机的 `pending` 或 `confirmed`。
主机先记录 `verified`，再恢复原名并比对配置。只有 `residentupgrade` 的 `verify` 命令成功、白名单 UCI 摘要一致，升级才算通过。

**验收边界。** [旧双槽验收记录](../ROADMAP.md#旧双槽验收记录)覆盖首次回退、续试确认、新 A 重启后 USB SSH 和 LuCI 登录及六项白名单配置一致。
首版 A 另行验证了 5G NR 网页访问。当前 A/B 的[验收范围](../ROADMAP.md#当前验收范围)单独记录。共享启动控制更新不具备掉电原子性，回到 B 也不能证明独立救援可用。

## 按改动选择离线测试

| 改动位置 | 对应测试 |
| --- | --- |
| 板型、启动封装、原生配置与 LuCI 权限 | [设备树和 boot](../tests/test_boot.py) · [原生固件](../tests/test_firmware_native.py) |
| 历史双槽 A 的签名输入、权限和卷表 | [输入包](../tests/test_fullimage.py) · [根和启动绑定](../tests/test_fullinputs.py) · [设备树写保护](../tests/test_fullearly.py) · [扩容卷表](../tests/test_persistcheck.py) |
| 双槽恢复与选槽 | [同机备份](../tests/test_abbackup.py) · [AB256 重分区测试包](../tests/test_qualification.py) · [引导回放](../tests/test_preloader.py) |
| 硬件转发和回退 | [驱动](../tests/test_mt6890_ppe.py) · [原厂指令](../tests/test_foe_factory.py) · [诊断判读](../tests/test_ppe_report.py) · [队列交接](../tests/test_medmcu.py) |
| WAN 拨号、重连和路由撤销 | [模拟 netifd 会话](../tests/test_modem.py) |
| 初装、根卷校验、常驻计时与确认 | [初装](../tests/test_install.py) · [早期 init](../tests/test_persistboot_init.py) · [常驻](../tests/test_resident.py) |
| 试用验包、返回 B、同根升级和上传权限 | [试用包](../tests/test_upgrade.py) · [维护](../tests/test_returnb_host.py) · [常驻升级](../tests/test_residentupgrade.py) |

[模拟 NAND](sim/)用于存储回放，[单块探针](nand/probe.c)和 [UBIFS 探针](nand/ubiprobe.c)用专用 init 做隔离实验。
它们不参与常驻启动。对应测试见[单块擦写](../tests/test_nandprobe.py)、[UBIFS 探针](../tests/test_ubiprobe_init.py)。
[upgrade_sim.py](upgrade_sim.py) 仅在内存中模拟通用 A/B 升级中断，不调用实机升级命令，也不写 NAND。见[模型测试](../tests/test_upgrade_sim.py)。
