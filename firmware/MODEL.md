# RG500L-EU A-only 型号固件

## 支持表和迁移边界

| 范围 | 接受条件 | 核对证据 |
|---|---|---|
| 板型 | RG500L-EU AA、MT6890、`cyber,rg500l-eu-aa`、`mediatek/mt6890` | 运行设备树、板型与包内兼容信息一致。其他修订未验证 |
| 引导 | 经过独立核验的固定 A LK，已运行配套 A-only 系统 | 设备交付记录及运行中的 bootslot、chosen、分区保护和四份控制记录。系统标志不能代替 LK 来源记录 |
| 闪存 | 1 GiB NAND，AB256 的 50 项 PMT，页 4096 字节、块 256 KiB | 按 [物理布局](../kernel/ab256.dtsi) 核对名称、顺序、偏移、容量、写权限、ECC 和 UBI。原 B 空间未重分配 |
| 写入 | 只允许 rootfs_a、rootfs_sig_a、boot_a | 当前系统和 RAM 阶段均检查。无 B 回退，不更新 LK、PMT、misc、基带或校准区 |
| v1 | 旧版固定 A 同机升级器 | 已验收的 LAN 修复包 SHA-256 为 `d77d6294bd507cb5eab98bd9e75aa58919094d11ac8abdaea65e811702810323`，仅作旧协议样本。旧协议核对只读根的 USB 两端地址摘要 |
| 迁移 | 已确认 v1 来源、同机地址和原发布信任 | 一次性私有 v1 包安装 v2 升级器，保留配置并转换登录策略。重新登录核对身份及地址后才能单独进行 v2 更新 |
| v2 | 已迁移或已有 v2 的合规设备 | 同一发行方、系统类型和兼容集合使用同一份签名包。拒绝未知协议和旧格式回落 |
| 其他系统 | 原厂双槽、非本工程系统、未知引导器或布局 | 不提供直刷包。初装、救援、变更分区另行验证 |

实机操作独立于构建。先核对机外备份、独立 MTK 救援能力、稳定供电和唯一维护会话。预检不通过不提交。提交后写入或同步失败、结果不明时立即停止，保留现场和日志，不重试、不强制重启、不自动回读目标分区。换根后单独刷回旧 boot 无法恢复。禁止照搬早期双槽流程。

只有两台符合支持表的实机分别用相同 SHA-256 的包完成升级，且各自配置、MAC、主机身份、USB 管理、首页、蜂窝 DNS 与公网 HTTPS 都通过，才认定跨机可用。模拟结果单列。原有单机 LAN 修复记录见[路线图](../ROADMAP.md#当前基线和写入保护)。

## A-only 发布序号 6

**已通过[免短接 Preloader 入口](README.md#免短接进入-preloader-的实测顺序)向本机 A 槽写入序号 6 蜂窝版。** [现场记录](../ROADMAP.md#当前基线和写入保护)区分写入结果与启动验收。此次使用独立下载任务和带本机配置的 UBI，仅更新 A 槽根卷、根签名和 boot。没有将 v2 包交给 v1 升级器，也没有写入 misc、LK 或 B 槽。

| 本地候选 | 字节数 | 根卷 / 数据卷（LEB） | SHA-256 |
|---|---:|---:|---|
| `work/firmware/rg500l-cellular-v6/sysupgrade.bin` | 12627141 | 24 / 916 | `3151932d373a8f940358bbd0fa58e1830fcc0b903dac9317069ce6838eed0e4b` |
| `work/firmware/rg500l-management-v6/sysupgrade.bin` | 10384563 | 16 / 924 | `276c70dcd673ba5c7c98ce04060eaff9af63e7afa2fe64f330c14a440f5c855b` |

已分别构建、验签并核对清单，配套 PMIF 和 SoC 实验模块仍独立编译。序号 6 的物理升级器、独立预检及主机离线计数检查均比较四份完整的 32 字节记录。前 16 字节按原格式检查，后 16 字节只检查一致性，不要求是特定值。任一副本短读或分歧均停止。预检阈值不变。参阅[回放边界](#启动计数离线回放)。

本轮用 qemu-arm 回放匹配的 Preloader 分支，用 qemu-aarch64 和隔离的模拟分区验证物理升级器拒绝异常输入。整机模拟 NAND 没有真实的 misc 分区，迁移及保留和清空配置的上次整机演练记录属于序号 5。该轮未做实机验证。后来在本机通过双槽引导运行了序号 6 的签名根，详见[恢复记录](../ROADMAP.md#当前基线和写入保护)。

追加的隔离检查使用序号 6 蜂窝版的已验签 SquashFS、本机配置归档和已初始化的 24/916 LEB 双卷镜像。QEMU 使用模拟内核和匹配的防火墙模块，禁用网络。已验证逻辑根、UBIFS 只读探测、写层挂载、配置恢复完成标志、管理防火墙和首页模板。未运行物理启动链，未验证浏览器登录或真实拨号。单机恢复材料含私有配置，不随源码分发。

## A-only 发布序号 5

本地候选，沿用 v2 协议和序号 4 的重启保护。序号 5 验收时旧机计数为 05，不满足安装或重启条件。当时未执行实机迁移、刷写或模块加载。

| 本地文件 | 字节数 | 根卷 / 数据卷（LEB） | SHA-256 |
|---|---:|---:|---|
| `work/firmware/rg500l-cellular-v5/sysupgrade.bin` | 12627141 | 24 / 916 | `0d740f84759ea102cf61aa078f9c15972df2b022d37e0ae7fb0a20366c43d713` |
| `work/firmware/rg500l-management-v5/sysupgrade.bin` | 10384563 | 16 / 924 | `873428850e4c7a68b25d779e83f084f1ffacfe00c18c20ea3dec26acfb4ef298` |

- `/usr/libexec/rg500l/power raw` 采集 `nrpa_ntc` 和 `ltepa_ntc` 的第一个温控阈值、回滞和对应冷却器，沿用 MD、RF、调频与空闲状态记录。可将多次采样按顺序送给 `power replay` 或主机端 `python3 -B -m firmware.cooling`。记录缺失时不推断已解除限制。发送记录须另采，`send-ok cache-matched` 只表示返回码和驱动缓存一致。
- `/usr/sbin/rg-ports` 分开报告 FunctionFS、配置链接、adbd、UDC、USB 角色、PCIe 与 PHY 配对及非桥下游设备数。无法观测时保留未知状态。ADB 授权、VBUS、PCIe 链路传输仍要实际验证。此命令还区分全局连接跟踪的 `[OFFLOAD]` 和 `[HW_OFFLOAD]`，最多统计 4096 条，超过标记 `truncated=1`。不输出连接地址，计数不能归因于某一条蜂窝流或充当 PPE 命中数。
- `python3 -B -m firmware.gnss < capture.nmea` 离线核对 GGA 校验和、时间、定位质量和坐标范围。每次 GGA 重新统计可见性，只接受后续完整的 GN GSV 汇总周期。区分报告可见卫星、报告零颗卫星和未知，不输出位置。未定位或零颗报告均无法证明天线无信号。
- `python3 -B -m firmware.audio < sample.wav` 对最多 16 MiB 的单声道或双声道 PCM16 WAV 逐声道检查静音、直流、交流 RMS 与满幅计数。双声道均有变化时检查逐样本相同或反相。只包含正负满幅的变化信号另行标记。这些分析不启动设备，无法证明实际录放或通话正常。

两份签名包均已复验，逐项核对 SHA256SUMS，并从最终 SquashFS 中核实诊断脚本与源码一致。管理版使用独立临时签名及模拟口令，在 QEMU 中用同一份包完成迁移、保留配置、清空配置、再启动与 HTTPS 登录。升级后的访客执行了上述两条诊断命令，验证缺少硬件时的输出以及合成 PA 样本回放。未将实验模块放入固件。

救援演练使用与工程摘要相符的 AB256 scatter、下载代理及历史 PMT（SHA-256 为 `e12b4466cb8024855b4f4f9ae922cc60af1230ebc9371839dc827f1cb08970d5`），配合蜂窝版序号 5 签名包和**合成的现场记录**，在临时目录完成 boot-only 材料生成和复核。013424 备份中的同名 PMT 摘要不同，不可替代。没有验证原厂引导转换、BROM 握手、现场根卷或实机恢复。

### 发布材料范围

移远在 [RG500L-EU 固件答复](https://forums.quectel.com/t/quectel-rg500l-eu-module-firmware/30448) 和 [后续说明](https://forums.quectel.com/t/rg500l-eu-new-firmware-module/47100/6) 中指向供应商、销售或当地 FAE。公开答复仅涉及获取途径。尚缺以下材料对应的再分发授权，候选包仅在本地保留。

| 材料 | 需与许可逐项对应的范围 |
|---|---|
| Quectel 基带用户态文件 | `rg500l-eu-mt6890-musl-v1`，以 [运行集清单摘要](full/runtime.py) 核对。需明确能否随第三方 OpenWrt 镜像分发及签发方、适用型号、版本、地域和附带条件 |
| MT6890 测试签名材料 | 证书模板、测试签名材料本身与签名后的 boot 和根签名分别确认。发行私钥不进入分发包 |
| 救援材料 | 原厂 scatter 和 [下载代理文件集](full/spflash.py) 分别确认，离线校验和配套工具不包含这些原件 |

## A-only 发布序号 4

**序号 4 验收时，旧机的独立预检拒绝迁移、升级和下载试验。** 当时运行的升级器和 procd 不含本次保护，新镜像不能保护安装它之前的重启。没有写入或清零 misc 的入口。

| 本地文件 | 字节数 | 根卷 / 数据卷（LEB） | SHA-256 |
|---|---:|---:|---|
| `work/firmware/rg500l-cellular-v4/sysupgrade.bin` | 12627141 | 24 / 916 | `df188139fe2708f10a1652e31ddd8e279bb2350348a43dfe413dd214754fa42b` |
| `work/firmware/rg500l-management-v4/sysupgrade.bin` | 10384563 | 16 / 924 | `3768ceed7268c1e2edd4864ef7f1d4cd4690d96af2739aae5bbbe7a019e50db8` |

两份包已通过签名复验及清单核对。已从两份最终 SquashFS 核对 procd 与 rgfull 包含新检查。旧版升级器不会因手头有新包而自动更新。正式升级协议仍为 v2，设备树沿用序号 3。

序号 4 在 QEMU 使用临时签名管理包完成同包迁移、保留和重置、再次启动与 HTTPS 登录。模拟内核没有真实启动控制分区，计数临界判断另由 ARM64 隔离测试和旧机只读预检覆盖。完整浏览器交互记录属于序号 3。

### 启动计数预检

仓库当前的独立脚本和新编译的 `rgfull` 还识别本机冷启动重建的 15/0 记录。该分支要求两槽已确认，更新类型、B 计数均为零，尾部 16 字节全为 FF，四份 32 字节记录一致。原 15/14 分支仍要求尾部逐字节一致。两条分支都核对 ECC 和启动余量。**已签发的序号 6 镜像内仍是原 15/14 检查**，不能用主机预检替代机内检查，禁止强制通过。

[独立脚本](full/startup-check.sh)通过已核对主机指纹的 USB 会话从标准输入执行，只读，不需要先安装新包。用 `sh -s -- migrate` 检查旧系统迁移及随后一次型号升级，`sh -s -- upgrade` 检查一次升级，`sh -s -- download` 检查下载和返回。只能在相应板型、A-only 标志、布局、两个已核对的 Preloader 程序段、健康介质和四份一致的控制头上判定。其他程序版本应独立审计，不允许换成现场摘要继续。

| 操作 | 当前计数上限 | 限制 |
|---|---:|---|
| 只读诊断 `/sbin/rgfull boot-count` | 6 | 仅报告记录是否可识别，不授权重启 |
| 单次升级 | 4 | 序号 4 在预检、准备、RAM 写入前核对。计数过高报 `boot-count-limit` |
| 迁移后再升级、下载后返回 | 3 | 两次分别预留一次可能递增。序号 4 的 procd 调用只读根中的 `rgfull check-download`，失败不启动关机流程 |

以上为保守准入策略。每次启动后都要重新检查。未改变普通 reboot、外部断电和硬件看门狗行为。暂时不能证明计数会自动恢复、物理双槽能回退或所有重启都会计数。独立脚本通过也不能替代签名、供电、备份及真实救援能力检查。

`download` 只读预检在判断重启余量前单独报告驱动参数、ubus 方法与 USB ACM 配置链接。查询失败或参数不匹配时拒绝下载。ACM 链接只说明配置，AT 下载指令和 Boot ROM 握手需独立验证。此次旧机通过固定身份的 USB SSH 报告 `binding=valid ubus=present acm=unseen`，四副本计数 05，拒绝重启。

#### 启动计数离线回放

`test_reconstructed_selection` 对 15/0 记录交叉回放计数 00–06、普通与异常启动、是否触发看门狗计数，共 28 种组合。计数 00–05 选择 A，计数分支会加一。计数 06 且未判异常时仍会把优先级改为 14/15 并选择 B，异常分支仍选 A。B 优先级为 0 不能保证永远只选 A。

使用本地核验过的 228500 字节 GFH 程序、Clang、LLD 和 qemu-arm 执行 `RG_PRELOADER="$PROGRAM" python3 -B -m unittest -v tests.test_preloader`。未提供材料会跳过，摘要不符会拒绝。只在临时目录装入[选定的 Thumb 代码和常量](../tests/preloader.S)，复位输入由测试提供，分区接口只读写合成的内存记录。不会执行引导入口、挂接设备、写 NAND 或输出可刷写镜像。

[回放用例](../tests/test_preloader.py)验证 A 优先级 15、B 优先级 14、两边更新类型为零时的几个分支。若以 05 进入选槽，本轮先请求 `loader_ext_a`，随后某些看门狗复位分类能使 A 计数变为 06。下次若读到 06，异常启动判断为假且 B 计数为零，即使 A 已确认成功也会请求 `loader_ext_b`。异常启动或两槽均超过 5 时观察到不同路径。回放不能确定一次真实重启的复位分类，也不模拟闪存写回成败、USB 握手或整机启动。

同一命令另行运行副本读取回放，输入四份独立的合成记录。读取接口只看测试内存，写回接口只记录目标和内容后返回失败。若最前面的记录可读且标记正确，它会直接进入缓存，即使余下三份不同，或该计数已超出 Linux 预检范围。首份失败时会继续查找，并可能尝试修复前一个块。不要依据多数副本自行选值，也不要把模拟写回请求视为修复成功。

### 独立 PMIF 和 RTC 实验模块

`make firmware-pmif-lab` 使用上次型号版构建的物理内核和工具链，将以下三个模块单独编译到 `work/firmware/pmif-lab/<内核摘要>/`。每个模块加载前核对 AA 板型、固定 A 动作和内核摘要。序号 6 的管理版和蜂窝版各有自己的目录。**这三份型号版模块与运行中的旧版内核不匹配，不能在旧机加载。** 模块没有内置或自动加载。型号版尚未实机验收。旧机仅运行过下述专用诊断版本。

#### 电源总线、时钟和电压

[PMIF 模块](pmif/rg500l-pmif.c)区分 MT6880 的 M、P 两个控制器。分别检查资源、AP 通道 2、四路时钟及固件初始化状态，注册后核对 USID 4 所属总线。P 侧只枚举，不提供读写方法。M 侧只允许向控制器提交限定的读请求和完成确认，**仍会写入控制器 MMIO**。忙时不抢占，超时后停止后续访问。没有 PMIC 寄存器写入、复位、时钟切换、调压或 IRQ 接管。识别范围为 MT6330 的 0x3010、0x3020 和本机读到的 0x3030。后者还要反序复读两字节并保持一致。旧机和型号版共用 MT6330 核心，只有通过身份校验才创建设备树中已启用的 RTC 和 AUXADC 子设备。只读模块不含下方独立采样器的触发接口。

- RTC 时间计数从 0x592 开始，年份基准为 1968。读取前后检查保护状态，跨秒只重试一次，拒绝非法月日和非闰年的 2 月 29 日。诊断属性 `rtc_status` 保留日历读数。早于固件基准 `fullimage.EPOCH` 的日期标为 `before_release`，型号版不会用该读数注册 RTC 或返回系统时间。`plausible` 仅表示通过下限检查，不能证明时间准确。未设置 RTC、闹钟或自动校时。旧机走时已观察，日期错误，离线取时和掉电保持仍未通过。
- `adc_diagnostics` 分通道报告已有结果、毫伏值或失败原因。遇到总线错误即停。原有 `adc_snapshot` 仍可用于离线解码。这两种快照都不能证明采样时间。
- IIO 只提供通道 0 和 5–8 的已换算毫伏值。读取期间最多观察八次，必须看到就绪位由低变高且结果有效。没有观察到转换则报错，不主动触发，也不拿缓存替代。BATADC 按设备树的 3:1 分压校验，`in_voltage0_BATADC_input` 沿用现有供电显示入口。尚未用参考电压核对实物接线和更新时序。
- PMIC 温区另需经核实的同机 12 字节 `t_e_data1@6c`，本机文件为 `/lib/firmware/rg500l/mt6330-t_e_data1.bin`。缺文件时只注册 IIO，校准格式或任一路参考值无效时拒绝 AUXADC 子设备绑定。四路为 `pmic`、`pmic_vcore`、`pmic_vproc`、`pmic_vgpu`。未获得本机这份校准，不能用 SoC 校准代替，也不能把单机数据放入通用包。
- 板温单路用 `python3 -B -m firmware.ntc 1 --tia WORD TRIM R_LOW R_HIGH`，四路用 `python3 -B -m firmware.ntc --snapshot TIA1 TIA2 TIA3 TIA4 TRIM R_LOW R_HIGH`。最后三项按只读属性 `ntc_trim` 顺序输入，来自 0x11f8、0x11d2、0x11d4。缺采样用 `-`，每路分别报告，任一路无效命令返回 1。四路的 TIA 地址与 `devapc_ao_mm` 共页，来源未确认，模块不映射该页，不发 SSPM 消息。

- `rail_status` 根据本机 Preloader 的 `mt6330_is_enabled` 与 `mt6330_get_voltage` 核对八路采用线性编码的供电。只读取固定使能位和反馈选择码。五路降压电源起点 400000 µV，三路 SRAM 起点 500000 µV，步进均为 6250 µV。检查设备树上下限及常开约束。使能状态中途变化、总线错误或无效码停止输出该组。关断时 `selector_uv=0` 表示未读选择码。不能将此值当作实测电压。

#### 独立单次 ADC 采样器

默认的 `make firmware-pmif-lab` 保持只读。仅在需要主动采样时单独执行 `python3 -B -m firmware.pmif.build --adc-once`，旧版另加 `--legacy-kernel "$LINUX"`。生成的 `rg500l-adc-once.ko` 与只读 PMIF 模块互斥，不自动安装或加载。与普通模块一样，须匹配所运行的内核摘要。

单次采样器的 `adc_once` 属性仅 root 可用，普通读取不会触发转换。旧机入口在 AUXADC 子设备，型号版在 MT6330 父设备。只接受一次带换行的 `sample` 请求。只允许已核验的 0x3030，要求初始化位符合参考且相应结果未就绪。按固定次序分别请求 BATADC、芯片、Vcore、Vproc、Vgpu 通道。请求会写 PMIC 转换触发寄存器，不能指定地址或数值，不执行保护解锁、复位、调压或 efuse 操作。通道忙、旧结果仍就绪、传输失败、读数无效时停止，不输出部分结果，不自动重试。成功后只返回本次五个结果字，不作持续采样。

请求表对照已签验 LK 的 `mt6330_auxadc_chan_specs` 和参考内核 `mediatek,mt6330-auxadc` 的通道表。参考驱动初始化序列末尾在 0x0fa8 的掩码 0x0a 下保留 0x02。诊断只比较这两个状态位，不能由此断言全部初始化都已完成。校准与参考电压仍需独立核实。

#### 旧版内核的实机采样

仅限已验签的 LAN 修复版。使用同一工具链、签名包对应的启动内存盘和内核配置，复原后逐字节比对完整 Image。复原目录是本地构建缓存，包含单机材料，不可分发。对已配套且已完成模块符号生成的内核树执行 `python3 -B -m firmware.pmif.build --legacy-kernel "$LINUX"`，只生成专用 SoC 和 PMIF 模块。构建器核对固化的 Image 摘要以及内嵌配置和 .config 的一致性，不接受只匹配版本号的内核。此命令不连接设备。

实机通过已核验身份的 USB SSH 将旧版专用模块暂存到 tmpfs，先对照摘要，再分别加载、采样并卸载。没有刷写、改时钟、改调压器或设定 RTC。旧内核没有 SPMI、IIO、RTC 和 thermal 框架。PMIF-M 通过平台总线绑定 MT6330，核对 USID 4 和芯片版本后分别创建 RTC 和 AUXADC 诊断子设备。父设备提供 `revision`、`rail_status` 和 `ntc_trim`，子设备分别提供 `rtc_status` 和 ADC 诊断。P 侧只读通道状态。卸载后子设备、驱动和暂存文件均已清理。

| 旧机实测项 | 观测结果 | 限制 |
|---|---|---|
| PMIF-M / P | 主时钟分别为 26 MHz、39 MHz，两个 AP 通道状态均为 0。M 侧读到 0x3030，初次被旧表拒绝，修订后双次读取一致 | 设备树 M 有 pmif_irq、rcs_irq，P 有 pmif_irq。现场无对应已注册中断，未验收新版 SPMI 子设备或 IRQ |
| MT6330 供电 | 八路均启用，Vcore、VMD11、VMD12、VSRAM_MD、VRFDIG 分别为 650、600、400、775、700 mV，VSRAM_PROC、VSRAM_CORE、VSRAM_RFDIG 分别为 850、750、850 mV | 选择码均在约束内，未实测输出电压，CCCI 弱供电钩子保持原样 |
| RTC、NTC | RTC 从 2010-01-01 17:46:51 走到 17:46:53。新驱动随后将该日期标为 before_release。三个 NTC 校准字节读取检查通过 | RTC 日期与系统日期不符，不能用作离线时间基准。未读取争议 TIA 地址 |
| AUXADC | 被动观察时五路均未就绪。初始化位符合参考。单次转换成功，BATADC 为 3954 mV，芯片、Vcore、Vproc、Vgpu 测温输入依次为 639、640、638、640 mV | 后四项是测温通道电压，不能当作对应电源电压。缺校准单元和独立电压参考。旧机未验证型号版 IIO |
| LVTS、调频 | 测温时钟已开启，136.5 MHz。`controller_state` 报告 EDATA、就绪、有效掩码均为 000。调频使能为 0 | 校准单元存在，但控制器未提供有效样本。没有有效温度、档位或动态调频证据 |

实机启动 ID、配置和 5G 状态保持一致，脚本清理了设备端临时文件，未出现新的内核异常。以上结果仅适用于此次启动。

#### SoC 测温和 CPU 空闲

[SoC 模块](pmif/rg500l-soc.c)通过设备树的 `e_data1` 引用核对校准单元。已核对签名 LK 的 `platform_atag_devinfo_data` 和本机启动属性。LK 传入的小端字数为 200，后面是 800 字节的逻辑数据。只解析其中偏移 0x1e0、长度 36 字节的校准单元，跳过四字节长度头。不映射物理 eFuse，不导出整份设备信息，不需要主机预置文件。校准缺失、全空、占位、默认值或不匹配时不注册温区。

在时钟已开启且稳定时，按 MCU、AP0、AP1 顺序读取 4、4、3 路，核对整帧 EDATA、有效位和范围。有效时注册 `rg-lvts1` 至 `rg-lvts11` 及供现有面板读取的 `soc_max`，最高温取自同一帧。单路异常会使该帧整体失效。校准不通过时保留 `lvts_snapshot` 供诊断，可用 `python3 -B -m firmware.lvts --efuse CELL < lvts_snapshot` 离线复核。上述 SoC 和 PMIC 温区只供按需读取，未启用自动轮询、阈值或冷却策略，不能充当过热保护。

频率属性用 `python3 -B -m firmware.cpupm KERNEL_TREE BOARD_DTB --snapshot frequency_snapshot` 解析，采集前后检查控制器使能、索引与状态，不设置频率。[WFI 模块](pmif/rg500l-idle.c)仅为四核 Cortex-A55 注册浅层 WFI，已有空闲驱动时拒绝冲突。可从两次 `power raw` 的 state0 使用次数和驻留时间计算增量。它不启用深度 PSCI，注册期间内核可能持有模块引用，不能依赖随时卸载。设备端负载、真实电压、唤醒和节电均待核实。

### 热管理与调频离线核验

四个工具均只处理已有样本，不打开设备、不改时钟或射频策略。参考偏移按 Cyber 6.18.55 解压后的 Image 记录，不能作为运行时寄存器地址。

| 工具 | 输入和已校验内容 | 仍需实机证明 |
|---|---|---|
| [PMIC 温度与电压](pmif/adc.py) | `python3 -B -m firmware.pmif.adc --efuse CELL < snapshot.json`。CELL 是同机 t_e_data1@6c 的 12 字节校准单元，单独解码 batadc 时可省略。输入为实验模块 `adc_snapshot` 输出的有效结果字，字段 batadc、chip、vcore、vproc、vgpu。四路温度独立校准，拒绝校准关闭、饱和及越界值 | 只读已就绪数据，不触发转换，不证明样本新鲜度、通道接线或温度精度 |
| [LVTS](lvts.py) | `python3 -B -m firmware.lvts < snapshot.json`。e_data1 为 36 字节的十六进制串，edata 和 msr 分别为控制器 4+4+3 排列的 11 个字。拒绝空白和整组默认校准、EDATA 不匹配、无效位和范围外温度 | MT6880 有效位的现场语义、传感器稳定和真实负载温升 |
| [调频及 Idle](cpupm.py) | `python3 -B -m firmware.cpupm KERNEL_TREE BOARD_DTB`。可用 `--registers` 传入 0x120 字节小端快照，`--power` 传入 power raw 帧。另加 `--simulate-limit-khz KHZ` 可按频表模拟临时上限及解除，保留原上限。实际记录单列频率、上限与驻留变化，策略或空闲状态集合中途改变则拒绝 | 模拟只反映最大需求下的可选档位。真实负载响应、供电反馈、唤醒和功耗待测 |
| [MD 与 RF 回放](cooling.py) | `python3 -B -m firmware.cooling < records`。读取 zone、cooler、end 帧，可补充同次跟踪得到的 send 记录。区分共享 MUTT、独立 PA、临界温区、滞回、发送失败和恢复。序号 5 起采集两路 PA，旧版须独立取得 | 驱动缓存和返回成功不能证明基带执行了限速，未开启主动控制 |

参考 `mt6330_read_efuse`、`mtktspmic_get_temp_convert_params`、`pmic_get_temp`、`mt635x_auxadc_read_raw` 的文件偏移分别为 0x737630、0x7378fc、0x737530、0x795300。LVTS 校准解包在 0x7363b0，温度换算在 0x7356d8 附近。未将任何参考机的 NVMEM 或真实个人数据写入源码或发布包。

## A-only 发布序号 3

历史候选，仍使用 v2 协议。此版不包含序号 4 的重启计数保护。以下保留原签验与测试记录。

| 本地文件 | 字节数 | 根卷 / 数据卷（LEB） | SHA-256 |
|---|---:|---:|---|
| `work/firmware/rg500l-cellular-v3/sysupgrade.bin` | 12627141 | 24 / 916 | `858219f4a29583f4d664b0500c53493b7826d903c8b47da3187bfe4cf7afe9ed` |
| `work/firmware/rg500l-management-v3/sysupgrade.bin` | 10384563 | 16 / 924 | `a151412211419711d221f86dd34a4a591cd3261f1c9adbe7a729926ccdd13816` |

ARM 验包器离线核对了 15 种组合。旧协议仅接受该机迁移包。蜂窝序号 1、2 接受蜂窝序号 3，管理序号 2 接受管理序号 3。跨类型替换、旧格式回落、蜂窝序号 3 重复安装均被拒绝。

两份包均在本机签验，核对了实际内核配置、SquashFS 里的可执行文件、服务启动链接、管理版与蜂窝版运行集边界，以及未预置短信和射频写入配置。序号 3 的蜂窝版仍需真实拨号、外设和跨机验收。未取得明确的 RG500L-EU 基带运行集及 MT6890 测试材料再分发许可，通用网站条款或其他产品线文档不能代替对应版本的许可。仅保留本地包，源码导出排除上述二进制材料。

### 本轮验收

- 从源码归档在无网络、无历史编译目录、无设备备份和发行私钥的临时容器中执行 `make firmware-model MODEL_VERSION=3`。使用主机现有工具、已下载且校验的源码与 npm 缓存，另生成一次性模拟密码哈希。公共系统 1085.3 秒，含管理版装配共 1183.32 秒。产出的未签名 Image 和 root.squashfs 通过清单核对。不同密码哈希和独立生成的本地软件源密钥会改变根摘要，此项不等于两份签名镜像逐字节复现。

- 序号 3 的管理版模拟包在 QEMU 两套独立身份上使用相同摘要，完成旧版迁移、保留、清空配置和再次启动。真实 LuCI 经过桌面和移动端显示、状态页卡片、诊断不可用提示、禁用短信、注销、重登、取消和损坏签名拒绝。模拟包有独立签名，不能刷入硬件。
- 现有 LAN 修复版仅做只读核对和 1 MiB HTTPS 小样。采集脚本输出能匹配当前内核、根和布局，基于该记录在临时目录生成并验证了相应 boot-only 材料。未运行 SP Flash。USB 下载样本 3.529 秒、约 2.38 Mbit/s，包含建连时间和远端服务器影响，不作为峰值。没有 72 小时长稳或新固件的物理网口、射频、短信、锁频实测。
- 原始 A-only 转换前的专用快照不可用，依赖该快照的 3 项 LK 测试跳过。当前可用的原厂镜像和另一次原机备份不能替代该快照。不要用非匹配样本重新签发 LK。

### LuCI 蜂窝工具

- **状态 → 概览**显示蜂窝卡片。点击进入**网络 → 5G 蜂窝网络**，读取信号强度、用量、可用温度和供电。无有效读数时不显示虚构数值。CSQ 是 0–31 的指标，和以 dBm 表示的 RSRP 分开。
- **网络 → 蜂窝诊断**按需查询小区、频段、ARFCN、PCI、RSRP、RSRQ 和 SINR，部分运行集只能返回制式和 RSRP。AT 页只能选择 CSQ、制式与 SIM 状态。日志摘要只统计有界样本中的记录、错误和超时数量，不公开原始日志。锁定频段和锁定小区分别操作，需先允许射频写入，再经页面确认。可能中断联网。
- **网络 → SIM 卡短信**只在点击后读取，支持单段 GSM 7-bit 和 UCS-2 收件，单条 UCS-2 发送上限 70 个基本多文种平面字符。未完成的分段、二进制短信等跳过。发送和转发可能计费，提交成功不能证明对方已收到。结果未知时不自动重发。
- 兼容的蜂窝版通过 root 所有、权限 0600 的 `/etc/rg500l-mobile.json` 显式启用写入。布尔字段 `send` 控制短信发送，`rf` 控制锁频写入，`forward` 还需 `send` 开启，并指定不同的 `from`、`to` 国际号码（带 +）。只转发匹配来源的新短信，不转发启用前已有的消息。切勿转发验证码或其他敏感内容。出厂不提供该文件，不随升级归档恢复。用户权限由独立的 rg500l-sms、rg500l-mobile ACL 管理。
- `ubus call rgstats status` 返回最近 120 个 30 秒样本。计费统计以运营商为准。仅累加同一接口连续有效样本的差值，断线、重拨、计数回退、采样间隔过长和重启都重新取基准。历史曲线留在内存，累计值变化时每六小时及有序停止时保存到 `/etc/rgstats`。异常断电可能损失最近增量，重做配置卷时不迁移该文件。

### 板级诊断与测试范围

- `/sbin/rgfull boot-count` 仅供含此工具的真实 A-only 系统 root 执行。只读检查已确认 A 的四份控制记录和 ECC，计数诊断范围 0–6。Preloader 存在计数写回路径，未实际触发异常复位，不清零、不回写 misc。免短接下载需要独立恢复条件，离线调用检查不能代替真实 BROM 握手。
- `/usr/libexec/rg500l/sensors` 只读有效温区和已处理的电压，`--diagnose` 区分 PMIF、PMIC、LVTS、AUXADC 和 RTC 的枚举与绑定。`/usr/libexec/rg500l/power status` 读取内核导出的频率、Idle、MD/RF 温区和冷却反馈，`raw` 采样供 `replay` 离线比较。未绑定时不推断芯片温度或保护状态。主机可用 `python3 -B -m firmware.ntc 1 100000` 对照板载 NTC 表，输入必须是实测欧姆值。通道 1–4 分别为主板、NR PA、LTE PA、RF。不能把 ADC 码直接当成欧姆。
- 保留 USB ECM 与 USB 2.0。可选 `rg_ports.usb.at` 设为 1 后下次创建 gadget 时尝试加入 ACM，失败回到 ECM。仅支持 `AT`、`AT+CSQ`、`AT+CPIN?` 和有效缓存。没有通用基带透传。试用构建可单独选择 `RG_TRIAL_USB3=1` 或 `RG_TRIAL_IDLE=1` 做有独立恢复手段的 RAM 实验。两项均未在发布镜像激活。
- `/usr/sbin/rg-ports` 查看 USB 实际速率、双口载波和收发、CCMNI、PCIe 绑定，`/etc/rg-led-status` 查看灯的注册与触发器。按键和供电事件写入 rg-controls 日志。RESET 长按五秒只记录模拟恢复，未执行清空、关机或重启。

### 初装、救援和跨机记录

[改造前的同机备份](UPGRADE_SIM.md#同机恢复材料)已找回并核对，包含全部 16 个 B 槽分区。固定 A 阶段保留了 AB256 地址空间并清空了 B。后续已用同机备份恢复 B。现有型号包和以下仅修复 boot_a 的工具都不能重建 B 槽。历史副本和[双向选槽回放](UPGRADE_SIM.md#双向选槽回放)均不能替代实机恢复验收。

**复核已有根分区快照**　给下方 `recovery` 的 `--output` 或 `--verify-kit` 命令另加 `--snapshots "$MTD28" "$MTD29"`。两者须是同机同一状态下已取得的无 OOB 普通文件，按顺序为完整的 1 MiB 根签名分区和 256 MiB UBI 分区。无需挂载或连接设备。管理版另加 `--profile management`，指定实际发布序号并省略 `--runtime`。蜂窝型号版仍需提供对应的运行集。

工具先验签升级包，再检查完整根签名及擦除尾部，按包内根长度计算卷容量，流式核对 UBI 卷表、更新标记、逻辑块和配置卷映射。根块有多个版本时按序号选择最新版本，发现冲突或损坏即拒绝，不会回退到旧副本。两份快照通过后仍须核对健康运行记录。省略快照时只检查配套材料，不能据此判断现有闪存内容。

快照匹配只说明文件中的根卷与签名和指定包一致。现场时效、ECC、坏块、UBIFS 文件内容、启动计数及引导链仍须另核。即使匹配，也不用于升级中断后状态不明的设备。

硬件下载前旧机四份计数均为 06。旧版能识别 00–06，但 06 没有重启余量。参阅[计数实测和限制](../ROADMAP.md#当前基线和写入保护)。`python3 -B -m firmware.aonly counter SNAPSHOT --ecc-failures N --corrected-bits N --bad-blocks N` 仅检查离线的 1 MiB misc 快照，三个 N 分别取自同期健康记录，不能用假定值代替。只在四份均为已确认 01 且无介质异常时在内存中演练复位到 00，报告差异数。不输出可刷写镜像。

`python3 -B -m firmware.full.qualification factory --factory "$FACTORY" --pmt "$PMT"` 离线核对 AB256 重分区测试包的固定清单、16 个镜像文件、scatter、下载代理和已备份 PMT。此包使用 SDK 测试密钥，未证实设备信任或原厂双槽到固定 A 的转换。013424 原机备份每槽根分区为 280 MiB，预检会拒绝该 PMT。**校验成功不授权任何写入。** 单独的 recovery 只使用匹配的 scatter、代理和 PMT，boot 来自已验签的配套升级包，不依赖初装镜像。


请按摘要选择材料。此次匹配的 scatter 来自 `RG500L-EU_OpenWrt_23.05.3_AB256`，名为 `RG500L-EU_Factory` 的另一份文件摘要不同，不能替换。对已有救援目录，可将下方命令的 `--output "$PRIVATE_BOOT_KIT"` 换成 `--verify-kit "$PRIVATE_BOOT_KIT"`，其余参数保持与原包一致，型号版用实际发布序号。此模式只读核对发布签名、对应内核及根卷记录、下载代理、单一 boot_a 命令、文件集合与 boot 原文，不修补不合规的目录。

在已核验主机指纹的正常系统上通过 USB 管理连接执行 [field-sample.sh](full/field-sample.sh)，将标准输出存到主机私有文件。每台分别采集迁移成功后、通用升级后两份记录。按顺序传给 `python3 -B -m firmware.full.qualification compare --package "$OUT/sysupgrade.bin" --version 3 --runtime "$RUNTIME" "$A_BEFORE" "$A_AFTER" "$B_BEFORE" "$B_AFTER"`。比对签名包对应的内核、根、布局、两机主机身份和四个地址的摘要、UCI 及 5G 状态。记录来自可信操作者，无远程证明能力。配置有意变更需另核。登录、管理隔离和真实转发需单验。

仅限已留有健康运行记录、**独立证实同一根卷和根签名完整**的 A-only 系统，可用 `python3 -B -m firmware.full.qualification recovery --factory "$FACTORY" --pmt "$PMT" --package "$OUT/sysupgrade.bin" --version 3 --runtime "$RUNTIME" --capture "$HEALTHY" --output "$PRIVATE_BOOT_KIT"` 在权限 0700 的目录下准备匹配的 boot-only 材料，工具不连接设备。旧版单机蜂窝固件使用匹配的旧签名包并省略版本和运行集。该材料不修复根卷、LK、PMT 或校准区。升级中断后根状态未知时禁止单刷 boot。物理救援仍需独立证实 BROM、下载代理授权和供电。

## v2 候选包与验收结果

**下表为序号 2 本地签验和模拟升级记录。** 旧版 LAN 修复包的实机结果不能算作 v2 验收。当前不公开分发蜂窝组件或一次性迁移包。

目标为 Linux 6.18.67、OpenWrt SNAPSHOT `r39359-16caa1fe55`，源码和 feeds 版本锁定在 [prepare.py](prepare.py)。本次 [发布公钥文件](model.pub) 的 SHA-256 为 `bce759f8831c295552aa0b4e4adf43bba00ed64f03eb85500e58b6dd94777a8f`。下表为本次签名文件的摘要，重新签发时须记录新摘要。

| 本地文件 | 字节数 | 根卷 / 数据卷（LEB） | sysupgrade.bin 的 SHA-256 |
|---|---:|---:|---|
| `work/firmware/rg500l-cellular-v2/sysupgrade.bin` | 12504261 | 24 / 916 | `5326ab5f69871444cf5702aa29f1d8e3dd2d8ef39956f58a2c017a72bd5ff72c` |
| `work/firmware/rg500l-management-v2/sysupgrade.bin` | 10271923 | 15 / 925 | `28f0ecd07b61845ef69cd8195849d31ec3fd5bb9a37f70263881263a1c9341e6` |

- **离线**　114 项定向测试通过。两份型号包和同机迁移包均通过主机独立验签、组件清单和发布公钥比对。ARM 验包器的 12 个组合中，旧协议仅接受同机迁移包，两种已支持 v2 协议的序号 1 系统各自只接受同类型的序号 2 包，蜂窝序号 2 系统拒绝重复安装。管理版不能拿来替换蜂窝版。
- **QEMU**　两个隔离的模拟设备安装同一个临时签名的管理版包，MAC 和 SSH 主机身份各自独立。旧系统直接安装 v2 被拒，保留配置迁入后可用默认密码登录。保留升级后改过的密码、地址、主机密钥和配置延续，清空升级后恢复默认密码并更换身份。再次启动检查通过。桌面 1366 和手机 390 像素宽度下检查了首页，另验证登录、退出、停止轮询、LuCI 升级取消和错误签名拒绝。模拟包不能刷入硬件。
- **实机待验**　两台设备分别登记固定 A 引导来源、布局、基带版本、备份和救援条件。旧机先单独完成保留配置迁移。两台核对同一蜂窝版文件摘要，分别记录升级前后的四个地址、SSH 指纹和配置，重启后检查 USB 管理、LAN 和蜂窝侧管理隔离、首页、实际拨号接口、DNS、模组及客户端 HTTPS。只有实际读到的接入制式才计入 5G 结果。本轮没有刷写、物理网口或射频测试。

## 构建和发布

所有目标仅操作主机，不连接模组。使用仓库指定的 Linux 环境、OpenWrt 编译依赖、Python、cryptography、dtc、fdtget、Node.js 及 npm。路径不含空格，输出目录必须是尚未创建的新路径。下面按根目录执行，`MODEL_HASH` 指向单行 SHA-512 crypt 格式的指定默认密码哈希，文件权限 0600。若需生成自己发行版的哈希，可在受控终端使用 `openssl passwd -6` 的交互输入，避免密码进入命令行和日志。保留同一份哈希用于验包。

```sh
umask 077
make firmware-model-base FW_JOBS=8
make firmware-model-webui
make firmware-model OUTPUT="$PWD/work/firmware/management-unsigned"
```

第三条只生成未签名的 Image 和 root.squashfs，不能上传或刷入。默认选管理版，使用随源码提供的 [usign 发布公钥](model.pub) 和本机 `private/firmware/model-root.hash`，可分别用 `MODEL_PUBLIC`、`MODEL_HASH` 明确指定。自行换发行方不会自动得到已安装系统的信任。

蜂窝版使用获授权的厂商运行集。用 `python3 -B -m firmware.full.runtime SOURCE --import-to DEST` 将已有运行集目录或兼容厂商 SquashFS 导入新私有目录，或直接使用已通过 `python3 -B -m firmware.full.runtime SOURCE` 验证的目录。必须包含版本匹配的 vendor.json 和 vendor/。兼容标识为 `rg500l-eu-mt6890-musl-v1`，校验程序固定文件集合、权限、链接、依赖和摘要。缺件、额外文件或版本变化均须重新核准。仅使用明确适配该运行集的基带版本，尚未核准其他基带。厂商程序的再分发授权未核实，仅供授权用户本地组装，不随源码分发。设备开机读取自身基带和校准分区，不从编译机复制 IMEI、NVRAM 或射频参数。

签名时 `MODEL_KEYS` 为有权使用的 MTK 签名材料目录。`MODEL_TEMPLATES` 下只需要 boot.cert 与 root_ro.sig，结构、公钥和签名必须匹配本工程板型。可从已核验且获授权的签名材料中一次性准备模板。模板中的载荷摘要和签名将在发布时更新。型号构建不读取某台设备的原厂根卷或 PMT 备份。MTK 测试签名不提供独家发布身份，整包另由明确指定的 `RELEASE_SECRET` 签署。所有私钥、临时身份、模板及含厂商组件的产物均留在本机。未确认权限或未通过实机验收前，不作公开发行。

```sh
make firmware-model-release FW_PROFILE=cellular MODEL_VERSION=6 \
  MODEL_RUNTIME="$RUNTIME" MODEL_KEYS="$KEYS" MODEL_TEMPLATES="$TEMPLATES" \
  RELEASE_SECRET="$SECRET" OUTPUT="$OUT"
make firmware-model-verify FW_PROFILE=cellular MODEL_VERSION=6 \
  MODEL_RUNTIME="$RUNTIME" OUTPUT="$OUT/sysupgrade.bin"
```

管理版省略 `FW_PROFILE=cellular` 和 `MODEL_RUNTIME`。正式目录包含 sysupgrade.bin、release.pub、SHA256SUMS 和 aonly/ 下的三个已配套组件。只将 sysupgrade.bin 作为升级输入。每次对外发布严格递增 `MODEL_VERSION`。序号来自已签名包与本机升级器，不能阻止脱机回写旧固件。主机按指定策略验包，设备另行检查实际运行版本，内存写入阶段再次核验。

### 已验收的旧版设备

以本机已验收的旧版签名包作为 `MODEL_PREVIOUS`，本地构建迁移包。保留旧版 v1 外层校验，嵌入旧版四个 MAC 和新升级器。迁移包必须单独保存，禁止分发。旧机升级前核对实际运行内核和根摘要、旧包及设备身份，另存配置。

```sh
make firmware-model-migrate FW_PROFILE=cellular MODEL_VERSION=1 \
  MODEL_PREVIOUS="$OLD" MODEL_RUNTIME="$RUNTIME" MODEL_KEYS="$KEYS" \
  MODEL_TEMPLATES="$TEMPLATES" RELEASE_SECRET="$SECRET" OUTPUT="$PRIVATE_OUT"
make firmware-model-verify FW_PROFILE=cellular MODEL_VERSION=1 \
  MODEL_PREVIOUS="$OLD" MODEL_RUNTIME="$RUNTIME" OUTPUT="$PRIVATE_OUT/sysupgrade.bin"
```

**迁移必须保留配置。** 旧机在 LuCI 系统 → 备份/升级核对包大小和摘要后仅提交一次。旧页面可能仍说保留授权公钥或可从 LAN 登录，迁移后以本页为准。迁移系统会校验 v1 归档，保留网络、MAC 和主机密钥，停止接受原用户公钥，切换到指定默认密码。核对新启动、地址、配置、主机指纹和实际登录后，再单独预检和安装同发行方的蜂窝 v2。迁移版没有可用旧档时拒绝自动开放管理。禁止使用清空配置模式安装迁移包。

## 登录、联网和恢复

- 新装和通用版重置后，通过 USB ECM 直连 `192.168.77.1`，用 root 和指定统一默认密码访问 HTTPS 首页、LuCI 或 SSH，无首次设置向导。统一默认密码由多台设备共用，建议登录后自行修改。LAN 和蜂窝侧不能访问管理端口。USB 和有线共享 5G 上网与管理权限独立。
- 首版尚无经跨机核实的出厂地址来源。新设备在本机生成四个互异的本地单播地址，保存到写层，保留显式网口覆盖。普通重启与保留配置升级延续地址、用户修改的密码、SSH 主机密钥和白名单配置。Dropbear 受型号策略管理。用户授权公钥不迁移。HTTPS 证书在升级后重新生成。重置会重建地址和主机密钥，必须重新核对指纹。
- 归档异常会阻止管理服务启动，检查串口的 RG-FULL 信息及恢复失败标记。不会用统一口令自动接管已有身份。保留配置仅覆盖 DHCP、Dropbear、firewall、LuCI、network、system 和 wireless 中适用项。不恢复额外软件包或整份 overlay。

## 增量构建和模拟

`work/firmware/full/run-model-*/` 是私有本机缓存，按锁定源码、主机、工具链配置和目标区分。保留 OpenWrt 自己的工具、包、内核对象及本地 APK 仓库签名材料，不能整树共享。型号安装根在临时目录生成，模拟、实机和迁移采用不同的根、签名和内核环境。只修改首页时重建前端，复用工具链和无变化的软件包，重新生成根、关联的早期启动数据和 boot。修改板级或包输入时由 OpenWrt 重新处理依赖。编译被中断后保留公共中间产物，下次重新校验。与早期 `make firmware-spflash` 隔离。

`make firmware-model-qemu` 从标准输入读取一行模拟登录口令，须与指定哈希匹配。使用临时 usign 身份和隔离的虚拟 NAND。设置 `MODEL_BROWSER=1` 时另需可绘制页面的 Orca 环境。模拟板将回环转发到虚拟 LAN 替代 USB 管理口，硬件镜像禁止该标记。模拟无法验证物理 USB 隔离、射频、真实 LK 或断电恢复。测试无需原厂备份和实机签名材料。

### 本机构建测量

本次缓存共占约 16 GiB，含 OpenWrt 树约 11 GiB、型号内核和模拟内核各约 2 GiB。下表各行测量范围不同。改动样本均在临时副本执行，不进入候选包。

| 输入 | 实测用时 | 构建范围和证据 |
|---|---:|---|
| 空缓存 | 1132.7 秒 | 公共 OpenWrt 系统、工具链和软件包，不含发布装配 |
| 无输入变化 | 4.5 秒 | 管理版未签名装配。命中公共系统、首页和软件源缓存，SquashFS 与已签名管理版逐字节一致，Image 摘要相同 |
| 仅改首页标题 | 7.2 秒 | 管理版未签名装配。重新构建前端、根和配套 Image，两份摘要均变化。GCC、musl、蜂窝 APK、公共缓存记录和 `init/main.o` 的大小和修改时间不变 |
| 仅改蜂窝软件包发布号 | 8.68 秒 | 单包清理及编译，生成 `rg500l-modem-1.0-r2.apk`，GCC 和 musl 未更新 |
| 改内核日志缓冲区配置 | 4.96 秒 | 仅更新内核配置并构建 `kernel/printk/printk.o`，对象摘要变化，`init/main.o`、GCC 和 musl 未更新 |

后两行只测目标软件包或受影响的对象，未计入整包构建。实测首次管理版签名发布耗时 283.4 秒，其中公共系统增量更新占 168.9 秒。随后蜂窝版复用公共系统、首页、软件源和内核对象，签名发布耗时 11.4 秒。私有迁移包使用独立内核目录，耗时 115.7 秒。以上均为单次记录，不能据此保证其他主机的构建时间或两次独立签名的整包字节相同。
