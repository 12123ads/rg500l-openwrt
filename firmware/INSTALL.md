# RG500L-EU 刷入与启动验收

适用于已有可信升级入口的 MT6890、1 GiB NAND、原厂 LK、同机 AB256 系统。先读[实机状态](EL2_FAILURE.md)确认最后一次观察，再在现场核对当前槽和分区。普通升级会写对端，首启还会同步覆盖原系统；需要保留独立试验槽时停止。失联、擦除后拒写或出现介质错误时，保留最后回执，转[故障恢复](RECOVERY.md)。本机归档与验收回执位于 `work/firmware/log/`（下文 `log/…`），不随仓库发布。

## 在电脑上准备升级包

当前序号 **36**，批次 `4cde73a2a4a8e82c48d5855fa79e9aa0`。标准容器 SHA-256 为 `89b335322fd6342eff161c8baa57e0cfc30df3c9f7373fcca4be2814eb8edee5`，内层清单 SHA-256 为 `c2a71fe818f5f54bedc59d1f1de84414d83edae63651872c596acbb57c681947`；两槽各占 31/32 个根卷 LEB，沿用 ROM 维护公钥 `669e40fae849403c`。复验本批需按 `RG_PCIE_PORT=1` 准备匹配的原生构建，并在下方 `abrelease verify` 命令末尾加 `--clone-from "$SOURCE_OTA" 975de44d9f6ea5cc67004d24f509a14340a6f598f06ef1c436531562e72c1a10`，`SOURCE_OTA` 为原序号 35 内层包。`log/pcie-controlled-L4H9bRCA/release/` · `log/pcie-controlled-L4H9bRCA/check/signed.json`

从仓库根目录构建，先备齐[构建说明](../README.md#在电脑上构建)所列缓存、同机固件材料和签名输入；保留序号、批次、`PUBLIC_KEY` 和独立留存的 `MANIFEST_SHA256`，新产物用尚不存在的路径，私钥只在本机使用。

| 输入或产物 | 用途 |
| --- | --- |
| `BACKUP` | 原始同机 AB256 21 分区快照，用于验证分区材料。目录要求见[同机恢复材料](RECOVERY.md#同机恢复材料)。 |
| `OTA`（`release.ota`）与 `.pin` | 有签名的 v2 发行包及清单摘要。核对签发时独立记录的摘要和设备 ROM 信任的维护公钥。 |
| `IMAGE`（`sysupgrade.bin`） | 供标准 LuCI 和 `/sbin/sysupgrade` 使用的外层容器，含板型元数据及原样内层发行包。传输时核对整包 SHA-256。 |
| boot、根签名、根卷三件套 | 分别与指定槽位绑定；标准升级页使用完整容器。原厂整包、RAM 镜像、源码压缩包均不能代用。 |

新发行在电脑设置配套维护私钥路径 `SECRET`、序号 `SERIAL`（至少 10）和空闲输出路径。下列命令从当前原生内核和 `root-mediatek` 签发，输出 `RELEASE_PIN` 及旁边的 `.pin`。

```sh
make firmware-build FW_JOBS=8
python3 -B -m firmware.abrelease build "$BACKUP" "$PUBLIC_KEY" "$SECRET" "$OTA" --serial "$SERIAL"
```

电脑核对签名、同机备份、分区映射、两槽启动与根卷后，封装或复核交付物：

```sh
python3 -B -m firmware.abrelease verify "$OTA" "$PUBLIC_KEY" "$MANIFEST_SHA256" --backup "$BACKUP"
python3 -B -m firmware.absysupgrade wrap "$OTA" "$IMAGE"
python3 -B -m firmware.absysupgrade verify "$IMAGE"
tar -xOf "$IMAGE" sysupgrade-quectel_rg500l-eu/ab256.ota | cmp - "$OTA"
sha256sum "$IMAGE"
```

已有容器时跳过 `wrap`；从头构建整套交付物可执行一次 `make firmware-release BACKUP="$BACKUP" PUBLIC="$PUBLIC_KEY" SECRET="$SECRET" SERIAL="$SERIAL" OTA="$OTA" IMAGE="$IMAGE" FW_JOBS=8`。外层文件摘要用于核对上传，签名与内层清单摘要用于核对发行身份。选用额外非系统载荷或已验证的前一发行作为克隆来源时，构建和复验使用同一来源及独立摘要，参数见 `python3 -B -m firmware.abrelease build --help`。

## 只读维护

下面所有 `adb` 命令均在**电脑**执行，`adb … shell` 后的命令在**设备**运行。逐步确认返回值，失败即停。使用核对过的本机 USB 或 LAN 管理连接；需要写入设备的步骤只在明确安排部署时执行。

```sh
adb devices -l
read -r -p '本机 ADB 序列号: ' ADB_SERIAL
umask 077
mkdir -p "$PWD/work/firmware/log"
RUN=$(mktemp -d "$PWD/work/firmware/log/install-XXXXXXXX")
adb -s "$ADB_SERIAL" shell cat /proc/sys/kernel/random/boot_id > "$RUN/boot-before.txt"
adb -s "$ADB_SERIAL" shell uname -r > "$RUN/kernel-before.txt"
adb -s "$ADB_SERIAL" shell cat /proc/cmdline > "$RUN/cmdline-before.txt"
adb -s "$ADB_SERIAL" shell cat /proc/mtd > "$RUN/mtd-before.txt"
adb -s "$ADB_SERIAL" shell /rom/usr/sbin/rg-ab status > "$RUN/status-before.json"
```

核对设备序列号、启动 ID、内核、实际槽位、分区布局、当前发行和控制状态。LuCI「系统 → 双槽维护」提供只读状态。`confirmed / complete` 表示管理器接受确认与同步回执；另一槽是否能启动需独立证明。若入口、身份或介质状态与预期不符，先保存现场并转[恢复说明](RECOVERY.md)。

## 备份与预检

从仍使用 `/tmp/odhcpd-piodir` 的旧系统升级时，先在旧系统在线期间运行本版 `rg500l-modem` 的 uci-defaults 迁移，把 `odhcpd.pio.*` 复制到 `/etc/odhcpd-piodir`；重启 odhcpd 后用 `sysupgrade -l` 确认 LAN 的 PIO 文件在备份清单内。旧系统重启后无法补回只在原 tmpfs 的记录。

有线 LAN 默认 SLAAC 分配地址，保留 DHCPv6 信息服务和 IPv4 DHCP；显式 IA_NA、优先 PD 或自定义 RA 标志会保留。旧客户端可能仍优先使用先前的 12 小时 DHCPv6 地址，断开重连一次即可迁移；后续重拨与重启通过新旧 PIO 更新首选期。

电脑保存标准配置备份和本次镜像摘要：

```sh
sha256sum "$IMAGE" > "$RUN/image.sha256"
adb -s "$ADB_SERIAL" shell /sbin/sysupgrade -l > "$RUN/config-files.txt"
adb -s "$ADB_SERIAL" shell /sbin/sysupgrade -b /tmp/rg-config-backup.tar.gz
adb -s "$ADB_SERIAL" shell sha256sum /tmp/rg-config-backup.tar.gz > "$RUN/config-device.sha256"
adb -s "$ADB_SERIAL" pull /tmp/rg-config-backup.tar.gz "$RUN/config-backup.tar.gz"
sha256sum "$RUN/config-backup.tar.gz"
```

确认最后的摘要与 `config-device.sha256` 第一列相同，清单包含需要保留的配置。归档含私有设置，只留在本机。LuCI 也可在「系统 → 备份/升级」下载配置归档；配置备份只能恢复列出的文件，整机恢复另需同机材料。

## 网页或命令行提交

**网页**：在标准 LuCI「系统 → 备份/升级」上传已核对的 `IMAGE`。核对确认页的板型、验证结果与整包 SHA-256，选择是否保留配置，提交一次。保持供电并记录断开时间；管理连接消失或提交成功都不能证明目标槽已启动。

**命令行**：在电脑上传同一个容器，先核对摘要和设备预检结果：

```sh
adb -s "$ADB_SERIAL" push "$IMAGE" /tmp/rg-sysupgrade.bin
adb -s "$ADB_SERIAL" shell chmod 600 /tmp/rg-sysupgrade.bin
adb -s "$ADB_SERIAL" shell sha256sum /tmp/rg-sysupgrade.bin
adb -s "$ADB_SERIAL" shell /sbin/sysupgrade -T /tmp/rg-sysupgrade.bin
```

设备摘要须与 `image.sha256` 第一列一致。`-T` 校验板型及内层内容，不刷 NAND。预检成功并选择保留标准配置后，在电脑执行一次：

```sh
adb -s "$ADB_SERIAL" shell /sbin/sysupgrade /tmp/rg-sysupgrade.bin
```

本轮**明确丢弃配置**时改用 `/sbin/sysupgrade -n /tmp/rg-sysupgrade.bin`。网页和命令行二选一，共用[平台钩子](files/lib/upgrade/platform.sh)。校验失败不使用强制选项。

### 写入范围

1. 从当前已确认槽向对端写入 v2 签名清单所列 16 个配对分区。系统三件按根卷、根签名、boot 的顺序写入，另外 13 项按清单取发行载荷或当前槽来源；共享 Preloader 不在普通复制范围内。
2. 写入和同步成功后，更新控制记录，把对端置为待确认并重启。任何写入、同步或控制更新失败即停，不自动回读目标固件分区、不清除错误标记、不补写。
3. 新槽首启到 S99 后由 `reconcile` 向原槽同步，再确认新槽；因此两个方向的升级都会在首启同步中覆盖原系统。两槽配置不持续同步，也没有限时试用版的自动返回保证。

## 启动验收

设备返回后，在电脑用同机序列号记录本轮结果：

```sh
adb -s "$ADB_SERIAL" shell cat /proc/sys/kernel/random/boot_id > "$RUN/boot-after.txt"
adb -s "$ADB_SERIAL" shell uname -r > "$RUN/kernel-after.txt"
adb -s "$ADB_SERIAL" shell cat /proc/cmdline > "$RUN/cmdline-after.txt"
adb -s "$ADB_SERIAL" shell /rom/usr/sbin/rg-ab status > "$RUN/status-after.json"
adb -s "$ADB_SERIAL" shell mount > "$RUN/mount-after.txt"
adb -s "$ADB_SERIAL" shell logread > "$RUN/logread-after.txt"
adb -s "$ADB_SERIAL" shell dmesg > "$RUN/dmesg-after.txt"
```

核对新启动 ID、目标槽、实际根卷、内核、序号与批次；检查 `confirmed / complete`、事务回执、介质错误和实际配置。选择保留设置时，逐项核对当次备份中应继承的管理及 APN 设置。SSH、ADB、LuCI 实际登录和客户端蜂窝出口分别验收。返回原槽、只见登录表单、工具退出码 0 或页面提交成功均不足以验收目标升级。超时或出错时记录最后阶段并停止，转[恢复说明](RECOVERY.md)。

## 手动 P1 试口

序号 36 只开放 P1 的平台设备，复建原生输入用 `RG_PCIE_PORT=1 RG_SERIAL=36 make firmware-build`；未指定 `RG_PCIE_PORT` 时板树保留四口禁用。日常启动只有可选域的 SPM 状态检查会运行，MAC 和专用 PHY 模块存放在签名 ROM 的 `/usr/lib/rg500l-pcie/`，不随启动或热插拔装载。

管理在线、升级已确认后，需要主动测试时在**设备**执行一次 `/rom/usr/sbin/rg-pcie-trial 1`。入口要求 `rg-ab status` 为 `confirmed / complete`、PHY18 与 MAC2 空闲且无 override、两个 PCIe 驱动与平台驱动均不存在、两个域为 `off-0`、PCI 总线为空且 `drivers_autoprobe=1`，每次启动只允许一次尝试。随后临时关闭自动绑定，按 PHY → RC 绑定并采集已枚举设备身份，退出时卸载模块、清除 override、恢复自动绑定并把域等回 `off-0`；后台 25 秒清理期限到达会请求一次正常重启。

看到 `cleanup incomplete`、内核异常、域未回 `off-0` 或管理连接中断即停止，不再绑定；硬件总线或固件硬挂可能需要现场物理复位。正常启动不会自动装载试验模块，返回后另验新启动 ID、配置、WAN 和两个域。A36 的一次实测、门时钟读回及共享 TL 门边界见[实机状态](EL2_FAILURE.md)；同源脚本在本机 `firmware/target/pcie-trial.sh`。

## 安装分层发行的配套软件

### 序号 36

ROM 120 包，内核包 `6.18.67~cef5937bccda40b65a2aeb730649f96f-r1`。本批附加仓收录序号 35 的同一套已签 23 个用户态 APK，归档 SHA-256 为 `234529fc02942ecc9ccbc3171c2f7f934b98fb31add669ed6453e26a99fbb6c0`。在设备进入解包的 `sysupgrade36.bin.packages/`，按[设备端安装](#设备端安装)复验、预演并装齐 143 包。`log/pcie-controlled-L4H9bRCA/release/`

### 历史发行

序号 35 的 ROM 为 120 包，含 `rg500l-modem` 1.0-r9、`luci-app-rg500l` 1.0-r14、`rg500l-ratelimit` 1.0-r4、独立首页 1.0-r9 和 Bootstrap 0-r1，内核包 ABI 为 `6.18.67~df5f0dc51b5865a7cf82a47213910b9b-r1`；附加仓 SHA-256 为 `e8a89e896e62cc3550218eb61721b1dd55be96c8bd8b7d187438325e8e03f93a`，B35 实机恢复 23 个附加包、合计 143 包并保留原主题。

序号 34 的 ROM 为基带 r7、限速 r3、fw4 r3、libuci r2、LuCI 板型页 r13，批次 `722a6e8aaccd64e522019ce173afc13f`。按顺序恢复同版附加仓（补 11 个直接项和 12 个依赖）、现场修正仓（`rg500l-modem` 1.0-r8、`rg500l-ratelimit` 1.0-r4）、后台导航仓（Bootstrap 0-r1、Argon 3.2.3-r20261224，SHA-256 `5cb4cecbbb860e9b1bba0fb395eef93d90c546d9c377d2f4c2d1b1a033ed4872`）和独立首页 1.0-r9 仓（SHA-256 `b0f94418605af6fb91a9256491523ef88cc5009899dfb0d84ce8f663e59b9899`）。

两份旧发行都按同一签名与设备端流程安装；各自归档自带 `files.sha256`、`packages.adb` 和 `install.world`，以归档内清单为准。容器与归档只在本机 `log/q5-fix-7p8UymjG/release/`、`log/full-release-PJMHVnVK/`、`log/luci-navigation-TflCxdiP/`、`log/webui-live-r9/`（不随仓库发布）。

### 设备端安装

每个仓使用自己的 `files.sha256`、`packages.adb` 和 `install.world`。确认 `uci changes` 为空，记下当前主题；在**设备**进入解包目录后运行：

```sh
set -eu
sha256sum -c files.sha256
apk --no-network verify packages.adb ./*.apk
THEME=$(uci -q get luci.main.mediaurlbase)
set -f
set -- $(cat install.world)
apk --no-network --repositories-file /dev/null -X "$PWD/packages.adb" add --simulate "$@"
```

核对预演只涉及本行的预期安装或升级，没有移除、降级和无关替换。通过后在**同一设备 shell**执行：

```sh
apk --no-network --repositories-file /dev/null -X "$PWD/packages.adb" add "$@"
if [ "$(uci -q get luci.main.mediaurlbase)" != "$THEME" ]; then
    uci set "luci.main.mediaurlbase=$THEME"
    uci commit luci
fi
for spec do apk info -e "$spec" >/dev/null; done
```

摘要、签名或预演不符即停；安装报错先读回实际包版本和配置再决定处理。最后核对主题、策略开关、LAN 前缀、统计和蜂窝出口：网页 `/`、入口 JS 与 CSS 返回 200，原账号能登录，页面可见超过一分钟仍有新系统/射频样本，工具箱 LuCI 项和后台可点击品牌进入 `/cgi-bin/luci/`，独立站标识回总览。`log/luci-navigation-TflCxdiP/result.json` · `log/webui-live-r9/result.json`

## 独立启动已镜像的同发行槽

只有 ROM 管理器提供 `check-slot`、`boot-slot`，且同机同签名发行、当前已确认、两槽成功位均为 1、重试计数为 0、镜像或目标 seed 回执匹配，才使用此入口。预检锁内读取对端 16 区；选槽重复检查、同步当前配置卷，只交换四份 misc 记录中的优先级，两槽配置各自独立。

在**电脑**记录活动槽、启动 ID、批次和 `MANIFEST_SHA256`，保存源槽标准备份与目标槽最后检查点（或其 `applied` 摘要匹配的备份），确认目标配置仍可登录。镜像回执不验证独立启动。

在**设备**做完最后计量检查点；需在介质核验期间停止蜂窝流量时先 `/sbin/ifdown wan`，保留有线或 USB 管理。以下要求计量进程正在运行，任一步失败即停止本次选槽。

```sh
set -eu -o pipefail
umask 077
test ! -e /tmp/rg-ab-slot.tgz
pid=$(ubus call service list '{"name":"rg-history"}' | jsonfilter -e '@["rg-history"].instances.*.pid')
test -n "$pid" && test -e "/proc/$pid/cmdline"
/etc/init.d/rg-history stop
n=0
while [ -e "/proc/$pid" ] && [ "$n" -lt 30 ]; do sleep 1; n=$((n+1)); done
test ! -e "/proc/$pid"
awk -v action=persist -f /rom/usr/libexec/rg500l/history.awk /tmp/rg-history/state | cmp - /etc/rgstats
sync
/sbin/sysupgrade -b /tmp/rg-ab-slot.tgz
chmod 600 /tmp/rg-ab-slot.tgz
sha256sum /tmp/rg-ab-slot.tgz
```

在**电脑**拉取归档，核对设备打印的摘要和清单。设置 `TARGET` 为要启动的另一槽、`BOOT_ID` 为实际源启动 ID、`MANAGER=/rom/usr/sbin/rg-ab`；预检要求备份内每个标准配置项和最终计量仍与当前设备一致。

```sh
adb -s "$ADB_SERIAL" pull /tmp/rg-ab-slot.tgz "$RUN/outgoing.tgz"
sha256sum "$RUN/outgoing.tgz"
tar -tzf "$RUN/outgoing.tgz"
CONFIG_SHA=$(sha256sum "$RUN/outgoing.tgz" | cut -d' ' -f1)
adb -s "$ADB_SERIAL" shell "$MANAGER" check-slot "$TARGET" "$BOOT_ID" "$MANIFEST_SHA256" "$CONFIG_SHA"
```

预检退出 0、两端摘要一致且已接受该目标配置后，在**电脑**只提交一次：

```sh
adb -s "$ADB_SERIAL" shell "$MANAGER" boot-slot "$TARGET" "$BOOT_ID" "$MANIFEST_SHA256" "$CONFIG_SHA"
```

以新启动 ID、`bootslot`、`/sys/class/ubi/ubi0/mtd_num`（A=29，B=42）、序号和批次验收。目标 seed 通常为 `confirmed / standby`，其镜像事务仍指向原来源，S99 不会复制另一槽；返回来源仍走同一入口，要重新保存当前检查点、备份并预检通过后才提交，不能复用旧参数。旧 SSH 会话超时应另开正常认证核实，保留最后记录，不重复提交；写入、同步或介质错误按[恢复说明](RECOVERY.md)处理。

### 接续独立槽的统计和前缀

目标槽启动后先验其原有内容，再停止目标计量并保存 `current.tgz`。电脑用本机三个标准备份合并：`source.tgz` 为刚离开的槽最终检查点，`base.tgz` 为目标启动前自己的检查点，`current.tgz` 为目标本次的实际检查点。填入当前实际账期日（缺省 1），输出路径必须尚不存在。

```sh
python3 -B -m firmware.abvisit "$RUN/source.tgz" "$RUN/base.tgz" "$RUN/current.tgz" \
    "$RUN/carry.tgz" --billing-day "$BILLING_DAY" > "$RUN/expected-state.json"
sha256sum "$RUN/carry.tgz"
tar -tzf "$RUN/carry.tgz"
```

[合并工具](abvisit.py)核对三份稳定配置，把目标相对自己基准的实测增量逐日加到源计量并重算账期；不能归属的增量或稳定配置差异会拒绝。归档只含变化的 `etc/rgstats` 和默认 `etc/odhcpd-piodir/odhcpd.pio.*`，PIO 保留目标现有前缀并带回源槽遗漏项，异槽登录、APN 和网络配置保留原值。

在**设备**应用前重新核对当前启动 ID、来源摘要、已停计量进程及当前文件仍与 `current.tgz` 一致。把核过摘要的 `carry.tgz` 在私有 tmpfs 解开，替换 PIO 前停止 odhcpd；变更文件写入目的地同目录临时文件，保留属主与权限，逐个 `cmp` 后原子改名。持久文件和 RAM 状态已备份、计量仍停止且新检查点已落入 `/etc/rgstats` 时：

```sh
set -eu -o pipefail
awk 'NR==FNR {n=split($0,a," ");next} FNR==1 {
    printf "%s %s",a[1],a[2]; for(i=3;i<=9;i++) printf " %s",$i;
    for(i=3;i<=n;i++) printf " %s",a[i]; print "";next
} {print}' /etc/rgstats /tmp/rg-history/state > /tmp/rg-history/state.carry
awk -v action=persist -f /rom/usr/libexec/rg500l/history.awk /tmp/rg-history/state.carry | cmp - /etc/rgstats
mv /tmp/rg-history/state.carry /tmp/rg-history/state
sync
```

用 `expected-state.json` 核对最终摘要，恢复 odhcpd、计量和 WAN，核验接口、地址、自动选源和计量新样本。失败即停止写操作，保留三份归档和已应用文件清单。原槽后续接续以离开时的检查点作为它的下一次 `base.tgz`。

## 在电脑上做双向 QEMU 验收

`make firmware-qemu FW_JOBS=8` 用本地回环检查 SSH、LuCI 登录、UCI 和无效镜像拒绝；虚拟 NAND 另需 qemu-arm、qemu-aarch64、qemu-system-aarch64、Clang、LLD 和 fdtput。离线单元校验用 `make test`（[tests/](../tests/)）。

准备两个不同批次、序号递增的 v2 文件，设置 OLD_OTA、OTA 与独立保存的 OLD_PIN、PIN；源版本非系统分区须对应同机快照。PRELOADER 指向同机 AB256 的 228500 字节 GFH 程序，脚本核对摘要后只在用户态 QEMU 运行选槽逻辑。路径用无符号链接的绝对路径，LAB 须是 `work/firmware/` 下尚不存在的目录。

```sh
make firmware-sim OLD_OTA="$OLD_OTA" OLD_PIN="$OLD_PIN" OTA="$OTA" PIN="$PIN" \
    PUBLIC="$PUBLIC_KEY" BACKUP="$BACKUP" PRELOADER="$PRELOADER" LAB="$LAB" FW_JOBS=8
```

首次运行会在 `work/firmware/sim/ab256` 构建模拟内核（换内核用 SIM_KERNEL 指向 `work/firmware/` 内新目录）。检查 LAB 的 `result.json` 和 from-a、from-b 启动回执：每个方向须通过原生 sysupgrade 验包和保留配置升级，核对目标槽主机名、S99 镜像、16 分区内容及四份控制记录。模拟不验证物理 NAND、上电时序、USB 枚举或移动网络。
