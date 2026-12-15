# RG500L-EU 离线配置迁移

`firmware/migrate.py` 在控制机上从暂存目录生成配置备份，核对并筛选已有备份，再按白名单重新打包。它不连接设备、不访问网络、不读取 `private/`、不执行包内文件，也不解压到磁盘。输出只包含标准 UCI 配置；其余内容只在内存中核对摘要后丢弃。

M5 的配置持久化与 M6 的保留/清空配置升级共用这一离线检查；本工具只做主机侧格式与策略核对。当前工具只处理**规范化配置包**，不是任意 `sysupgrade` 全量备份。包必须带下面的 `manifest.json`；除 `manifest.json` 外，每个普通文件都要出现在清单中。`backup` 子命令把设备上已经暂存到本地的 `etc/config` 目录按同一白名单打包成这种配置包，不接受任意 `sysupgrade` tar；本工具不修改 `sysupgrade`、LuCI 或现有升级路径。

## 包格式

输入和输出都是单个 gzip 压缩的 USTAR 包，顺序固定：

1. `manifest.json`，规范化紧凑 JSON，最多 8 KiB；
2. 普通文件成员，名称只能是安全的 ASCII 相对路径；
3. 恰好两个全零 512 字节结束块。

成员头必须是固定 USTAR 头：普通文件、权限 `0600`、uid/gid 为 0、mtime 为 0、无 linkname、无前缀、无 PAX/GNU 扩展。读取时逐字节重建并比较头部，因此链接、目录、设备、可执行权限、额外属性和非规范编码都会被拒绝。

清单示例：

```json
{"board":"cyber,rg500l-eu-aa","files":{"etc/config/network":{"sha256":"<64 hex>","size":123}},"format":"rg500l-config-v1","revision":"r39359-16caa1fe55","target":"mediatek/mt6890"}
```

- `format` 固定为 `rg500l-config-v1`，`board` 固定为 `cyber,rg500l-eu-aa`，`target` 固定为 `mediatek/mt6890`。
- `revision` 默认取 `firmware/board.sh` 当前的 `r39359-16caa1fe55`。命令行 `--revision` 可显式指定预期值；不匹配就整包拒绝。
- `files` 的键必须与包内普通文件集合完全一致。每个条目记录实际长度和小写 SHA-256；缺失、额外、改大小或改内容都会拒绝。
- 清单按 `sort_keys=True`、无空格分隔符序列化，并以一个换行结尾。校验方重建后逐字节比较，不接受另一种排版、重复键或额外字段。
- 清单和摘要只用于发现损坏或篡改，不是发布签名，也不证明来源。需要来源认证时仍使用独立的升级签名流程。

## 配置白名单

只有以下 `etc/config/` 文件会进入输出：

| 文件 | 用途 |
| --- | --- |
| `etc/config/dhcp` | DNS、DHCP 和租约 |
| `etc/config/dropbear` | SSH |
| `etc/config/firewall` | 防火墙区域和规则 |
| `etc/config/luci` | 管理界面偏好 |
| `etc/config/network` | 接口、LAN/USB 和蜂窝 WAN |
| `etc/config/system` | 主机名、时区和系统设置 |
| `etc/config/wireless` | 标准无线配置 |

`/etc/passwd`、`/etc/shadow`、SSH 主机密钥、`/etc/rc.local`、脚本、overlay 和其他路径都不复制。包内可以携带这些普通文件用于核对摘要，但它们不会写入输出；白名单文件本身必须是 UTF-8 文本，不能含 NUL、控制字符或以 `#!` 开头。

## 备份生产端

`backup` 把已经暂存到本地的 `etc/config` 目录按同一白名单打包成上面的配置包，不访问设备：

```sh
python3 -B -m firmware.migrate backup --revision r39359-16caa1fe55 \
  CONFIG_DIR OUTPUT
```

- `CONFIG_DIR` 就是暂存目录 `etc/config` 本身。工具只按白名单的 7 个名字逐个查看同名条目并映射为 `etc/config/<name>`；不枚举目录，也不打开其他条目的内容。缺失的名字直接跳过，因此不要求 7 个文件都存在。
- 白名单条目必须是单链接普通文件；符号链接、硬链接、目录、FIFO、设备等一律拒绝。
- 每个文件在读取前后核对 inode、大小和 mtime/ctime，读取中变动即拒绝；空文件、超过 256 KiB 或合计超过 4 MiB 也拒绝。
- 内容规则与包内白名单文件相同：UTF-8 文本，无 NUL 或控制字符，不以 `#!` 开头。
- 没有任何白名单文件时拒绝生成空包；输出必须不存在，创建方式与 `migrate` 相同。
- 成功只打印一行 JSON 摘要：`archive_sha256`（新包本身的摘要）、`board`、`configs`、`files`、`format`、`revision`、`target`，不含文件名或内容。结果可直接交给 `verify`、`migrate --mode keep` 或 `--mode reset`。

## 使用

在仓库根目录执行。输出文件必须不存在，父目录必须是已存在的真实目录。成功时只输出一行 JSON 摘要，失败时返回 1 并输出 `REJECT:`，两者都不打印配置内容。

```sh
# 从已暂存的 etc/config 目录生成配置包（只含现存的白名单文件）
python3 -B -m firmware.migrate backup --revision r39359-16caa1fe55 \
  work/firmware/etc-config work/firmware/config-backup.tar.gz

# 只核对版本、清单、摘要和全部安全边界，不写文件
python3 -B -m firmware.migrate verify --revision r39359-16caa1fe55 \
  work/firmware/config-backup.tar.gz

# 保留白名单配置并重新打包
python3 -B -m firmware.migrate migrate --revision r39359-16caa1fe55 --mode keep \
  work/firmware/config-backup.tar.gz work/firmware/config-keep.tar.gz

# 不保留配置：输出只有空清单
python3 -B -m firmware.migrate migrate --revision r39359-16caa1fe55 --mode reset \
  work/firmware/config-backup.tar.gz work/firmware/config-reset.tar.gz
```

`--revision` 省略时使用当前 `firmware/board.sh` 修订号。`--mode` 默认 `keep`；`reset` 仍会先完整验证输入，只丢弃已核对的内容。

成功摘要包含 `archive_sha256`、`board`、`configs`、`files`、`format`、`revision`、`target`；迁移还会补充 `mode`、`output_sha256`、`selected` 和 `skipped`。摘要只有计数和摘要值，不包含文件名或任何文件内容。

## 安全边界

- 输入必须是单链接普通文件，不能是符号链接或硬链接；输入上限 8 MiB。输出用 `O_CREAT | O_EXCL | O_NOFOLLOW` 创建，再强制 `0600`，已存在文件绝不覆盖。
- gzip 必须是单个完整流，不接受拼接、尾随数据或截断；解压上限 8 MiB，避免解压炸弹。每个成员最多 256 KiB，最多 64 个普通文件，总负载最多 4 MiB。
- `backup` 的 `CONFIG_DIR` 必须是真实目录：路径自身及祖先不能是符号链接，也不能含 `..`。工具不枚举目录，白名单外的条目既不检查也不读取。
- `backup` 的白名单条目必须是单链接普通文件；符号链接、硬链接、目录、FIFO、设备、空文件、超限或读取中变动都拒绝，没有任何白名单文件时拒绝生成空包。
- 只用 USTAR 普通文件成员；拒绝链接、目录、设备、FIFO、PAX/GNU 扩展头、tar 前缀和任何未识别类型。
- 成员名必须是短 ASCII 相对路径，拒绝绝对路径、`..`、`.`、空段、反斜杠、控制字符和重复成员。不会按包内路径写盘。
- 读取时逐字节核对固定头部、成员长度、零填充和结束块；任何非规范内容整包拒绝。
- 输出成员权限固定 `0600`，uid/gid 为 0，mtime 为 0；清单本身也按普通文件处理。
- 工具从不调用 shell、设备、网络、`private/` 或真实备份；测试也不使用它们。

## 测试

```sh
python3 -B -m unittest -v tests.test_migrate
```

测试只用标准库在 `work/firmware/` 下生成临时合成包，覆盖版本/摘要不匹配、白名单筛选、保留/重置、路径穿越、链接、重复项、可执行权限、非规范头、截断/尾随数据、解压炸弹、输入输出文件安全和“不打印内容”。暂存目录生产端另覆盖部分/缺失白名单、白名单外条目不被打开、空目录、符号链接/硬链接/目录/FIFO、内容不合规、空文件与超限、读取中变动、已有输出、目录穿越以及 CLI 正反例。测试结束删除临时目录，不访问硬件、网络、凭据、真实备份或 `private/`。

## 在模拟 NAND 间迁移

按[持久化演练](PERSISTENCE.md)准备本机候选包、模拟内核、工具链和管理凭据，预留两份 256 MiB 介质及各自的只读根卷副本所需空间。在仓库根目录运行 `make firmware-migration`。QEMU 只通过回环地址提供 SSH 和 HTTPS，临时目录含私有数据，退出时自动删除。

两份介质使用同一份已签验的 A 槽候选。每次从快照启动之前，主机先检查双卷布局和签名根卷。源系统提交测试配置并重启后，主机通过 `backup`、`verify` 和两种 `migrate` 模式生成并核对配置包。目标系统应用保留包并重启，检查 LAN、APN、防火墙生效和白名单外文件隔离。目标口令须能登录 LuCI，源口令须收到 LuCI 明确的登录拒绝。恢复出厂后，空包不写入配置，原始凭据须能登录。最后从原介质重新启动并检查原配置和登录。这个流程只检验同版本配置迁移，不涉及 LK 选槽或真实刷写。

## 限制

- 不改变 `sysupgrade`、LuCI、板级 `platform_do_upgrade` 或现有刷写路径；它只是主机侧格式与策略检查。
- `backup` 只打包本地已暂存的白名单文件，不代替设备 `sysupgrade -b`，也不负责把 `etc/config` 从设备取回；overlay、密钥和白名单外文件不采集。
- 只接受同一 `revision` 的包，不做 UCI 模式转换、跨版本字段迁移或 overlay 复制。
- `reset` 只丢弃白名单配置，不等于恢复出厂设置，也不清理其他槽或 overlay。
- 摘要不是签名，不能替代发布签名、设备身份核对、恢复演练或实机验收。
