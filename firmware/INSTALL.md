# RG500L-EU 安装、6.18.55 A 槽迁移与历史恢复

> **当前状态（2026-12-20）**　A 槽运行 500L 出厂 Linux 6.18.55 单槽迁移系统，已确认；B 槽保留序号 15（6.18.67）回退系统。A 槽已通过启动、配置持久化、LAN 管理、USB 枚举、5G 下载和一次重拨的对应范围验收；长期稳定性、双槽 6.18.55、回退 B、USB ADB/AT 和下载模式返回仍未验收。6.18.67 的 EL2 排查保持停止，本迁移不构成重启该排查的授权。
>
> A 槽的系统组成：未改动的原厂压缩内核与设备绑定 DTB（入口 `0x40000000`），完整 500L 根卷；移除了 `S99zmtk_boot_done` 自动确认/克隆入口，禁用 `S001restore` 的共享升级包导入，禁用原包 `sysupgrade`/`upgraded`，改用槽绑定的 `80_mount_root`，并由 `rg-stock-trial` 提供试启回退与确认。四份 `/dev/mtd3ro` 控制均为 `0f0001000e000100`：A 优先级 15、已确认、重试 0；B 优先级 14、已确认回退。B 槽未迁移到 6.18.55，系统分区未改写，其启动自动修复保护仍保留。

迁移前的序号 15 双槽基线属于历史记录，见[当前基线](../ROADMAP.md#当前基线和写入保护)；失败过程和停止要求见 [EL2_FAILURE.md](EL2_FAILURE.md)。6.18.55 的单槽迁移入口、写入范围和验收边界见[下节](#stock-kernel-618)。

## 只读维护

A 槽 6.18.55 的只读维护入口是 LAN SSH/LuCI，不提供 ADB shell（ADB 显示 `offline`）。B 槽 6.18.67 的历史只读查询入口仍可使用：

```sh
python3 -B -m firmware.resident9 status 85ab540ba4c147b0f2315567060e92d0e912e237770434d00be5387c0d7dcc63
```

A 槽状态依据 `uname -r`、`/proc/cmdline`、`/etc/rg500l-stock/slot`、`/tmp/rg500l-stock-boot-complete` 和四份 `/dev/mtd3ro` 控制记录；B 槽状态依据已保存的 `rg-ab status` 回执。没有新授权时不要执行 `apply`、`replace-boot`、确认、切槽或恢复命令。四份记录不一致或控制区报告 ECC 异常时保留供电和现场。文件摘要一致不构成写入授权，不能据此切槽。

**升级入口**　A 槽没有开放本项目受控的在线升级入口；其原包 `sysupgrade`/`upgraded` 已在迁移根中禁用。B 槽 6.18.67 的 `rg-ab check-archive`、`apply-archive` 和 v2 `sysupgrade` 仅适用于序号 14、15 的历史部署，不得用来写入 6.18.55 A 槽。LuCI 双槽页只读，网页端没有刷写入口。入口存在不构成重新刷写授权。

两槽不持续同步配置。源码默认登录已固定（[identity.py](identity.py) 的 `DEFAULT_LOGIN`）；A 槽当前 root 凭据来自本次迁移，B 槽沿用序号 15 批次，不能用源码默认值推断任一槽的实际密码。虚拟机内的[共享介质演练](UPGRADE_SIM.md#共享虚拟-nand-回退)没有实机执行方式。

<a id="stock-kernel-618"></a>

## 500L 出厂 Linux 6.18.55 迁移（A 槽已确认）

**A 槽已通过对应范围验收；B 槽未迁移。** `make firmware-stock618-verify`（默认 `make`）只读核验固定 6.18.55 原包，不编译内核，不签发或写入设备。单槽迁移由 [stockrelease.py](stockrelease.py) 生成设备绑定目录包，[stockinstall.py](stockinstall.py) 在 B 槽已确认的现场执行一次受保护写入，[stocktrial.py](stocktrial.py) 提供 300 秒试启回退和显式确认。项目独立面板已从构建中退出，首页由原生 LuCI 接管。移植以 500L 完整出厂根为起点，不从 v6 快照或序号 15 根叠加新内核。

### 验收结果与开放项

| 项目 | 结论 | 证据范围 |
| --- | --- | --- |
| A 槽启动与确认 | 已通过对应范围验收 | 6.18.55；`ubi.mtd=29 bootslot=a`；四份控制 `0f0001000e000100` |
| A 槽根与写层 | 已通过对应范围验收 | `/rom` 只读 SquashFS；`/overlay` UBIFS 可写；正常重启后保持 |
| A 槽管理 | LAN 已通过对应范围验收；USB 仅枚举 | LAN SSH、LuCI 登录与 modem API；USB `2c7c:7003` 枚举，ADB/AT 未验收 |
| A 槽 5G 下载与重拨 | 已通过对应范围验收（样本） | NR-SA n78、IPv4v6、设备侧与 LAN NAT 下载、一次重拨 ≤6 秒、MDEE 0 |
| A 槽长期稳定性 | **未验收，不列为可用能力** | 日志环约 2.5 分钟；未跑长稳、断电或长期蜂窝 soak |
| A 槽 USB ADB / AT | **未验收，不列为可用能力** | ADB `offline`；RNDIS 未接入网桥；ACM 无 AT 应答 |
| B 槽迁移 | **未验收，不列为可用能力** | B 槽保留序号 15（6.18.67），系统分区未改写 |
| 双槽 6.18.55 同步、回退 B | **未验收，不列为可用能力** | 未执行；A/B 当前不是同一发行版 |
| 下载模式自动返回 | **历史实测失败 / 6.18.55 未验收** | 6.18.67 进入 DA 后未自动恢复管理口 |

A 槽仍使用带 `--diagnostic` 参数的 `boot.img`（`panic=8 oops=panic initcall_debug ignore_loglevel ramoops.*`）；切换非诊断启动需要后续单独更新 MTD27。`/rom` 仍为约 104.5 MiB（432 LEB），包含未使用的代理套件、静态库和驱动；缩小 ROM 需要重打包 SquashFS。原厂 6.18.55 内核仍把全部 50 个 MTD 分区暴露为可写；`/proc/hnat` 在 LAN NAT 测试中为 0 条，转发使用软件路径。`eth1` 在约 50 分钟内出现 16 次 2–6 秒链路下降，另有 13 分钟链路 up 但主机未收到帧的未解释时段，归因未定；`/etc/modules.conf` 的 7 条模块黑名单和 `atcid` 重新启用尚未做下次启动复验。以上均为开放项，不作为已修复或已加固能力。

### A 槽 overlay 加固与 USB 修复

以下改动只在 `/overlay`，可逆，未改写 MTD、内核、DTB 或 SquashFS。防火墙、权限、服务/日志和 USB gadget 已随一次正常重启验证；模块黑名单与 `atcid` 修正的下次启动复验仍待完成。

- **管理暴露**　`fw4` 默认 input 为 DROP/REJECT；`ccmni*` 归入 `wan` 区，`input_wan` 以 reject 结束。`dropbear` 仅绑定 `lan`；`dnsmasq` 仅监听 LAN 和 loopback。
- **写入与权限**　移除 30 秒 `/etc/ccmni-traffic` cron 写入；锁定 `guest`；清理 `/etc/shadow` 重复项；移除 `/etc/rc.local` 对 `/etc/config/system` 的 `chmod o+rw`。`/etc` 下无 world-writable 文件。
- **服务与日志**　停用 32 个未使用或损坏的服务；`logd` 环从 10 MiB 降到 512 KiB；`lsmod` 从 177 行降到 164 行。重启后空闲 RAM 使用从约 215 MiB 降到 152 MiB，进程从 350 降到 222，日志从约 14 行/秒降到 2–3 行/秒。
- **`atcid` 必须保持启用**　原厂 `ql_datacall` 等待 procd 服务列表中的 `atcid`；停用会使 WAN 报 `SERVICE_IS_NOT_READY` 并停止拨号。已重新启用，`ifup wan` 在 ≤5 秒恢复。
- **USB gadget**　移除内核不支持的 `ecm.gs8`/`ncm.gs8` 创建步骤后，USB `2c7c:7003` 在重启后自动枚举。RNDIS 仍为 DOWN 且未接入网桥；ADB 为 `offline`（`adbd_usb` 依赖镜像未提供的 `service.adb.enable` 属性）；ACM 无 AT 应答（`atci_service` 未启用）。

上述加固中，模块黑名单与 `atcid` 修正的下次启动复验仍待完成。

### 固定输入与来源核验

基准目录为 `private/firmware/reference-500l-6.18.55/`，输入为 `ota/Cyber500L_cpe_op618_1019-ota.bin`，SHA-256 为 `d85c3078950e67a3023383bebd211183c3c622a312ca52c8416d6dc0ba406bf1`。只接受原包的五个普通、唯一成员 `vendor_info`、`lk-verified.img`、`boot-verified.img`、`root.squashfs`、`root_ro.sig`；重复项和其他成员拒绝。LK 仅作来源核对。保留同包 OpenWrt SNAPSHOT、目标 `gem6xxx/evb6890v1_64_cpe`、177 个 6.18.55 模块及其同包依赖和厂商启动服务。选摘的 `rootfs-src/`、`rootfs-key/` 不能代替完整根。

主机入口为 `make firmware-stock618-verify`，实现于 `firmware/stock618.py`；旧生产入口验证的是 6.18.67。入口只读取固定包，以 [mtk.boot_tree](../kernel/mtk.py)、[ubi.root_volume(..., fresh=True)](ubi.py)、[ubi.payload](ubi.py) 与 [mtk.check_013424_pair](../kernel/mtk.py) 验证原 boot、卷 0 和分离根签名。

| 对象 | 固定值 |
| --- | --- |
| OTA SHA-256 | `d85c3078950e67a3023383bebd211183c3c622a312ca52c8416d6dc0ba406bf1` |
| 原 gzip SHA-256 | `29edd5b7216c240794e97ea1e607a80ff5a17cc284fc6d66f10acf9bf1dac8e6` |
| 解压 AArch64 Image SHA-256 | `d898e962a1329c0569868f3f4a82681bee0171128a9a2d7a00f69e202fddad33` |
| 根 `bytes_used` | `109504088` |
| 根前 `109504088` 字节 SHA-256 | `fd2460ead5c9a1eb7fb6df44580858b7dff4a1b41de13c72c7974b504247d3ad` |
| 验签使用长度 | `109504096`，取 `ubi.payload` 的返回值 |
| Android v2 页大小 | 2048；外部 ramdisk 与 second 均为零 |

错误输入在解包发布前拒绝。同包根已核实含原生 LuCI 首页，不含项目面板的旧首页、`panel.ut` 模板和专属静态目录三项标记。按 `modules/SHA256SUMS` 核对全部模块，对照根内包记录保留 CModem、CCCI/MIPC、MED 与拨号栈。不要安装本项目 6.18.67 kmod、重编驱动、导入旧 `rg-modem` 竞争管理或复刻面板。

`all` 已指向上述离线核验，旧 `kernel-probe` 仅作具名历史入口；新的默认不经过 `world` 或 `disk.compile_kernel()`。归档及镜像留在 `private/`、`work/`。

复核命令（仓库根）：

```sh
sha256sum private/firmware/reference-500l-6.18.55/ota/Cyber500L_cpe_op618_1019-ota.bin
```

`make firmware-stock618-verify` 验证以上指纹、模块与页面。分别改动一字节的 boot 和根卷作为拒绝样本。已只读验证：原件均通过 013424 来源信任锚，均被当前项目的 `mtk.check_pair` 在 cert1 拒绝。不得更改现有验证器来兼容外来信任锚。

### 生成 AB256 单槽候选，保留已确认 B

数据与代码分离。保留原厂压缩 Image 逐字节不变，以原 boot 内的 DTB（SHA-256 `6f56ac2b1efb4b606d37edcbd403b0dd3048b889705d8d4edff0e6cd32551471`）为底，仅处理必需的板级和槽位参数。[kernel.pack.unsigned(kernel, dtb)](../kernel/pack.py) 已支持关键字 `kernel_addr`，旧调用者默认仍为 `0x40080000`；原包离线复现使用原头 `0x40200000`，本机候选使用 `0x40000000`。用原 gzip、原 DTB 和原地址 `0x40200000` 先逐字节重现原 Android 头及 payload，再生成槽专用 boot；已验证直接使用旧默认封装会产生不同头。新候选使用本机已验证对 LK 有效的签名材料与模板重新签验修改过的 boot、root，并保持来源与目标两种验证分开。不写 LK，也不替换其密钥。

A 对应 boot/根签名/根分区 MTD 27/28/29，B 对应 40/41/42。用 [firmware.mtdpolicy.check_factory()](mtdpolicy.py) 对照 50 项 AB256 布局、同机分区记录与两份 PMT。签名 DTB 含 `ubi.mtd=28 mtdpath=/dev/mtd45`，历史 live DTB 含 `bootslot=b ubi.mtd=42`，并指向共享 `user_data` 写层。500L 包内 LK 有改参逻辑，其主载荷与本机保留 LK 不同。本机 LK 配合此内核对 A、B 的最终传参 **unverified — confirm first**：先用同机 LK 及已保存的参数核对，若它按两槽正确替换，直接复用原 DTB；仅在证实仍保留错误索引且接受槽专用参数时，改该槽 DTB 的根选择字段，保留基带、MED、保留内存及外设节点。只接受目标槽卷 0 作只读根、同槽卷 1 作配置写层；冲突或重复的根参数、共享或对端 overlay、未核实的 mtdpath 映射均阻止发布。不能将外机 live DTB 作为目标 DTB。

原 `root.squashfs` 是 UBI 容器：PEB 262144、页 4096、LEB 253952，卷 0 占 **432 LEB**。本机 A/B 各 256 MiB，现有 [abmedia](nand/abmedia.c) 和设备验包器仅支持 **24–32 LEB**，且使用固定容量映射数组。成品内核的 `CONFIG_MTD_UBI_BEB_LIMIT=2`，老项目为 20。新介质按改后 SquashFS 页对齐长度计算真实根 LEB，分别以两端坏块预留及实际坏块数核对可用空间，配置卷取两端均容纳的容量。旧 `root.check_space()` 可作保守上限；`940 - root_lebs` 不是成品内核实测容量。用隔离的 AB256 NAND 副本验证两份原子卷表、同槽空 UBIFS 和实际挂载后容量；分别测试错槽根/签名、坏卷表及空间不足的拒绝。不要放宽旧 v2 上限、复用小根数组，或把出厂 autoresize 初装卷表直接刷到现有扩容槽。

单槽试用根去掉 `etc/rc.d/S99zmtk_boot_done` 自动确认/克隆入口，禁用 `S001restore` 对共享 `/data/sysupgrade.tgz` 的自动导入。核对 `S000mount_all` 的分区别名、共享数据挂载和 fstools 在 `mount_root` 前采用的 overlay 选择；全新同槽配置不得落到共享 `user_data`，也不得还原旧首页。保留同包基带所需服务，禁止试用期间网页或后台发起升级，不运行原包 `sysupgrade`。不能指望删掉 rc 链接的普通文件 overlay 自动覆盖旧镜像，必须在完整根的私有解包目录内落实并复查链接和内容。用与 WAN、LuCI 无关的限时试启及恢复路径保护 B；在隔离介质上证明未确认 A 能返回原 B、B 启动也不会触发旧事务重写对端，才进入实机阶段。

首迁使用专用于“已确认的序号 15 B → 试启 A”的受保护入口，依据本机状态绑定 USB、boot ID、PMT、四份 misc、B 身份、上传摘要、锁与未挂载的目标。只准备 A 的根、根签名、boot，写与 `sync` 全部成功后才准变更试启控制；中途失败停止，不自动复写或回读目标 NAND。旧版 `kernel/trial.py`、`firmware/install.py` 固定旧 B，现有 `rg-ab apply-archive` 会启动完整双槽流程，均不作为此处的现成命令。

`mtdpath=/dev/mtd45` 是成品内核读取同机硬件签名的参数，不是配置写层。已沿用旧移植的芯片信息/签名校验方法：当前 `raw1` 和原机备份中的签名均被未改动的 6.18.55 内核公钥接受，无需恢复或改写该分区。候选只补入经过该校验的芯片 ID，配置写层由同槽卷名、MTD 号和启动前检查绑定。

保留 LK 的固定内核加载窗口为 40 MiB。原头 `0x40200000` 的窗口结束于 `0x42a00000`，覆盖本机 Preloader 先预留的 pstore `[0x42880000,0x42960000)` 及 minirdump；该 LK 要求分配器返回地址与请求完全一致，否则在解压前停止。500L 同包 LK 有窗口裁剪逻辑，本机保留 LK 没有。当前 [stockboot.py](stockboot.py) 因此把目标入口设为 2 MiB 对齐的 `0x40000000`，40 MiB 窗口止于 `0x42800000`；不改 gzip、LK 或根卷。原厂头的逐字节复现与目标封装分开验收。依据为同机 LK 指令和实机 B 引导日志的空闲/保留区，修正版仍须通过实机启动。

[stockrelease.py](stockrelease.py) 生成单槽目录包并核验签名、根/写层绑定、早期回退和晚期启动完成入口。[stockinstall.py](stockinstall.py) 的首次 `apply` 先安装 B 保护、把 A 标为不可启动，再固定写 29/28/27；任何写入或同步失败立即停止且不重发。修正早期引导问题的 `replace-boot` 必须绑定此前完整写入回执，根卷和根签名相同，只写 MTD27。这些操作不能用旧 `apply-archive` 代替。

试启就绪后，由设备端 `rg-stock-trial --confirm <本次 boot ID>` 在确认窗口内写入确认；`confirm-running.c` 是同一显式确认路径的独立维护二进制，只能在 A 已就绪、`.fs_state=2`、本次启动标记匹配且超过试启期限后使用。该确认只改四份控制记录，不重启设备。主机侧 [stockboot.py](stockboot.py) 负责设备绑定 boot，[stockrelease.py](stockrelease.py) 负责目录包与启动完成入口，[stockinstall.py](stockinstall.py) 负责写入和回执；三者均不替代人工授权。

### 实机验收记录与双槽后续

A 槽已完成单槽实机验收：正常重启后 `boot_id` 与 `/tmp/rg500l-stock-boot-complete` 一致、`.fs_state=2`、四份控制仍为 `0f0001000e000100`；LAN SSH 与 LuCI 登录、modem API、5G NR-SA n78 下载、LAN NAT 下载和一次重拨均通过对应范围验收，观测到的 MDEE/EL2 为 0。单次样本不构成长期稳定性证明。

双槽 6.18.55 部署尚未执行：B 槽仍为序号 15（6.18.67），未迁移、未复验其启动；A/B 同版同步、失败回退 B 和双向升级均未验收。制作 B 槽专用 boot、签名和根之前，必须先取得 B 槽可启动与回退的独立证据，不能直接恢复原包的跨分区整槽克隆脚本。另行部署时先确认实际活动槽、恢复材料与已存检查点一致，并保存以下证据：

```sh
uname -r
cat /proc/cmdline
cat /proc/mtd
cat /proc/mounts
ubus call system board
```

预期为 6.18.55、目标槽 MTD 29 的卷 0 为只读根、卷 1 为本槽配置。原 B 的可启动性、对端不被同步、限时返回 B 均须有独立证据。

通过 USB/LAN 进入同包 LuCI，验证 GET 首页、鉴权、状态页及 CModem 页面；验证 USB 管理、SSH、配置持久化和 WAN 侧管理隔离。第一版先验同包管理与拨号，再迁入项目已要求的管理地址（USB `192.168.77.1`、LAN `192.168.78.1`）和 [identity.py](identity.py) 初始账户策略。用户改过的账户走白名单迁移，不导入旧模块、拨号脚本或旧面板。

蜂窝验收记录实际基带版本、5G 制式回读及实际 NR 注册、动态 `ccmni*`，完成模组自身和客户端上下行、IPv4/IPv6 HTTPS 以及一次重拨，分别记录前后 MDEE 计数。单次业务成功只计为该样本通过。遇同签名异常或管理、回退失败，保留日志，返回已确认 B，不自动继续旧项目的 EL2 试验。OTA 不含 MD/DSP 分区镜像；不从 `vendor_info` 推定实机已升级基带，也不写校准分区。

A 通过并获人工确认后才制作 B 专用 boot/签名/根，按同样规则验收 B 的卷源、登录、网络及配置。双向升级、正常重启不重复写分区、失败返回上一可启动槽都要分别演练；这些回执具备后再启用受控双槽同步。保留两份独立槽位镜像及清单，不直接恢复原包跨分区的整槽克隆脚本。

<a id="现行-a-的启动计数保护"></a>

## 历史操作：序号 6 A 的启动计数保护

以下是 2026-12-17 序号 6 A 的历史操作。该版本曾在 UBIFS 配置层安装 `/usr/sbin/rg-abhealth`、`/etc/init.d/rg-abhealth` 和 `S99rg-abhealth` 启动链接。重置配置会移除这些文件。

离线构建使用已固定的序号 6 包、常驻 A 的签名 boot、改造前 21 分区备份及私有输出目录。输出目录本身必须不存在。旧验收内核和修复 DPMAIF 的候选各自绑定独立的内核及完整 boot 摘要，不能共用生成物。

```sh
python3 -B -m firmware.abhealth "$PACKAGE" "$BOOT_A" "$RG_AB_BACKUP" "$OUTPUT"
```

[设备工具](nand/abhealth.c)与[既有维护路径](nand/returnb.c)共用[控制区操作](nand/slotio.h)。已安装设备上可执行 `/usr/sbin/rg-abhealth "$(cat /proc/sys/kernel/random/boot_id)" --check`。该命令只检查，不写入。需要已确认的 A、开机超过 300 秒、管理就绪、无更新或失败标志、独占槽锁且本轮没有开始写入。检查 50 个分区及权限、PMT、引导链、两个签名、A 实际只读根和未挂载 B 的 123/889 卷表及逻辑根。遇到坏块、ECC 异常、计数越界、待确认或四份 32 字节记录分歧立即停止。

[开机服务](nand/abhealth.init)无自动重试，按开机时钟等待 310 秒。仅当双槽优先级为 15/14、两槽成功位都是 1、B 计数为 0 且 A 为 03–06 时，再做完整验签依据比对及第二次全区检查。00–02 不擦写。仅清四个副本的 A 计数字节，从末块到首块逐块同步、比对整个控制区和 ECC。写入前独占创建本次启动的标记，成功也不移除。共享 NAND 不是断电原子事务，发生故障保留供电、标记和日志，不补写或重试。服务不切槽、不确认候选、不重启。

`--check-download` 另要求有两次以上计数余量和实际绑定的重启模式驱动，检查 offset、mask、mode-download 三个值。当时的序号 6 只读根含旧升级程序，下载预检继续拒绝。这条历史命令不能推断当前 A/B 槽具备下载或进入 BROM 的能力；当前升级边界见文首。

[S11 离线校时](MODEL.md#开机离线取时)已装到配置层，重置配置会移除它。已装序号 6 的 A 未启用 USB ADB，旧包保持原样。

新开发构建使用同机原厂 `adbd_usb` 常开 USB ADB，项目不额外限制主机或命令。USB ECM 和有线 LAN 均开放 SSH 和 LuCI 密码登录，不开放公网管理。USB ADB、LAN SSH 与 LuCI 表单登录曾在序号 13 同版两槽维护中实测；序号 15 的 v2 CLI 部署已实测，USB ECM 仍按现场网络核对。各[独立试验镜像](RAM_LAB.md)仅供隔离验证，禁止当作在线包或用来覆盖已确认槽。

## 序号 8 首次迁移条件

[双向升级与自动同步](UPGRADE_SIM.md#序号-8-双向升级与自动同步)先在独立工作目录构建。当时的序号 6 和旧 B 不接受直接上传升级。只有整套模拟收据、本批独立摘要、同机备份、厂商工具和启动身份都通过检查，才进入现场验收。

| 主机入口 | 范围 |
| --- | --- |
| `python3 -B -m firmware.abfield preflight "$RUN"` | 只读复核发行和实际接入。未配置旧 SSH 身份时返回 `physical-entry-required`，不会尝试新密码 |
| `python3 -B -m firmware.abfield service-plan "$RUN"` | 生成独立的 PMT、misc 只读任务和差异检查结果。没有给出差异证据时，空列表不能证明两槽一致 |
| `python3 -B -m firmware.abfield status "$RUN"` | 只读核验历史签名、模拟收据和现场记录。可区分试验回退已证实和正式 A 已下发但未验收。仅报告留存证据，不证明设备当前状态，不可据此重发 |
| `migrate` | 会改变启动槽、清空两槽旧配置和重启设备。现场条件尚未验收，不作为日常升级入口 |
| `replace-a "$RUN" --previous-run "$OLD_RUN" --boot-id "$B_BOOT_ID"` | 仅用于已下发正式 A 后回到原 B 的现场。新批次须通过整套模拟。只写 A，先做禁止确认的回退试验，再试正式 A，到下载返回即停，不发起 B 同步。会重置 A 配置并重启 |

[历史恢复记录](abservice.py)证明过去在同机上恢复过 A 的一组分区和旧 B 的 16 个分区。仅从该记录不能推出厂商允许单独写入本次桥接 boot 或单独恢复原 boot。没有可用的旧系统登录时，这条入口仍被阻止。保留现有两槽，不通过连续断电耗尽次数。

旧 A 已通过 USB SSH 预检时，主机先监听原 USB 口，再核对本次启动身份和控制区摘要，发送一次普通重启。管理口断开后才启动厂商只读任务。此路径无需手动拔线。看到 Preloader 枚举仅说明出现了接入窗口。仍须核对实际握手、PMT、四份启动记录与正常返回。未接住窗口或结果不明时，保留本次记录并停止，不重复下发。新 A 的专用下载重启另行验收。

旧 A 普通重启时，Preloader v3 可以在 DA 读取前把 A 计数加一。计数达到 03 时等待原健康服务自然清零，其余字节必须保持一致。若 DA 读取及重启均成功，可在旧 A 已返回且未开始交换、或交换已完成且旧 B 尚未开始安装时，使用 `migrate "$RUN" --after-read "$RETURNED_BOOT_ID"` 接续。只接受同一批次的完整记录和实际返回的启动 ID，不重发已完成的操作。未握手、固件写入已开始或状态不明时禁止接续。
首次迁移须在旧 B 健康时先试启禁止确认的 A。记录旧 B、试验 A 和超时返回 B 的三次启动身份，回退成功后重新生成干净的正式 A。新 A 的初次确认、普通重启、下载返回分别核对计数 00、01、02。旧 B 只在这些条件和双接口、蜂窝实测都通过后才允许更新。

[轻量启动候选](UPGRADE_SIM.md#轻量启动候选)不对已安装的镜像做开机扫描、写前比对或写后回读。验签针对待刷包和发行清单。新 B 的重启验收要求启动 ID 改变、计数归零、四份记录一致和同步事务回执。首迁 A 的 00、01、02 要求保持不变。

## 序号 7 仅供离线验证

[候选构建和模拟](UPGRADE_SIM.md#序号-7-双槽候选)不提供设备写入、现场切槽或常驻确认命令。当时原 B 是唯一已确认的回退系统，不得用试验 B 覆盖它；当前 A/B 状态见文首。序号 7 的 A 也不能通过当时的安装器、旧同根升级或通用 sysupgrade 写入。各版本的计数工具和监测模块都绑定对应内核，不沿用旧配置层的可执行文件。

## 历史流程范围

**下文是 6.18.67 旧双槽流程，依赖当时的镜像、权限、引导与归档标签。** 当前 A 槽 6.18.55 和 B 槽序号 15 的根卷、登录方式和可写分区与旧版不同，下列旧命令只作历史证据，禁止重放或照抄它们切槽、试启、恢复。

仅适用于本项目验证过的 MT6890、1 GiB NAND、AB256 布局及指定回退环境。所有命令在仓库根目录执行。保留已确认的 B 槽，两槽共用启动控制记录。普通和限时持久化试用版约 300 秒后主动重启，只有专用常驻候选支持人工确认。B 的有线口名称可能不同于新系统。

刷写和恢复以擦除、写入及 `sync` 均成功为准，任一步报错即停止。写完不再自动回读目标分区，写入工具未报告的数据损坏可能要到启动或后续检查时才会发现。写前预检、启动控制记录核对、复用已有镜像和中断恢复前的状态检查仍保留。

## A 槽常驻

> **历史范围**　以下首版常驻 A、同根卷升级和首次安装流程对应序号 6 签名根时代，仅用于复核既有记录，不适用于当前 A 槽 6.18.55 或 B 槽序号 15。当前只读查询与升级边界见文首；没有新授权时不要重放本节命令。

### 本机已验收的首版

**首版常驻 A 已在本机验收，保留了已确认的原 B。** 首版验收已记为 `verified`，原主机名已恢复。配置保留和 5G NR 网页访问见[旧双槽验收记录](../ROADMAP.md#旧双槽验收记录)。请保留原标签、日志和签名包，勿重跑首版初装、试启动、确认或验收。后续维护见[常驻 A 同根卷升级](#常驻-a-同根卷升级)。

仅在复核原首版验收记录时使用以下 USB 状态查询。新候选的状态查询须遵守[升级中断处理](#中断处理)的条件。

```sh
python3 -Bu -m firmware.resident status \
  914c73058fea44a6a4999706471fb8f03374978680194813e1b4bfbe1a4ddf04 resident-a-1
```

首版预启动脚本只接受确认时的零计数。实机重启后计数为 1，脚本拒绝生成状态文件。保留 `work/firmware/resident/<内核摘要>/resident-preinit` 用于逐字节复验原签名镜像。首版不允许执行 `start` 或 `resume`。

主机仅对上述内核接受缺失状态文件的情况。须有本地确认记录、不同于试启动和原 B 槽的启动 ID、四份一致的已确认控制头、就绪的配置卷和超过 300 秒的运行时间。还须匹配只读脚本摘要和启动拒绝日志，且无确认失败标记。不能手工补状态文件。新版仍要求启动状态文件，允许已确认 A 在重启后的计数为 0 至 6，确认写入时的回读仍须为 0。

### 主机构建和只读预检

以下流程用于**新候选**，要求设备处于 `persist-clean-1` 留下的同机基线。保留原始备份、该轮日志和快照、`work/firmware/install/`、配套构建树、签名材料及管理员凭据。不要重新生成初装包、重跑四轮试用或用现场摘要替换基线。

仅在已确认的 B 上通过唯一的 USB 连接采集原厂内核的运行时权限。已有经核验的 `work/firmware/resident/policy.json` 时跳过 `capture-policy`，直接离线构建。重复采集只接受完全一致的结果。

```sh
umask 077
export TMPDIR="$PWD/work/firmware"
python3 -B -m firmware.resident capture-policy
make firmware-resident-image
```

仅常驻内核逐区沿用同机权限。本机 **50 个 MTD 分区全部可写**，包括 B 槽和校准区，误写可能破坏恢复能力。分区布局和尾部保留区不变。构建只在电脑上签验，产物保存在 `work/firmware/resident/`。

将构建末行的 `KERNEL_SHA256=…` 赋值复制到当前 shell。设置 `LABEL` 为从未使用的新标签，限 1 至 48 个小写字母、数字或连字符，首字符不能是连字符。全程沿用同一内核摘要和标签。

```sh
KEY="${KERNEL_SHA256:?请先设置新候选内核摘要}"
: "${LABEL:?请先设置未使用的新标签}"
python3 -Bu -m firmware.resident start "$KEY" "$LABEL"
```

不带写入开关的 `start` 只核对签名包、设备、B 槽、同机备份、未挂载的 A 槽、相邻分区、权限和 UBI，不占用标签。**缺少独立于 B 和 USB ADB 的可用恢复手段时，到此停止。**

### 试启动与人工确认

写入前确认独立恢复可用、供电稳定、USB 直连且电脑不会休眠。常驻命令互斥，期间不要并行刷写、构建或更改配置。写入版 `start` 独占新标签并自带预检。它只刷一次 `boot_a`（MTD 27），保留 MTD 28、已扩容的 MTD 29 和 B 槽镜像，随后更新启动控制并重启。OpenWrt 会正常写配置卷。

```sh
python3 -Bu -m firmware.resident start "$KEY" "$LABEL" --write-boot-and-reboot
```

主机通过 USB ECM 核对启动信息、四份控制记录、UBIFS 和本地健康状态，登录 SSH 和 LuCI。签验的是本地候选，设备端只比对启动信息，未回读启动分区验签。看到 `READY: resident pending` 和剩余秒数后，命令退出，设备计时继续。确认窗口从 A 开机算起，须在运行时间不足 240 秒时操作。无需 SIM、外网或网口。

**只有本次就绪后人工明确同意常驻，才执行一次下列命令。** 未同意或已超时就等待回退。不要把确认串到启动命令中。

```sh
python3 -Bu -m firmware.resident confirm "$KEY" "$LABEL" --confirm-a
```

`confirm` 要求仍是本次启动且 `system` 无待提交改动。它保存原主机名，提交测试名 `RG500L-A`（同名时用 `RG500L-A1`），再更新 `misc` 的四份控制记录，保留 B 的确认状态。更新无法保证掉电原子性。四份一致后才请求一次正常重启。**结果不明时先按下节查状态，禁止重发确认。**

正常重启后执行验收。若重启仍在进行，`verify` 会等待新的 A 启动。

```sh
python3 -Bu -m firmware.resident verify "$KEY" "$LABEL"
```

验收要求新启动为已确认 A（不再创建五分钟计时器），四份记录一致，UBIFS 就绪，SSH 和 LuCI 可登录，UCI 和运行中的主机名都保留测试值。本地通过后，如配置未被他人改动，工具恢复原名并重载，不再重启。

### 掉线与回退

保留 `work/firmware/log/$LABEL/` 下固定的 SSH 主机密钥记录和从 `1/` 起递增的私有尝试目录。每次尝试的 `state.json` 按 `prepared → pending → confirmed → verified` 推进。后续命令只认最新尝试。不要删改日志、换标签重跑或调用旧版恢复工具。

掉线或结果不明时，先只读查询。连不上 A 时最多等待 360 秒核对 B。

```sh
python3 -Bu -m firmware.resident status "$KEY" "$LABEL"
```

- `PENDING` 表示 A 未确认。查询不能代替就绪检查。未确认时，设备约 300 秒后复核控制记录，仍为本次候选才同步并重启回退。管理检查失败时主机会等待 B，不再写入。
- `CONFIRMED` 且显示 `normal reboot observed` 时，若尚未验收，继续 `verify`。`pending verification` 表示尚未核实正常重启。仅在确认仍运行原来那次 A、确实未重启且人工明确要求时，才可补发一次 `python3 -Bu -m firmware.resident reboot "$KEY" "$LABEL" --reboot-confirmed-a-once`，再执行 `verify`。
- `FALLBACK` 表示已回到已确认 B，A 候选和配置卷保留。仅当未开始确认且明确要再试时，执行 `python3 -Bu -m firmware.resident resume "$KEY" "$LABEL" --reuse-boot-and-reboot`。工具复核现有候选、签名、邻区和使用后的配置卷，新建下一次尝试，只安排启动，不重刷。再次就绪后须重新人工决定。
- `UNKNOWN`、控制副本冲突、写入出错或已确认 A 失联时，停止写入并保留现场。控制记录异常时计时器可能停止回退，确认后也不能依赖自动回 B。

### 蜂窝上网与升级

`firmware.resident verify` 先记录本地验收通过（`verified`），再在同一次启动中检查蜂窝上网。主机只走 USB 管理，最多等待 120 秒让 SIM、基带和 WAN 就绪。路由器经蜂窝默认路由请求一次 `https://example.com/`，须通过证书校验、匹配网页内容且接口收发计数增加。只有制式为 5G 且网页检查通过才算 5G 通过。

若报告“常驻通过，5G 待验证”，即使命令返回非零，本地验收仍然有效。4G 联网或制式不明时，网页结果单列。无卡、锁卡、漫游受限或缺少 APN 时，先处理相应条件。无需重跑 `verify`。

只复查蜂窝时，最新尝试须为 `confirmed` 或 `verified`，设备须已重启进入已确认的 A。以下命令不重刷、不重启，也不代替本地验收。

```sh
python3 -Bu -m firmware.resident cellular "$KEY" "$LABEL"
```

### 常驻 A 同根卷升级

**仅限本机已验收的首版常驻 A。** 写入前须取得针对本机和本次镜像的操作授权，核实独立于 B 和 USB ADB 的 MTK 救援入口及 DA 授权条件。须保证供电稳定、USB 直连、主机不休眠且无并行操作。条件不具备时停在预检。

须保留 A 的配置卷和本项目验收后已确认的原 B。原 B 与出厂镜像不可互换。本历史流程不使用通用在线刷写或 sysupgrade，`rg500l-upgrade-v1` 仅适用于限时试用；B 槽序号 15 的 v2 CLI 只适用于 6.18.67，二者不可混用，也不得用于 6.18.55 A 槽。禁止手改 `misc`、重放旧记录、套用旧选槽脚本、反复重启试错或用 LAN 代替 USB。

#### 恢复与选槽限制

- **历史救回**　2026-12-13 本机故障时曾独立于 B 和 USB ADB 经 BROM/DA 修复双槽的 `lk`、`tee`、`loader_ext` 和 `boot` 共八区。修复 A 前为 A 优先。修复 A 后、写入 B 的四个引导分区前，四份控制记录已一致显示 B 优先。修复 B 后才观察到 B 启动。优先级变化原因未证实。本轮未重新实测从健康 A 进入独立恢复模式及 DA 授权，不能保证救回或保留配置。
- **镜像不通用**　历史修复所用[工程包中的 O 包](../README.md#固件名称)（OCPU）的 `boot-verified.img` 长 6,571,648 字节，[原 B 校验](../kernel/trial.py#L97-L98)取 6,407,808 字节。按后者长度计算，两份镜像的 SHA-256 前缀依次为 `0fe84c506853` 和 `a1d6cd417659`，仅供区分，不作验签。历史 AB256 整包覆盖双槽，单独刷入后未能启动。工程包（F 包和 O 包）每槽根分区 64 MiB，原厂包（013424 原机备份）每槽根分区 280 MiB，两种布局均与本机 AB256 不兼容，禁止照搬这些方案。
- **计时器限制**　首版 A 确认后没有试用计时器。原 B 的 `rg500l_trial` 仅在 B 待确认且满足回退条件时才尝试返回 A，已确认 B 不会靠该计时器返回 A。`zmtk_boot_done` 只记录启动完成，不确认槽位。临时进入 B 但仍为 A 优先也无法通过预检。

#### 准备与 USB 专用维护

**本机实测**　准备通过，USB 重新绑定后恢复正常。从已确认、计数 01 的首版 A 分别执行只读检查和一次显式优先级交换，设备工具均返回 0。正常重启后观察到新的 B 启动，`install.guard` 和 `trial.check_running` 通过，原 B 镜像未重刷，两槽成功位保留，返回凭据核验通过。该次正常启动未使用底层深刷，不涵盖新 A 试启或常驻验收。

保留[首版验收记录](#本机已验收的首版)、固定 SSH 身份、同机备份和配套构建树。以下命令从仓库根目录分阶段执行。`KEY` 为新候选的 `KERNEL_SHA256`，`BOOT_SHA256` 对应完整签名镜像。为本次升级选一个未用过的 `LABEL`，从准备到验收沿用同一对参数。

1. `python3 -B -m firmware.residentupgrade check KEY` 仅在主机验签并核对源和目标，要求根卷、分区权限相同且启动镜像不同。
2. `python3 -Bu -m firmware.residentupgrade prepare KEY LABEL` 通过固定 USB SSH 备份白名单配置和 UCI 摘要，保存在主机准备目录 `work/firmware/resident/upgrade-<LABEL>/`。首版没有上传页。支持上传的版本可加 `--from-luci`，仅在 300 秒窗口内暂存并比对本地验签镜像。
3. `python3 -Bu -m firmware.returnb KEY LABEL` **默认只预检，不切槽、不重启。** [主机工具](returnb.py) 仅接受已验收首版 A 正常重启后的完整 legacy 证据、四份一致的 A 优先双确认记录（A 计数 01、B 计数 00）及就绪的 916 LEB 配置卷。核对配置无漂移、无待提交改动，检查挂载、分区权限、坏块、ECC、PMT 和两槽引导及根签名。读取未附加的 B 分区，校验其逻辑只读根。现场交叉编译的[专用工具](nand/returnb.c) 须匹配离线验收固定的 SHA-256，上传到内存后再核对摘要并执行只读检查。
4. **仅在决定切换时**单独执行 `python3 -Bu -m firmware.returnb KEY LABEL --select-confirmed-b-and-reboot`。重做预检后先在主机准备目录独占创建 `returnb-started`。设备工具加锁，仅交换四份记录的优先级，保留两槽成功位、计数和其余数据。从末块到首块逐块同步、复核整个控制区和 ECC。主机再核对四份控制头，全部符合才请求一次正常重启。共享控制区更新不具备掉电原子性。

重启应答丢失时工具只等待观察，不再发送重启。须经 USB ADB 观察到新的启动 ID 和启动完成标记，确认 B 优先、双槽仍成功、A 计数未变，仅允许 B 计数在许可范围内变化。前后两次分区保护检查之间核验实际 B 启动参数、同机身份、引导镜像、根签名、逻辑根、系统版本和可写 UBIFS，要求 B 已挂载、A 未附加。通过后才在主机准备目录写入 `returnb-verified`。**该标记仅证明已核实原 B 运行，不能作为新 A 的升级或验收结果。**

#### 从原 B 升级

**首次实机试启**　原 B 上 `apply` 预检通过。显式写入只更新并同步 `boot_a`（MTD 27），未自动回读固件，另行更新启动控制。新 A 待确认时 USB SSH 和 LuCI 登录通过，白名单 UCI 配置导出摘要 6/6 与 `prepare` 时一致，无待提交改动。此次未确认，也未手动重启。到期后 `status` 核实已回到已确认的原 B。

**本机首次同根卷升级验收通过。** 回退后在原 B 重新预检通过，升级专用 `resume` 复用已装镜像，未重刷。第二次试启就绪，六项配置比对通过后单独确认一次。正常重启进入新 A，USB SSH 和 LuCI 登录通过，测试主机名跨重启保留，随后已恢复原名。白名单 UCI 配置导出摘要 6/6 与准备时一致，`verify` 退出码为 0，记录为 `verified`。**已完成的标签勿重复操作。**

**续试限制**　保留同一 `KEY`、`LABEL`、准备目录和 `work/firmware/log/$LABEL/1/` 原记录。不得向过期尝试发送 `confirm`、沿用旧授权、重复 `apply` 或重刷。仅当首次尝试已就绪、从未开始确认且已回退到已确认的原 B，取得本次新授权后，才可用升级专用 `resume` 复用同一候选一次。独立恢复、供电和 USB 条件不变。

[apply](residentupgrade.py#L349-L411) 在预检前后检查所有升级准备目录。只要存在维护标记，就必须恰好是本次目录内的 `returnb-started` 和 `returnb-verified`，后者绑定 `KEY`、`LABEL`、首次升级前的 B 启动 ID 和完整控制值。缺失其一、冲突、再次重启或控制值变化均停止。完全没有维护标记时仍须独立通过原 B 和已安装 A 的完整预检。

升级专用 `resume` 要求最新记录仍是完整的 `1/` 待确认尝试，无主机名变更、确认或补发重启痕迹。已有的 `returnb-verified` 只与 `1/` 记录的原 B 启动 ID 和控制值核对。回退后的 B 必须是另一次启动，须重新通过原 B 身份、B 已确认且 A 未确认、已安装新 A 镜像、A 未挂载、配置卷、相邻分区及权限检查。准备记录、签名包和固定 SSH 身份必须一致。

| 接口（均以 `python3 -Bu -m` 调用） | 操作边界 |
| --- | --- |
| `firmware.residentupgrade apply KEY LABEL` | 默认仅预检，复核原 B、已安装 A、扩容卷、相邻分区及权限，不切槽、不创建尝试。`READY: upgrade preflight only` 不允许确认 A |
| `firmware.residentupgrade apply KEY LABEL --write-boot-and-reboot` | 重新预检后才创建升级尝试，仅替换 MTD 27，保留根签名、配置卷和 B，再更新启动控制，试启待确认的新 A |
| `firmware.residentupgrade resume KEY LABEL --reuse-boot-and-reboot` | 仅限上述回退情形。独占新建 `2/`，保留已确认的原 B 和 A 配置卷，只更新启动控制并重启试用已装的新 A，不重刷、不自动确认。就绪前记录本次续试凭据 |
| `firmware.resident confirm KEY LABEL --confirm-a` | 必须单独执行。仅在最新尝试本次 `READY: resident pending` 后、同次 A 开机不足 240 秒且已获明确常驻授权时确认一次。确认成功后请求一次正常重启。未确认约 300 秒回退 |
| `firmware.residentupgrade verify KEY LABEL` | 正常重启后单独验收。只认最新的首次 `1/` 或能复核首次记录、准备材料及续试凭据的专用 `2/`，不接受通用 `resident resume` 或后续尝试。核对新 A、原主机名和白名单 UCI 导出摘要，不访问公网。日志已为 `verified` 时只读复核。配置不符时保留备份，不覆盖现场 |

#### 中断处理

掉线、写入或同步失败、复核报错或结果不明时，立即停止操作，保留供电、现场、日志和标记。设备端写前创建的锁标记仅在本次启动内有效，主机上的 `returnb-started` 跨重启保留。已有任一主机维护标记时禁止再次执行 `returnb`。不得删除标记、换标签重试、补写、重刷或重发切槽、重启及确认请求。

仅当写入版 `apply` 已创建本次升级尝试目录并保存有效状态时，才使用 `python3 -Bu -m firmware.resident status KEY LABEL` 查询。仅完成 `prepare`、返回 B 或默认预检，或尝试记录不完整时，均不要对目标标签执行该命令。回到 B 不能证明旧 A 已恢复。

## 首次安装前的准备和只读检查

**以下首次安装和重复试用流程仅适用于 6.18.67 时代扩容前的设备。** 当时的 A（首版常驻 A）已扩容，当前 A 槽 6.18.55 和 B 槽序号 15 均不适用以下步骤。

1. 保证供电稳定，保留 USB 数据线和独立恢复手段。检查电脑不会休眠，控制连接不会随模组重启而中断。安装期间不要同时运行其他刷机、构建或自动重启程序。脚本无法确认外部电源可靠性。
2. 在确认的 B 槽执行 `python3 -B -m firmware.backup`。首次备份要求 A 的启动分区仍是指定的 `22-clean` 原件，两个原始签名根卷完整。已有备份只复验，不会覆盖。私下另存 `private/firmware/original/` 和同机恢复材料。B 的运行中 UBI 快照只供核对只读内容，不能当成离线整卷恢复包。
3. 执行 `make vendor` 和 `make firmware-install-image`。本机必须具备签名材料、同机厂商组件和 ARM64 构建环境。签名、凭据和厂商文件不得提交。保留本轮 `work/firmware/install/`、配套构建目录和校验文件，避免下次构建覆盖。工具还会核对当前构建树的内核和设备树。
4. 仅首次安装时执行只读预检 `python3 -B -m firmware.install`。若 A 不符合原始备份，先查清变化。RAM 试用会改变 boot_a。先保存需保留的内容，核对整分区摘要后再决定是否恢复。已扩容的 A 槽不要用初装包覆盖。本机完成限时持久化试用后请看 [A 槽常驻](#a-槽常驻)。

## 受监控的首次试用

执行下面的写入命令将替换 A 的系统、配置卷、根签名和启动镜像。标签必须为本地未使用过的名称。全程保持供电。

```sh
python3 -Bu -m firmware.bench first-a --install-a-and-trial
```

程序把候选包保存在 `work/firmware/log/first-a/install/`，按 MTD 29、28、27 写入并同步，随后安排未确认 A 启动。不能将三份文件拼接后写入，不能用 LuCI 通用升级入口。

检查 `/rom` 是否来自 `/dev/ubiblock0_0`，UBI 0 是否只读附加 `rootfs_a`（MTD 29），`/overlay` 是否为 tmpfs。控制机同时需要获得 LAN 和 USB 地址，才能通过两条管理链路的验收。试用脚本会暂时修改并撤销 LAN 的 UCI 配置，不会提交配置。回到 B 后复验 B 启动镜像、签名根卷、PMT 和 ECC。管理检查失败与回退失败需要分开排查。

## 重复试用和恢复

- 回到已确认 B 后，`python3 -B -m firmware.install --check-installed-a` 只读比对已安装的三份候选数据。用 `python3 -Bu -m firmware.bench repeat-a --reuse-installed-a-and-reboot` 重测完全相同的候选。它更新启动控制并重启，不重写三个 A 分区。任一分区不符就退出。
- 若安装中断，先确认 B 是否正常启动、分区是否仍匹配且恢复材料完整。**恢复会覆盖 A 现有数据**。只有要放弃 A 当前内容时，才在已确认的 B 上执行 `python3 -Bu -m firmware.install --restore-original-a`。恢复按同机快照逐项比对，跳过已匹配分区，可在中断后重新执行。完成后留在 B，不会安排启动。
- 如果 B 无法启动、启动控制副本不一致、出现坏块或不可纠正的 ECC 错误，停止使用这套安装流程。USB ADB 恢复依赖 B 仍可工作，未覆盖引导器损坏或深刷恢复。

## 隔离的 UBIFS 试启动

仅供本机验证，必须先通过[单块实验](../ROADMAP.md#m5-写入实验)和[隔离内核签验](PERSISTENCE.md#隔离的-ubifs-实验)。准备可靠供电、受控 USB、独立恢复手段和同机备份。只接受 A 槽仍为本轮初始安装包、配置卷尚未使用的设备。核对目标设备，保存本轮内核摘要，选用从未使用的实验标签。

```sh
# 只读预检
python3 -Bu -m firmware.ubitrial "$KERNEL_SHA256" "$LABEL"
```

预检通过后，显式追加 `--write-ubi-and-reboot-twice` 才会刷写。主机从已确认的 B 槽分别装入两份实验 `boot_a` 并安排未确认试启动。每次回到 B 后检查本次日志、整组分区、签名根卷及相邻分区。成功只恢复原试用 `boot_a`，保留已扩容的 A 槽 UBI 和已确认 B。此实验不会把 A 设为默认启动槽。

若中断，保留供电、原始日志和构建材料。先在确认的 B 槽用相同参数追加 `--inspect-interrupted` 做只读分类。仅在状态已知且核查通过后，才可用 `--restore-boot-only` 恢复已知的实验启动分区。不要重做第一轮、强制恢复整卷或用下节单块恢复工具处理本实验。出现分区状态未知、启动记录不一致、不可纠正 ECC 或新的内核错误时，停止写入并保留现场证据。

若第一轮已有明确的 `RG-UBI seed PASS`，但主机回读时停止且尚未开始第二轮，可在已确认 B 上保存未挂载的 MTD 29 主数据到私有文件。核对文件长度和设备摘要，再用 `python3 -B -m firmware.ubiprobe --replay-seed SNAPSHOT` 在模拟盘副本上验证标记。原快照含私有数据，勿分发。

只有回放成功，才可将回放打印的整分区摘要传给 `python3 -Bu -m firmware.ubitrial "$KERNEL_SHA256" "$LABEL" --continue-verify "$SEED_SHA256"`。这会重新检查设备、实验启动镜像、分区摘要、先前保存的日志和当前 pstore，只安排一次 `verify` 并在回读通过后恢复试用版启动镜像。已存在 `verify` 目录、日志不匹配或快照变化均会停止，不得删除目录或重新初始化来重试。

## 通过 USB 验证限时持久化

以下是已有的限时试用工具说明。四个阶段已在本机完成，后续按[当前计划](../ROADMAP.md#开发顺序)只检查改动的功能，无需重跑四轮。

只适用于完成上述隔离实验、已恢复只读试用版 `boot_a` 的设备。准备[限时持久化镜像](PERSISTENCE.md#限时持久化试用)，保持同机备份、构建材料和已确认的 B 槽。保留稳定供电和 USB 数据连接。试用期间不要修改配置或同时运行其他刷写程序。

`KERNEL_SHA256` 取持久化镜像复验输出的内核摘要。首轮 `SNAPSHOT_SHA256` 使用隔离实验完成后已核对的 `verify/mtd29` 整分区摘要。后续每轮使用上一轮回到 B 并完成回读后打印的 `MTD29 SHA256`。每轮使用一个新标签。若现场摘要与已知记录不符，先检查变化，不要将未经核对的现场摘要作为基线。

```sh
# 默认仅预检，无须切槽
python3 -Bu -m firmware.persisttrial "$KERNEL_SHA256" "$LABEL" \
  --snapshot-sha256 "$SNAPSHOT_SHA256"

# 一次未确认的 A 槽启动，默认只观察管理服务
python3 -Bu -m firmware.persisttrial "$KERNEL_SHA256" "$LABEL" \
  --snapshot-sha256 "$SNAPSHOT_SHA256" --write-boot-and-reboot --phase observe
```

`observe` 核对 USB 管理接口、镜像摘要、UBIFS 写层、分区保护、看门狗、管理服务、防火墙、基带自检与 LuCI 登录。无需运营商在线。主机不发出配置修改命令，OpenWrt 首次启动仍会自动写入默认配置。其余阶段各用一次独立启动。先用 `save` 独占创建 `/etc/config/rgpersist`，再用 `check` 核对文件内容及 UCI 读值，最后用 `clean` 核实并移除测试文件。不得覆盖已有同名配置。只在模拟器中恢复出厂设置。

试用计时器约 300 秒后触发重启。回到 B 后，工具先核对现场并保存 MTD 29 配置卷所在分区的快照，再恢复原试用启动镜像。结果中的 `target boot_a` 记录恢复目标的预期摘要。日志及含私有配置的快照保存在 `work/firmware/log/$LABEL/`，不得分发。中断后保留本轮原始参数及日志，使用原来的内核摘要、标签和**启动前**的快照摘要，把写入选项替换为 `--inspect-interrupted`。核查通过后，`--restore-boot-only` 只恢复已知的启动镜像，保留配置卷。恢复成功不能代替管理验收。任何未知分区状态都应停止写入。

## 单块实验中断后核对

仅用于已用 `firmware.nfitrial` 启动的隔离实验。普通试用不使用这些选项。控制电脑发生内核 Oops、机器检查、坏页或软锁死时，工具会拒绝写入。先保留模组供电和现场日志，恢复控制电脑。避免再次启动实验或断电丢失 pstore。保留同机备份、实验的内核摘要、签名镜像对、相邻分区摘要以及试用包，核对完之前不重新构建配套内核。

从确认的 B 槽通过 USB 检查。使用构建时记录的 64 位十六进制内核摘要和本次实验标签。首次只读核对不刷写、不切槽，不依赖网口。

```sh
python3 -Bu -m firmware.nfitrial "$KERNEL_SHA256" "$LABEL" --inspect-interrupted
```

程序在 `work/firmware/log/$LABEL/recheck-*/` 保存本次过滤后的日志。先检查命令是否正常退出，再复核捕获的 console、dmesg 和完整分区摘要的判定。缺证据、分区与已知组合不符、镜像与同机备份不匹配时停止，禁止盲目恢复整个 A 根卷。

| 判定 | 含义 |
| --- | --- |
| `restored` | A 三件套已完全一致，无需写入 |
| `restore-boot` | 根卷含空白尾块且与试用包一致，仅需恢复已知实验 boot_a |
| `erase-then-restore` | 实验 boot 和整个根卷恰好匹配编程状态，还须核对程序成功标记、两份坏块表位置和版本及无故障日志 |

复核通过后，显式使用 `--finish-interrupted` 替换只读选项才会进行恢复。程序从头复核，绝不再次执行编程阶段。只有完整匹配编程结果才安排一次独立的擦除试启动，回到 B 后核对根卷全长、相邻分区及本次日志。恢复试用 boot_a 后仍停留在 B。恢复成功与实机编程、擦除测试通过分别记录。

旧版实验若未记录 `program/previous.sha256`，跨启动留存的旧 Oops 会阻止自动恢复。仅当本次 console 明确显示驱动保持只读、探针拒绝且未开始擦除，根卷仍匹配空白尾块时，可在上述两条命令中附加 `--prior-dmesg-label 先前试用标签`。要求先前日志早于实验，且文件全部字节与当前**未过滤**的 dmesg 记录一致。该选项只允许恢复已知的 boot_a，不能触发擦除试启动，不能用于已有基线的实验。
