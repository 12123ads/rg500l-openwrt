# RG500L-EU 安装、A 槽常驻与恢复

仅适用于本工程验证过的 MT6890、1 GiB NAND、AB256 布局及指定回退环境。所有命令在仓库根目录执行。保留已确认的 B 槽，两槽共用启动控制记录。普通和限时持久化试用版约 300 秒后主动重启，只有专用常驻候选支持人工确认。B 的有线口名称可能不同于新系统。

刷写和恢复以擦除、写入及 `sync` 均成功为准，任一步报错即停止。写完不再自动回读目标分区，写入工具未报告的数据损坏可能要到启动或后续检查时才会发现。写前预检、启动控制记录核对、复用已有镜像和中断恢复前的状态检查仍保留。

## A 槽常驻

### 本机已验收的首版

**首版常驻 A 已在本机验收，保留了已确认的原 B。** 首版验收已记为 `verified`，原主机名已恢复。配置保留和 5G NR 网页访问见[实机记录](../ROADMAP.md#当前基线和写入保护)。请保留原标签、日志和签名包，勿重跑首版初装、试启动、确认或验收。后续维护见[常驻 A 同根卷升级](#常驻-a-同根卷升级)。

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

须保留 A 的配置卷和本项目验收后已确认的原 B。原 B 与出厂镜像不可互换。通用在线刷写及 sysupgrade 仍禁用，`rg500l-upgrade-v1` 仅适用于限时试用。禁止手改 `misc`、重放旧记录、套用旧选槽脚本、反复重启试错或用 LAN 代替 USB。

#### 恢复与选槽限制

- **历史救回**　2026-12-13 本机故障时曾独立于 B 和 USB ADB 经 BROM/DA 修复双槽的 `lk`、`tee`、`loader_ext` 和 `boot` 共八区。修复 A 前为 A 优先。修复 A 后、写入 B 的四个引导分区前，四份控制记录已一致显示 B 优先。修复 B 后才观察到 B 启动。优先级变化原因未证实。本轮未重新实测从健康 A 进入独立恢复模式及 DA 授权，不能保证救回或保留配置。
- **镜像不通用**　历史修复所用 OCPU `boot-verified.img` 长 6,571,648 字节，[原 B 校验](../kernel/trial.py#L97-L98)取 6,407,808 字节。按后者长度计算，两份镜像的 SHA-256 前缀依次为 `0fe84c506853` 和 `a1d6cd417659`，仅供区分，不作验签。历史 AB256 整包覆盖双槽，单独刷入后未能启动。Factory 每槽 64 MiB、旧备份每槽 280 MiB 的布局均与本机 AB256 不兼容，禁止照搬这些方案。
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

**以下首次安装和重复试用流程仅适用于扩容前的设备。** 本机 A 槽已扩容，后续维护按[常驻 A 同根卷升级](#常驻-a-同根卷升级)处理。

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
