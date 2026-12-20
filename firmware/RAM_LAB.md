# RG500L-EU 限时 RAM 试验

**状态（2026-12-18）：两槽序号 15，B 槽已确认，EL2 异常未解决；排查已按用户要求停止。** 本文是 RAM 试验和离线演练记录，不是当前可用能力清单；各结果按发生时的序号和构建记录，未在当前序号复核的项目仍需实机验收。历史记录不构成重试、测试或刷写授权，完整失败记录与停止要求见[EL2 排查失败记录](EL2_FAILURE.md)。

本文记录 MT6890、1 GiB NAND、AB256 的 RAM 镜像构建和实验，所需基带材料来自同机备份。各实验分别标注离线、QEMU 或实机结果。当前维护入口见[安装指南](INSTALL.md#只读维护)；已有扩容卷不可重做初装。

## 独立验签

每次只选下表的一行，运行 `make firmware FW_PROFILE=cellular` 并附上该行的开关。不要把多个用途的 boot 混在同一目录。各次构建的输出都位于 `work/firmware/ram/`，下次构建会替换该目录内的文件。请按用途分别保留私有副本和构建结束时打印的整包 SHA-256。LuCI 初始密码和 SSH 密钥策略见[仓库首页](../README.md#管理与验证)。下表是构建与验签组合，不是已部署清单；只有对应序号的实机验收才算通过。

| 验签名称 | 附加开关 | 验证范围 |
|---|---|---|
| `cellular` | 无 | 普通蜂窝，其他试验功能均关闭 |
| `ppe-forward` | `RG_TRIAL_PPE=1` | [单独转发](README.md#硬件-nat-试用)，不带射频温控 |
| `restart` | `RG_TRIAL_RESTART=1` | [普通重启的残留标记试验](#重启原因演练)，不能与其他开关合用 |
| `ppe-radio` | `RG_TRIAL_PPE=1 RG_TRIAL_RADIO_THERMAL=1` | [CPU 辅助转发](README.md#硬件-nat-试用)与[基带温控](MODEL.md#基带与-rf-温控试验) |
| `ppe-probe` | `RG_TRIAL_PPE=1 RG_TRIAL_PPE_PROBE=1` | [固定报文学习及改写诊断](README.md#独立查表诊断)，不接收业务流量 |
| `usb3` | `RG_TRIAL_USB3=1` | USB 设备模式，验证 LK 校准和 U2 回退 |
| `sim-eint` | `RG_TRIAL_SIM_EINT=1` | 分开基带 SIM 参数和 SPMI 从设备 |

```sh
python3 -B -m firmware.ramcheck usb3 "$BOOT" "$EXPECTED_SHA256"
```

[独立验签器](ramcheck.py)不要求保留生成树。使用构建时的同版源码重建设备树，核对独立摘要、LK 签名、内核配置及实际嵌入内核的 CPIO。验证蜂窝程序、RAM 标记、300 秒回退、实验开关、原机 ADB 文件和 FunctionFS 内核配置，拒绝混入 resident 标记、旧授权诊断程序或不匹配的设备树。验签不能证明物理设备可启动，也不授权实机写入。所有私有材料留在本机。

**序号 9 B 的试启限制。** PPE RAM 镜像将 misc、boot_a、boot_b 标为只读。300 秒定时器执行 `reboot -f`，选槽由 Preloader 依据计数和复位原因决定。以 A 待确认、计数 05 开始，同机 Preloader 回放中，未增加计数的复位会再次选 A；一次计数增长至 06 后，下一次符合切槽条件的复位才选 B。[选槽回放](../tests/test_preloader.py)

序号 9 B 的现场事务是已完成的 A→B 镜像同步。若单独替换 boot_a 并以旧工具的待确认控制字试启，回到 B 时 A 的成功位仍为 0。旧版 S99 普通修复要求对端成功位为 1；针对失败升级的修复分支另需匹配的待确认升级事务。现有镜像同步回执不满足这两个入口。试启流程需另行验证如何恢复原 boot_a 及控制记录。[安装基线](INSTALL.md)

## 重启原因演练

[Linux 试验补丁](target/mt6890-restart.patch)只在独立的 `restart` 构建生效。必须是指定的看门狗子节点、已签名试验设备树、无常驻选择器，且 offset、mask、mode-download 分别为 0x24、0x0f、9。普通重启且低四位恰为 9 时才清除此字段并核对，保留其他位。具名重启、关机和其他模式不触发清理。普通构建和常驻内核均不带此改动。

[虚拟平台](sim/restart.c)只在 QEMU virt 注册内存 regmap，子节点绑定 Linux 的 syscon-reboot-mode 驱动。[演练](sim/restart.py)从已固定摘要的签名 RAM 镜像提取设备树参数，使用 procd、ubus 及实际 Linux 重启通知链。绑定前请求被拒绝。下表为模拟寄存器的读数，初始高位均为 `0xa5a5b6c0`。

| 动作 | 原版低四位 | 试验版低四位 | 试验版写入次数 |
|---|---|---|---|
| 下载重启 | 0 → 9 | 0 → 9 | 1 |
| 普通重启，无残留 | 0 → 0 | 0 → 0 | 0 |
| 普通重启，残留下载请求 | 9 → 9 | 9 → 0 | 1 |
| 普通重启，其他原因 | 未测 | 2 → 2 | 0 |

基线用普通蜂窝 RAM 的用户空间和虚拟板内核。试验用经签名校验的试验内核及其内置用户空间，外接 initrd 只加入模拟模块和验证脚本。编译外部模块需要试验镜像对应的内核树，须在切换构建配置前完成。

```sh
python3 -B -m firmware.sim.restart "$BASE_RAM" "$BASE_PIN" work/firmware/sim/board
make firmware FW_PROFILE=cellular RG_TRIAL_RESTART=1
python3 -B -m firmware.sim.restart "$RESTART_RAM" "$RESTART_PIN" \
    work/firmware/openwrt/build_dir/target-aarch64_cortex-a53_musl/linux-mediatek_mt6890/linux-6.18.67 --restart-trial
```

这里没有物理看门狗、USB 下载握手或 DA。**如果仍停在 DA 或 Preloader，Linux 的重启通知不会执行。** 本结果不证明原机退出下载的问题已经解决，也不能用来放开序号 6 的入口。

## USB 3.0 和回退

序号 6 A 报告 MTU3 IP 0x1005、U3 能力存在、上限和协商速率均为 high-speed。同机原 B 支持 SuperSpeed，但在相同连接上也只协商到 480 Mbit/s。主机可见一个 5 Gbit/s 集线器，内核没有给出与本机端口配对的 peer 链接，不能据此证明模组到主机的高速线路连通。

同机 AB256 旧 B 签名内核的 TPHY 代码依次读 intr、rx_imp 和 tx_imp。原设备树三项指向同一枚 32 位逻辑校准字。当前 6.18.67 关闭 NVMEM；直接请求 U3 PHY 时，通用读取会返回 `-EOPNOTSUPP`，MTU3 将停止探测。

[试验补丁](target/mt6890-usb3.patch)只在显式选择时进入构建。核对板型、选择器、三个参数名、同一 phandle、0x9c 偏移、四字节长度和掩码，从 LK 传入的 200 个 devinfo 字中[提取三个字段](../kernel/src/include/linux/rg500l_usb3.h)。不直接访问熔丝，不在源码中写入设备专有值。若校准缺失、截断、全擦除或有字段为零，仅在指定设备模式下跳过第二个 PHY，保留 USB2。其他探测失败仍正常报告。全部 65536 种低 16 位组合、错误长度、构建开关和 NAND 拒绝路径已验证。实际信号质量及协商仍待实机。

## 开发版 USB ADB

新构建的管理版、蜂窝版 RAM 和序号 7 两槽候选默认启用 USB ADB。不再需要单独的调试配置、公钥或 UCI 开关。该批构建用于序号 7–13 的试用；序号 13 A 和序号 15 B 均已通过 USB ADB 执行维护；双速率、异常重连等专项结果仍限定在各自的虚拟或历史验收范围。序号 6 已被序号 13 替换，不再是在用系统。旧版单主机只读诊断的验收结果不适用于这些新镜像。

[打包程序](adb.py)从 `private/firmware/original/mtd28`、`mtd29` 验签读取同机 AB256 旧 A 的 `/sbin/adbd_usb`、libuci 和 libubox。守护进程和两份库与[原厂包](../README.md#固件名称)（013424 原机备份）A 槽中的文件逐字节相同。`/etc/config/usb` 使用已验证可连接的 AB256 旧 B 的 `service_adb_enable=1` 开关，旧 A 缺少该项时客户端会显示 offline。库单独放在 `/usr/lib/rg-adb`，只对守护进程指定搜索路径，不替换系统库。私有二进制不进入源码包。

[启动服务](files/etc/init.d/rg-usb)创建 ECM 和选配的 AT 串口，交给 procd 托管的[USB 脚本](adb/gadget.sh)启动原机守护进程。FunctionFS 端点就绪后绑定控制器。若组合绑定失败，先去掉可选串口重试。若 ADB 启动失败或进程退出，恢复 ECM，再由 procd 重启服务。切换组合时 USB 会重新枚举。

项目不另加主机认证或命令白名单，不配置网络 ADB。**USB 直连可以获得 root shell，无需 SSH 或网页密码。** 仅连接可信电脑。以下命令在仅连接一台待测开发机时使用。

```sh
adb devices -l
adb -d shell
```

`rg-ports` 只观察设备端状态，不能证明主机能实际登录。原机程序在未启用服务时会切换至 UID/GID 2000。若看不到 ep0，还可能回退到 TCP 5555。挂载时沿用原机端点属主，启动前检查 ep0，隔离测试另查实际监听端口。

**虚拟验收（QEMU，不是实机能力）**　复用现有 ARM64 内核、同机程序和标准 ADB 客户端，在 dummy_hcd 的 high-speed 与 super-speed 下均取得 root shell，上传、下载 12 KiB 随机数据后逐字节核对。后者同时挂接 ACM。结束守护进程后，ECM 仍可双向通信，重新启动后能再次执行命令。另用序号 7 A 的临时根文件系统、已有 procd 和虚拟控制器验证自动拉起进程，局域网 SSH 密码及 LuCI 登录通过，未观察到设备监听 TCP 5555。以上没有编译或刷入新固件。物理枚举、插拔、速率与 AT 串口收发仍待验收。

## SIM 参数与按键

SPMI 核心把直系可用子节点当成需要 reg 的总线设备。原厂的两组 SIM 热插拔参数无此属性，名称也与 CCCI 区分大小写的查找不一致。[试验设备树](../kernel/modem-eint.dtsi)将数据移至独立容器，保留两路原厂数值；[试验 RPC](target/mt6890-eint.patch)读取专用属性，拒绝短参数和前缀名称，释放节点引用。移除未由板级驱动使用的 dvfsrc-helper，保留实际 Vcore 档位 2。该试验未并入常驻构建；当前序号 15 未复核。

[SPMI 演练](sim/spmi.py)在无物理读写回调的两条模拟总线上调用 Linux 核心，并实际运行从试验驱动提取的查询代码。主总线枚举 4、5，副总线枚举 4。[中断检查](pmif/interrupts.h)核对主、副控制器的 GIC SPI 220/221 及主控制器的 EINT 216。默认先检查 EINT 没有中断域时的未映射状态。两路去抖均为 100 ms，来源引脚为 1、2。未验证真实中断和插拔。

附加 `--irq` 时，仅在无透传设备的 QEMU virt 客体请求三条线路。两条 SPI 用虚拟 GIC，EINT 使用临时 IRQ_SIM 域。逐条置 pending，检查每次只有指定处理程序被调用，最终三路各一次。释放后复查处理程序及原映射。IRQ_SIM 只支持边沿触发，这一步没有模拟 EINT 的真实高电平、PMIF 寄存器或 SIM 插拔，未改变设备端监测模块。

[按键演练](sim/controls.py)使用已签名序号 7 A 的按键脚本、热插拔模块、procd、GPIO 6/7 和 5/10 ms 去抖参数。虚拟机先拉高，再通过 gpio-sim 产生低有效中断，核对 RESET 短按、WPS 按下和释放、RESET 长按六秒的六条有序日志。长按只记录模拟恢复，不清空配置。实物接线、机械抖动和灯的位置仍待确认。

## 指示灯与供电事件

[虚拟板检查](sim/lights-check)用带有最新热插拔脚本的签名序号 7 A。按设备树核对 sim、voice、wifi_mesh、net_mode 四个标签以及 GPIO 12、5、13、4，在 gpio-sim 上观察每个输出实际从 0 到 1 再回到 0。另核对 MT6330 Isink 1、2、3 的标签和默认状态，**这三路仅用虚拟 LED 替代**，没有驱动 PMIC。

已用真实 LED 类、procd 环境和热插拔脚本验证 WAN 上下线仅控制无触发器的 net_status，LAN 事件和已有触发器不被覆盖。模拟重复供电通知，仅产生 online、offline、removed 三次状态变化。以上均为虚拟板结果，不是实机可用能力；实物灯位置、PMIC 寄存器及真实供电事件仍需硬件验证。

## 固定报文仿真

[隔离内核测试](sim/ppe.py)使用虚拟机内部未注册的网络设备、Linux skb、真实的诊断命令和回包判断代码。用内存数组替代硬件表和计数寄存器，虚拟机不接网卡。三个学习用例分别演练原帧学习与改写、VID 7 原样回包、VID 7 样本以无标签帧返回。最后一种回执须记录不同的帧形态并拒绝进入第二步。

另外四次独立启动演练 `bind-vlan`。两次注入同槽绑定回包并分别保留和去掉标签，计数从 40 位最大值回绕到零。一次给出完整 SNAT 字节和计数增量，但使用现场的 `0x202b48e3` 未命中描述符，须判为改写验证失败。另一次检查预绑定后入队失败会撤表并禁止重发。用例还覆盖非空表、基线读取失败、重复回包和无计数增量。静态映射的物理命中及改写回执见[预绑定 SNAT 和有线业务实测](#预绑定-snat-和有线业务实测)。

已按原厂 `ppe_mib_dump_ppe0` 的实际指令[回放计数窗口](../tests/test_foe_factory.py)，以普通内存代替 FE 寄存器。逐项比较试用驱动的索引和读取结果，覆盖 32,768 项，包括现场的 14576、17188。两边均写入启动位和完整 15 位索引，按相同方式拼接 40 位包计数。模拟忙状态时试用驱动超时并保持输出不变。没有验证物理寄存器是否更新。

## 网桥与流表回退

[流量演练](sim/flows.py)从独立摘要固定的 `ppe-forward` 签名镜像提取用户空间、`nf_flow_table.ko` 和连接跟踪模块。虚拟机内使用 Linux 网桥、nftables、masquerade、真实的 [PPE 收发和撤表代码](../kernel/src/drivers/net/ethernet/mediatek/mt6890_ppe.c)。[虚拟网卡](sim/flows.c)代替 LAN、两条 RAWIP 接口、DMA 与 PPE，按原始字段查找并改写报文。虚拟机没有外部网卡。模拟器会遍历整张表，无法验证硅片的选桶或真实吞吐。

构建前先单独留存 `ppe-forward` 的 boot 和整包摘要，再切回普通蜂窝构建。下面的 `FLOWS` 目录仅用于仿真，内核含[记账位](target/mt6890-account.diff)，没有接管物理 DMA。不要混用普通内核或旧模块。

```sh
make firmware-sim-flows FW_JOBS=12
FLOWS="$PWD/work/firmware/sim/flows"
python3 -B -m firmware.sim.flows "$FLOWS" "$PPE_BOOT" "$PPE_PIN"
python3 -B -m firmware.sim.flows "$FLOWS" "$PPE_BOOT" "$PPE_PIN" --withdraw
```

- [常规演练](sim/flows-check)为 TCP、UDP 各做 12 轮双向交换。前五轮走第一条虚拟 WAN，换地址重拨后检查旧表项已撤销，再做五轮交换。最后注入双向未命中，检查回到软件后仍能收发。UDP 删除防火墙表，TCP 移除桥成员，最终均无占用的硬件槽位。
- `--withdraw` 在内部回包完成校验、重新进入协议栈之前扣留一包，UDP 扣上行，TCP 扣下行。撤销 nft 流表并确认两个槽位均已释放，保留 NAT 和原连接，再放行原包。两种模式都检查 IP、端口、TTL、校验和、载荷及 TCP 序号，并检查出口不残留内部记账位。
- 撤表后另外注入同一原包的迟到副本。模拟器把退役时间设在当前时刻之后一秒，要求同一键不能借用桶内其他位置，另一个键可以进入同桶空位，迟到副本只能丢弃。随后将时钟条件移到允许复用的时刻，检查旧键可再次绑定。这是一秒保护窗口的边界测试，未测物理 DMA 最长滞留时间。
- 旧版实测于虚拟机，重拨后的 UDP 上行发出 7 包却记成 8 包、608 字节。修正后，普通回退和撤表回退两组均为 UDP 每向 7 包、532 字节，TCP 每向 7 包、496 字节。TCP 每向包含一个 40 字节握手包。普通连接跟踪仍刷新超时，已经记账的原包不再增加计数。只对试用版应用[内核补丁](target/mt6890-ppe.diff)。

复核表项、桶号与计数窗口时，`RG_FACTORY_B` 使用[序号 7 演练的 `FACTORY_B` 目录](UPGRADE_SIM.md#序号-7-双槽候选)。它应包含同机 AB256 旧 B 的 `rootfs.ubi`、`root_ro.sig` 和 `boot-verified.img`。`firmware.sim.ab` 读取的同一份根镜像名为 `root.squashfs`，不能直接套用该目录。

```sh
RG_FACTORY_B="$FACTORY_B" RG_FLOW_LINUX="$FLOWS" python3 -B -m unittest tests.test_foe_factory
```

### MT6890 实机固定帧的 VLAN 对照

序号 9 B 分别试启同一份 `ppe-probe` RAM 镜像（SHA-256 `709544c44550cdae6cfac1f867c232eafdc5a8100aa9cc7ae31f251a454b1d5d`）。每次提交前确认硬件表为空，各提交一帧。第二次仅在以太网头插入 `81 00 00 07`，MAC、IPv4 头、UDP 头和载荷相同。原始回执在本机 `work/firmware/log/probetrial9/{learn,learn-vlan}.sample.json`。

| 命令 | 返回 RXD4 | 原因 | 描述符索引 | 占用 / 匹配 |
| --- | --- | --- | ---: | ---: |
| `learn` | `0x2028ffff` | `0x03` 选项头异常 | 32767 | 0 / 0 |
| `learn-vlan` | `0x202b48e3` | `0x0d` 查表未命中 | 18659 | 0 / 0 |

两次来源端口均为 5，返回帧与各自发送的完整样本一致。对这个固定报文，加标签使返回原因从解析异常变为查表未命中。18659 落在预测四路桶 18656–18659 内，但扫描没有找到学习表项。验证硬件改写仍需观察绑定表项的实际命中、计数增量和翻译后的报文字节。

### 预绑定 SNAT 和有线业务实测

固定 VID 7 的 UDP 帧命中预绑定槽 18656，RXD4 为 `0x202d88e0`，同槽计数从 0 增至 1。回 CPU 的完整报文与预期 SNAT 结果逐字节相同，标签已剥除。见本机 `work/firmware/log/probe-static-vlan/sample.json`。

带标签的普通转发镜像 `24a6c84ce0c28f918fad541f07b3170728a05959ab83a9ccdf485068bce07c5e` 在序号 9 的临时 A 槽上验证了一条真实有线 IPv4 HTTPS 连接。客户端收到 HTTP 200；按 conntrack 正反向四元组计算的桶分别为 4696 和 22136。两方向在同次采样均命中对应槽，`same_flow=1`。上行硬件计数增加 5，观察到 5 次改写回包；下行增加 7，无回退或丢弃。原始记录为 `work/firmware/log/ppe-business-vlan-wired/matched.json`。

重拨至 `ccmni2` 后，对同一公网目标的第二组有线 HTTPS 请求在 TCP 建连阶段超时，记录为 `SYN_SENT [UNREPLIED]`。这些连接未达到驱动接收已建立流的条件。该次超时记录在同目录 `redial-short.json`。

同一签名镜像另一次实测，WAN 从 `ccmni1` 换到 `ccmni2`。有线 HTTPS 在重拨前后均返回 200，分别命中上下行槽 11988/25572 和 5032/9152。重拨后，同连接硬件计数上行增加 4 包、下行增加 14 包，上行 4 包均观测到地址改写。再通过新接口查询运营商 DNS 22 次，全部收到有效响应；同一 UDP 流的两个物理槽 24436/26332 均增加 2 包。三次采样均核对了正反向连接四元组，`same_flow=1`，两方向均无回退。原始记录在 `work/firmware/log/ppe-redial-field-v2/`。

## MED-MCU 队列交接

这条路径与 CPU 辅助转发分开。原厂 5.15.150 和同机 LK 的[指令回放](../tests/test_medmcu.py)验证了 4,046 个合法基址、十段布局和初始化消息。LK 在本次启动的设备树中提供 16 字节小端描述符，长度 0x330000，基址按 64 KiB 对齐。分段用去 0x328700 字节。不能沿用以前日志的地址。固件区另占 256 KiB。

[设备树检查](../kernel/src/include/linux/rg500l_med_of.h)要求两类独立的 no-map 预留各一份，检查其他静态预留的每一段与描述符区均不重叠，并核对邮箱通道。未通过就不进入队列初始化。`rg-ports` 的 `descriptor=matched` 只表示描述符和对应的预留相符，不能证明内存所有权或运行状态。

| MBOX 2 消息 | IPI | 起始字 | 字数 | 通知位 |
|---|---|---|---|---|
| 交付队列 | 11 | 0 | 18 | 0 |
| 收包 | 12 | 20 | 2 | 10 |
| 停机 | 13 | 18 | 1 | 9 |
| 停机回包 | 14 | 22 | 2 | 11 |

每个通知位覆盖两个 32 位字。初始化消息首字为 0，随后依次为段 1、2、4、5、6、7、合并的 8 与 9、段 3 的地址和大小，末字为 1500。[交接接口](../kernel/src/include/linux/rg500l_med_link.h)要求同一所有者提供映射及排空、发送和停机检查。重复的收包通知合并处理。MED 接管发送队列 0、1，AP 只能在交接成功后查询和使用队列 2、3。停机时先停止本地收发，再[限时等待](../kernel/src/include/linux/rg500l_med_stop.h)发送返回和相应的确认。原厂的 5/5 回包走复位分支，不能作为正常停机确认。等待超过一秒、DMA 仍忙或握手失败都会保留队列，禁止该实例重启。

```sh
make firmware-sim-med FW_JOBS=12
python3 -B -m firmware.sim.med work/firmware/sim/board
```

第一条只在 `work/firmware/sim/med` 编译并链接完整 ARM64 内核，检查 CCCI 和 MED 接口符号。第二条使用下节的普通模拟内核和[模拟所有者](sim/med.c)，不读写硬件。已验证 10 种生命周期场景和 10 种异常设备树。这些是离线与模拟结果，不构成当前可用能力。真实平台尚缺固件就绪、共享内存所有权、硬件邮箱中断和 FDMA、MDMA 的完整交接。没有注册物理所有者，未打开端口 10。含该接口的实验内核会被[镜像检查](image.py)拒绝。

## 模拟命令

先完成默认蜂窝版构建，再运行 `make firmware-sim-board FW_JOBS=12`。[准备脚本](sim/prepare.sh)会在 `work/firmware/sim/board` 单独编译 6.18.67 ARM64 模拟内核及模块，保留原有 NAND 模拟目录。以下 `LINUX` 指该隔离目录，不得指向实机内核。需要 ARM64 交叉工具链、dtc、fdtoverlay、QEMU 及已核验的蜂窝输入。A 目录和摘要见[序号 7 双槽候选](UPGRADE_SIM.md#序号-7-双槽候选)。

```sh
LINUX="$PWD/work/firmware/sim/board"
# GPIO_SIM=y
python3 -B -m firmware.sim.controls "$NEW_A" "$PIN_A" "$LINUX"
python3 -B -m firmware.sim.controls "$NEW_A" "$PIN_A" "$LINUX" --lights
# SPMI=y，含 Module.symvers
python3 -B -m firmware.sim.spmi "$LINUX"
python3 -B -m firmware.sim.spmi "$LINUX" --irq
python3 -B -m firmware.sim.ppe "$LINUX"
# RTC_CLASS=y、RTC_INTF_SYSFS=y、RTC_DRV_PL031=y，关闭 RTC_HCTOSYS 和 RTC_SYSTOHC
RG_RTC_LINUX="$LINUX" RG_CELLULAR_PACKAGE="$PACKAGE" python3 -B -m unittest tests.test_rtc
# USB=y、USB_DUMMY_HCD=y、USB_CONFIGFS_F_FS=y、USB_CONFIGFS_ECM=y、USB_CONFIGFS_ACM=y
# USB_NET_CDCETHER=y、NET_NS=y、PACKET=y。ACM 用于串口共存，NET_NS 用于隔离 ECM 两端。
# CLIENT 是仅供虚拟机用的 ARM64 musl 客户端目录，含 usr/bin/adb、sbin/ip 和 usr/lib 下的依赖库
RG_ADB_LINUX="$LINUX" RG_CELLULAR_PACKAGE="$PACKAGE" RG_ADB_CLIENT_ROOT="$CLIENT" python3 -B -m unittest tests.test_adb
```
