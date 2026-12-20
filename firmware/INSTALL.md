# RG500L-EU 500L 出厂 6.18.55 迁移：安装、只读维护与验收

> **当前状态（2026-12-20）**　A 槽运行 500L 出厂 Linux 6.18.55 单槽迁移系统，已确认；B 槽保留序号 15（6.18.67）回退系统。A 槽已通过启动、配置持久化、LAN 管理、USB 枚举、5G 下载和一次重拨的对应范围验收；长期稳定性、双槽 6.18.55、回退 B、USB ADB/AT 和下载模式返回仍未验收。
>
> A 槽的系统组成：未改动的原厂压缩内核与设备绑定 DTB（入口 `0x40000000`），完整 500L 根卷；移除了 `S99zmtk_boot_done` 自动确认/克隆入口，禁用 `S001restore` 的共享升级包导入，禁用原包 `sysupgrade`/`upgraded`，改用槽绑定的 `80_mount_root`，并由 `rg-stock-trial` 提供试启回退与确认。四份 `/dev/mtd3ro` 控制均为 `0f0001000e000100`：A 优先级 15、已确认、重试 0；B 优先级 14、已确认回退。B 槽未迁移到 6.18.55，系统分区未改写，其启动自动修复保护仍保留。

本文只覆盖 6.18.55 迁移线。B 槽序号 15 的历史部署、EL2 失败记录和原生 OpenWrt 构建属于分支 `XZH/wrt`，不在本分支维护。单槽迁移入口、写入范围和验收边界见[下节](#stock-kernel-618)。

## 只读维护

A 槽 6.18.55 的只读维护入口是 LAN SSH/LuCI，不提供 ADB shell（ADB 显示 `offline`）。B 槽 6.18.67 的只读查询仍可在该槽上执行 `adb shell /rom/usr/sbin/rg-ab status`；该命令属于 B 槽上的历史系统，本分支不提供它的构建或写入工具。

A 槽状态依据 `uname -r`、`/proc/cmdline`、`/etc/rg500l-stock/slot`、`/tmp/rg500l-stock-boot-complete` 和四份 `/dev/mtd3ro` 控制记录；B 槽状态依据已保存的 `rg-ab status` 回执。没有新授权时不要执行 `apply`、`replace-boot`、确认、切槽或恢复命令。四份记录不一致或控制区报告 ECC 异常时保留供电和现场。文件摘要一致不构成写入授权，不能据此切槽。

**升级入口**　A 槽没有开放本项目受控的在线升级入口；其原包 `sysupgrade`/`upgraded` 已在迁移根中禁用。B 槽 6.18.67 的 `rg-ab check-archive`、`apply-archive` 和 v2 `sysupgrade` 仅适用于序号 14、15 的历史部署，不得用来写入 6.18.55 A 槽。LuCI 双槽页只读，网页端没有刷写入口。入口存在不构成重新刷写授权。

两槽不持续同步配置。A 槽当前 root 凭据来自本次迁移，B 槽沿用序号 15 批次，不能用任一槽的凭据推断另一槽。虚拟机内的共享介质演练没有实机执行方式。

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

原 `root.squashfs` 是 UBI 容器：PEB 262144、页 4096、LEB 253952，卷 0 占 **432 LEB**。本机 A/B 各 256 MiB，6.18.67 主线原有的 `abmedia` 和设备验包器仅支持 **24–32 LEB**，且使用固定容量映射数组；本线改由 `stockmedia.py` 按真实根 LEB 生成。成品内核的 `CONFIG_MTD_UBI_BEB_LIMIT=2`，老项目为 20。新介质按改后 SquashFS 页对齐长度计算真实根 LEB，分别以两端坏块预留及实际坏块数核对可用空间，配置卷取两端均容纳的容量。旧 `root.check_space()` 可作保守上限；`940 - root_lebs` 不是成品内核实测容量。用隔离的 AB256 NAND 副本验证两份原子卷表、同槽空 UBIFS 和实际挂载后容量；分别测试错槽根/签名、坏卷表及空间不足的拒绝。不要放宽旧 v2 上限、复用小根数组，或把出厂 autoresize 初装卷表直接刷到现有扩容槽。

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

通过 USB/LAN 进入同包 LuCI，验证 GET 首页、鉴权、状态页及 CModem 页面；验证 USB 管理、SSH、配置持久化和 WAN 侧管理隔离。第一版先验同包管理与拨号，再迁入项目已要求的管理地址（USB `192.168.77.1`、LAN `192.168.78.1`）和固定的初始账户策略。用户改过的账户走白名单迁移，不导入旧模块、拨号脚本或旧面板。

蜂窝验收记录实际基带版本、5G 制式回读及实际 NR 注册、动态 `ccmni*`，完成模组自身和客户端上下行、IPv4/IPv6 HTTPS 以及一次重拨，分别记录前后 MDEE 计数。单次业务成功只计为该样本通过。遇同签名异常或管理、回退失败，保留日志，返回已确认 B，不自动继续旧项目的 EL2 试验。OTA 不含 MD/DSP 分区镜像；不从 `vendor_info` 推定实机已升级基带，也不写校准分区。

A 通过并获人工确认后才制作 B 专用 boot/签名/根，按同样规则验收 B 的卷源、登录、网络及配置。双向升级、正常重启不重复写分区、失败返回上一可启动槽都要分别演练；这些回执具备后再启用受控双槽同步。保留两份独立槽位镜像及清单，不直接恢复原包跨分区的整槽克隆脚本。

