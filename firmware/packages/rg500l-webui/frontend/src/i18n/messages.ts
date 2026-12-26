// Application-owned messages only. Keep source keys stable; preserve placeholders in both translations.
export const messages: Record<string, { en: string; ja: string }> = {
  "各频段的接入规则不同，请在 Wi-Fi 页面确认后合并": {"en":"Access rules differ by band. Confirm the merge on the Wi-Fi page.","ja":"帯域ごとに接続ルールが異なります。Wi-Fi ページで統合を確認してください。"},
  "存在尚未提交的无线配置，请先应用或撤销": {"en":"Apply or discard pending wireless settings first.","ja":"未適用の Wi-Fi 設定を先に適用するか、破棄してください。"},
  "接入控制": {"en":"Access control","ja":"接続制御"},
  "启用接入控制": {"en":"Enable access control","ja":"接続制御を有効にする"},
  "接入策略": {"en":"Access policy","ja":"接続ポリシー"},
  "管控网络": {"en":"Network","ja":"対象ネットワーク"},
  "管控规则": {"en":"Device rules","ja":"端末ルール"},
  "白名单": {"en":"Allowlist","ja":"ホワイトリスト"},
  "黑名单": {"en":"Blocklist","ja":"ブラックリスト"},
  "编辑规则": {"en":"Edit rule","ja":"ルールを編集"},
  "删除规则": {"en":"Delete rule","ja":"ルールを削除"},
  "确认接入规则": {"en":"Confirm access rules","ja":"接続ルールの確認"},
  "无效的接入规则": {"en":"Invalid access rule","ja":"接続ルールが無効です"},
  "无效的接入策略": {"en":"Invalid access policy","ja":"接続ポリシーが無効です"},
  "无法读取备注字表": {"en":"Device label character set unavailable","ja":"端末名の文字一覧を読み込めません"},
  "仅允许名单内的设备连接此 Wi-Fi。": {"en":"Only listed devices can connect to this Wi-Fi network.","ja":"リストにある端末だけがこの Wi-Fi に接続できます。"},
  "阻止名单内的设备连接此 Wi-Fi。": {"en":"Listed devices cannot connect to this Wi-Fi network.","ja":"リストにある端末はこの Wi-Fi に接続できません。"},
  "请至少添加一台白名单设备": {"en":"Add at least one device to the allowlist.","ja":"ホワイトリストに端末を1台以上追加してください。"},
  "请输入有效的单播 MAC 地址": {"en":"Enter a valid unicast MAC address.","ja":"有効なユニキャスト MAC アドレスを入力してください。"},
  "此 MAC 地址已在名单中": {"en":"This MAC address is already on the list.","ja":"この MAC アドレスは登録済みです。"},
  "每份名单最多 64 台设备": {"en":"Each list can contain up to 64 devices.","ja":"各リストには最大64台まで登録できます。"},
  "备注仅限简体中文、英文字母和数字，最多 8 个字符": {"en":"Use up to 8 simplified Chinese characters, English letters or digits.","ja":"簡体字、半角英数字を合わせて8文字以内で入力してください。"},
  "选填，最多 8 个简体汉字、英文字母或数字": {"en":"Optional. Use up to 8 simplified Chinese characters, English letters or digits.","ja":"任意。簡体字と半角英数字を合わせて8文字まで。"},
  "请填写设备连接此 Wi-Fi 时使用的 MAC 地址。": {"en":"Use the MAC address the device uses for this Wi-Fi network.","ja":"この Wi-Fi に接続するときに端末が使用する MAC アドレスを入力してください。"},
  "确定从名单中删除 {device} 吗？": {"en":"Remove {device} from this list?","ja":"リストから {device} を削除しますか？"},
  "未列入白名单的设备将无法连接，包括当前管理设备。请确认已添加需要保留的设备。": {"en":"Devices outside the allowlist cannot connect over Wi-Fi. If you manage this router over Wi-Fi, include this device before applying.","ja":"リスト外の端末は Wi-Fi に接続できなくなります。Wi-Fi 経由で管理している場合は、この端末も登録してください。"},
  "黑名单中的设备将无法连接此 Wi-Fi，已连接的设备也可能断开。": {"en":"Blocked devices cannot connect to this Wi-Fi network. Connected devices may be disconnected.","ja":"ブラックリストの端末はこの Wi-Fi に接続できません。接続中の端末が切断される場合があります。"},
  "各频段的名单不同。同步接入规则时，将用 {band} 的黑白名单覆盖所选频段的名单。": {"en":"Lists differ by band. Syncing will replace both lists on the selected bands with the lists from {band}.","ja":"帯域ごとにリストが異なります。同期すると、選択した各帯域の両方のリストが {band} のものに置き換わります。"},
  "已有接入规则无法识别，请先在原配置中检查": {"en":"The saved access rules are unsupported. Review them in their original settings.","ja":"既存の接続ルールを読み取れません。元の設定を確認してください。"},
  "联动网络已变更，请刷新": {"en":"The linked networks changed. Refresh to continue.","ja":"連動しているネットワークが変更されました。再読み込みしてください。"},
  "保留网络、登录和流量记录后升级": {"en":"Keep network settings, sign-in details and usage data when upgrading","ja":"ネットワークとログインの設定、通信量の記録を保持して更新"},
  "匹配": {"en":"Match","ja":"照合"},
  "只填 PCI 时，需匹配唯一的扫描结果才能生效。": {"en":"With PCI alone, the rule needs one unique match in the scan results.","ja":"PCI のみを指定した場合、スキャン結果が一意に一致すると適用されます。"},
  "请从扫描结果中匹配小区，或编辑规则补充频点。": {"en":"Choose a matching cell from the scan or edit the rule to specify the channel.","ja":"スキャン結果からセルを選択するか、ルールを編集してチャネルを指定してください。"},
  "频段（选填）": {"en":"Band (optional)","ja":"バンド（任意）"},
  "频点（选填）": {"en":"Channel (optional)","ja":"チャネル（任意）"},
  "ECI 或 NCI 超出范围": {"en":"ECI or NCI is out of range","ja":"ECI または NCI が範囲外です"},
  "{generation} 已锁定小区": {"en":"Locked {generation} cells","ja":"ロック中の {generation} セル"},
  "{generation} 物理锁小区": {"en":"{generation} physical cell lock","ja":"{generation} 物理セルロック"},
  "{generation} 频段锁定": {"en":"{generation} band lock","ja":"{generation} バンドロック"},
  "仅匹配断网扫描中唯一对应的小区。无法匹配时保留规则。": {"en":"Only a unique match from an offline scan can be used. Unmatched rules stay saved.","ja":"オフラインスキャンで一意に特定できたセルだけを使用します。特定できないルールも保存されます。"},
  "保存并开启": {"en":"Save and enable","ja":"保存して有効化"},
  "删除 {name}": {"en":"Delete {name}","ja":"{name} を削除"},
  "删除小区": {"en":"Delete cell","ja":"セルを削除"},
  "原有单小区锁定": {"en":"Existing single-cell lock","ja":"既存の単一セルロック"},
  "可用频段": {"en":"Available bands","ja":"使用可能なバンド"},
  "小区扫描失败": {"en":"Cell scan failed","ja":"セルのスキャンに失敗しました"},
  "小区锁定": {"en":"Cell lock","ja":"セルロック"},
  "小区锁定参数无效": {"en":"Invalid cell lock settings","ja":"セルロックの設定が無効です"},
  "小区锁定规则生效期间，暂停此物理锁定。": {"en":"The active cell rule temporarily overrides this physical lock.","ja":"セルロックのルールが有効な間、この物理セルロックは一時停止します。"},
  "小区锁定配置损坏": {"en":"Cell lock configuration is damaged","ja":"セルロック設定が破損しています"},
  "已锁定": {"en":"Locked","ja":"ロック中"},
  "待匹配": {"en":"Not matched","ja":"未照合"},
  "扫描期间蜂窝网络会断开，远程管理可能中断。是否继续？": {"en":"This scan disconnects cellular service and may interrupt remote access. Continue?","ja":"スキャン中はモバイル通信が切断され、リモート接続が中断する場合があります。続行しますか？"},
  "扫描结果": {"en":"Scan results","ja":"スキャン結果"},
  "扫描超时，请重试": {"en":"Scan timed out. Try again.","ja":"スキャンがタイムアウトしました。もう一度お試しください。"},
  "扫描邻区": {"en":"Scan neighbors","ja":"隣接セルをスキャン"},
  "按设备本地时间执行。结束时间早于开始时间时，次日结束。": {"en":"Uses device time. An end time earlier than the start time falls on the next day.","ja":"端末の現地時刻に従います。終了時刻が開始時刻より早い場合は翌日に終了します。"},
  "断网扫描全部小区": {"en":"Disconnect and scan all cells","ja":"切断して全セルをスキャン"},
  "断网扫描后，编辑并保存规则以匹配小区。": {"en":"After an offline scan, edit and save the rule to match the cell.","ja":"オフラインスキャン後、ルールを編集して保存するとセルが照合されます。"},
  "是否删除 {name}？": {"en":"Delete {name}?","ja":"{name} を削除しますか？"},
  "是否解除原有单小区锁定？": {"en":"Release the existing single-cell lock?","ja":"既存の単一セルロックを解除しますか？"},
  "暂时无法获取数据": {"en":"Data temporarily unavailable","ja":"現在データを取得できません"},
  "未应用": {"en":"Not applied","ja":"未適用"},
  "未扫描到小区": {"en":"No cells found","ja":"セルが見つかりません"},
  "未获取到当前小区": {"en":"Current cell unavailable","ja":"現在のセルを取得できません"},
  "模组不支持此操作": {"en":"The modem does not support this action","ja":"モデムはこの操作に対応していません"},
  "模组不支持该频段": {"en":"The modem does not support this band","ja":"モデムはこのバンドに対応していません"},
  "次日": {"en":"Next day","ja":"翌日"},
  "正在扫描小区，请稍候": {"en":"Scanning cells…","ja":"セルをスキャン中…"},
  "每种网络最多添加 32 条": {"en":"Up to 32 entries per network","ja":"ネットワークごとに最大 32 件まで追加できます"},
  "添加": {"en":"Add","ja":"追加"},
  "添加 {generation} 小区": {"en":"Add {generation} cell","ja":"{generation} セルを追加"},
  "物理小区 ID（PCI）": {"en":"Physical cell ID (PCI)","ja":"物理セル ID（PCI）"},
  "物理小区列表": {"en":"Physical cells","ja":"物理セル一覧"},
  "物理锁小区": {"en":"Physical cell lock","ja":"物理セルロック"},
  "等待校时": {"en":"Waiting for time sync","ja":"時刻同期を待機中"},
  "编辑 {generation} 小区": {"en":"Edit {generation} cell","ja":"{generation} セルを編集"},
  "编辑 {name}": {"en":"Edit {name}","ja":"{name} を編集"},
  "获取当前小区": {"en":"Use current cell","ja":"現在のセルを取得"},
  "该小区规则已存在": {"en":"This cell rule already exists","ja":"このセルのルールは既に存在します"},
  "请先关闭小区锁定规则": {"en":"Turn off the cell lock rules first","ja":"先にセルロックのルールを無効にしてください"},
  "请先添加物理小区": {"en":"Add a physical cell first","ja":"先に物理セルを追加してください"},
  "请先解除原有的单小区锁定": {"en":"Release the existing single-cell lock first","ja":"先に既存の単一セルロックを解除してください"},
  "请指定频点和对应频段": {"en":"Enter the channel number and its corresponding band","ja":"周波数チャネル番号と対応するバンドを指定してください"},
  "请选择": {"en":"Select","ja":"選択してください"},
  "请选择对应的 5G 频段": {"en":"Select the corresponding 5G band","ja":"対応する 5G バンドを選択してください"},
  "请选择星期并填写有效的起止时间": {"en":"Choose at least one weekday and enter valid start and end times","ja":"曜日を選び、有効な開始時刻と終了時刻を入力してください"},
  "选择允许使用的频段。关闭锁定后允许使用所有频段。": {"en":"Choose the allowed bands. Turning the lock off allows all bands.","ja":"使用を許可するバンドを選択します。ロックを解除すると全バンドを使用できます。"},
  "锁定时段": {"en":"Lock schedule","ja":"ロック時間帯"},
  "锁定模式": {"en":"Lock mode","ja":"ロックモード"},
  "锁定规则": {"en":"Lock rules","ja":"ロックルール"},
  "锁频段": {"en":"Band lock","ja":"バンドロック"},
  "频点": {"en":"Channel number","ja":"周波数チャネル番号"},
  "此插件互联网测速部分来自": {"en":"The Internet speed test in this plugin is based on", "ja":"このプラグインのインターネット速度測定は次のプロジェクトに基づいています："},
  "的": {"en":"’s", "ja":" の"},
  "互联网测速已跳过": {"en":"Internet speed test skipped", "ja":"インターネット速度測定をスキップしました"},
  "互联网测速未完成": {"en":"Internet speed test incomplete","ja":"インターネット速度測定は未完了です"},
  "测速节点繁忙，请稍后重试": {"en":"Server busy. Try again later.","ja":"サーバーが混み合っています。しばらくしてからお試しください。"},
  "节点未接受测速请求，请稍后重试": {"en":"The server declined the speed test. Try again later.","ja":"サーバーが測定リクエストを拒否しました。しばらくしてからお試しください。"},
  "暂时无法获取节点地址，请重试": {"en":"Could not get the server address. Try again.","ja":"サーバーのアドレスを取得できません。もう一度お試しください。"},
  "选择互联网节点超时": {"en":"Internet server selection timed out", "ja":"インターネット測定サーバーの選択がタイムアウトしました"},
  "保留当前文件": {"en": "Keep current file", "ja": "現在のファイルを保持"},
  "上传文件": {"en": "Upload files", "ja": "ファイルをアップロード"},
  "基带文件已就绪": {"en": "Baseband files ready", "ja": "ベースバンドファイルの準備完了"},
  "正在检查文件大小与设备状态": {"en": "Checking file sizes and device status", "ja": "ファイルサイズとデバイス状態を確認中"},
  "可单独选择 md1img 或 md1dsp，也可同时更新。未选择的文件保持不变；保留当前系统和设置，更新后自动重启。": {"en": "Upload md1img, md1dsp, or both. Unselected components, system and settings are retained. The device restarts after updating.", "ja": "md1img、md1dsp は個別または同時に更新できます。未選択のファイルとシステム設定は保持され、更新後に再起動します。"},
  "平均 {value} {unit}": {"en":"Average {value} {unit}","ja":"平均 {value} {unit}"},
  "已清除时间选择": {"en": "Time selection cleared", "ja": "時刻の選択を解除しました"},
  "记录不连续": {"en": "Discontinuous records", "ja": "連続していない記録"},
  "仅有不连续的记录，选择时间查看详情": {"en": "Only discontinuous records are available. Select a time for details.", "ja": "連続していない記録のみです。時刻を選択して詳細を確認できます。"},
  "点击或触摸曲线查看记录；方向键选择时间，PageUp 或 PageDown 移动十条，Home 或 End 跳至首末记录，Escape 清除选择。": {"en": "Click or touch a chart to inspect a record. Use arrows to select a time, PageUp or PageDown to move ten records, Home or End for the first or last record, and Escape to clear the selection.", "ja": "グラフをクリックまたはタッチすると記録を確認できます。矢印キーで時刻を選択し、PageUpまたはPageDownで10件移動、HomeまたはEndで先頭または末尾の記録へ移動、Escapeで選択を解除します。"},

  "设备历史": {"en": "Device history", "ja": "デバイスの履歴"},
  "历史记录时间范围": {"en": "History time range", "ja": "履歴の表示期間"},
  "最近 1 小时": {"en": "Last hour", "ja": "過去1時間"},
  "最近 6 小时": {"en": "Last 6 hours", "ja": "過去6時間"},
  "最近 24 小时": {"en": "Last 24 hours", "ja": "過去24時間"},
  "最近 7 天": {"en": "Last 7 days", "ja": "過去7日間"},
  "每 30 秒记录 · 最多 1440 条（约 12 小时）": {"en": "Recorded every 30 seconds · Up to 1,440 samples (about 12 hours)", "ja": "30秒ごとに記録 · 最大1,440件（約12時間）"},
  "最近记录：{time}": {"en": "Last recorded: {time}", "ja": "最終記録：{time}"},
  "处理器频率": {"en": "Processor frequency", "ja": "プロセッサー周波数"},
  "设备温度": {"en": "Device temperatures", "ja": "デバイスの温度"},
  "处理器温度": {"en": "Processor temperature", "ja": "プロセッサー温度"},
  "5G PA温度": {"en": "5G PA temperature", "ja": "5G PA温度"},
  "4G PA温度": {"en": "4G PA temperature", "ja": "4G PA温度"},
  "射频IC温度": {"en": "RF IC temperature", "ja": "RF IC温度"},
  "电源管理芯片温度": {"en": "Power management IC temperature", "ja": "電源管理IC温度"},
  "内存温度": {"en": "Memory temperature", "ja": "メモリー温度"},
  "LTE / NSA 锚点": {"en": "LTE / NSA anchor", "ja": "LTE / NSAアンカー"},
  "蜂窝注网类型": {"en": "Registered network type", "ja": "登録済みネットワーク種別"},
  "显示的数据系列": {"en": "Visible data series", "ja": "表示するデータ系列"},
  "点击或触摸曲线查看记录；使用左右方向键、Home 和 End 键选择时间。": {"en": "Click or touch a chart to inspect a record. Use the left and right arrows, Home, or End to select a time.", "ja": "グラフをクリックまたはタッチすると記録を確認できます。左右の矢印キー、Home、Endで時刻を選択できます。"},
  "部分数据或不可用": {"en": "Partial data or unavailable", "ja": "一部のデータのみ、または利用不可"},
  "所选时段暂无可用数据": {"en": "No available data in this period", "ja": "この期間に利用可能なデータはありません"},
  "请选择至少一个数据系列": {"en": "Select at least one data series", "ja": "データ系列を1つ以上選択してください"},
  "范围 {min}–{max} {unit}": {"en": "Range {min}–{max} {unit}", "ja": "範囲 {min}–{max} {unit}"},
  "部分记录 {count}/{expected}": {"en": "Partial records {count}/{expected}", "ja": "一部の記録 {count}/{expected}"},
  "时段内有变化或缺失": {"en": "Changed or incomplete in this period", "ja": "この期間内に変化または欠落あり"},
  "暂无已确认的注网类型": {"en": "No confirmed registered network type", "ja": "確認済みの登録ネットワーク種別がありません"},
  "未确认": {"en": "Unconfirmed", "ja": "未確認"},
  "曲线显示平均值与范围；缺失记录保持断开。": {"en": "Charts show averages and ranges. Missing records remain as gaps.", "ja": "平均値と範囲を表示します。記録の欠落は線で結びません。"},
  "正在读取历史记录…": {"en": "Reading history…", "ja": "履歴を読み込み中…"},
  "暂无历史记录": {"en": "No history yet", "ja": "履歴はまだありません"},
  "等待设备时间校准后记录历史数据": {"en": "History will be recorded after the device clock is set", "ja": "デバイスの時刻を合わせた後、履歴を記録します"},
  "存储空间不足，历史记录已暂停": {"en": "History recording is paused because storage is full", "ja": "空き容量が不足しているため、履歴の記録を一時停止しています"},
  "历史记录暂时无法读取，已有数据已保留": {"en": "History cannot be read right now. Existing data has been preserved.", "ja": "現在、履歴を読み込めません。保存済みのデータは保持しています。"},
  "历史记录暂时繁忙，请重试": {"en": "History is busy. Try again.", "ja": "履歴を処理中です。再試行してください。"},
  "设备存储暂不可用，历史记录已暂停": {"en": "History recording is paused because device storage is unavailable", "ja": "デバイスのストレージを利用できないため、履歴の記録を一時停止しています"},
  "尚无历史记录，采集后将在这里显示": {"en": "No history yet. Records will appear after sampling begins.", "ja": "履歴はまだありません。収集が始まると、ここに表示されます。"},
  "历史记录暂未更新，以下显示已保存的数据": {"en": "History has not updated recently. Saved records are shown below.", "ja": "履歴の更新が止まっています。保存済みの記録を表示します。"},
  "无法读取历史记录，请重试": {"en": "Could not read history. Try again.", "ja": "履歴を読み込めませんでした。再試行してください。"},
  "历史记录数据无效": {"en": "History data is invalid", "ja": "履歴データが無効です"},
  "密码太复杂不想输入？尝试按一下机身前面板辅助按钮！": {"en": "Password too complex to type? Try pressing the auxiliary button on the front panel!", "ja": "パスワードの入力が大変ですか？本体前面の補助ボタンを一度押してみてください！"},
  "密码太复杂不想输入？尝试按一下机身后部辅助按钮！": {"en": "Password too complex to type? Try pressing the auxiliary button on the back of the device!", "ja": "パスワードの入力が大変ですか？本体背面の補助ボタンを一度押してみてください！"},
  "辅助按钮登录提示": {"en": "Sign in with the auxiliary button", "ja": "補助ボタンでのログインについて"},
  "插件不可用": {"en": "This plugin is unavailable", "ja": "このプラグインは利用できません"},
  "插件操作不可用": {"en": "This plugin action is unavailable", "ja": "このプラグイン操作は利用できません"},
  "插件正在处理，请稍后重试": {"en": "The plugin is busy. Try again shortly.", "ja": "プラグインが処理中です。しばらくしてから再試行してください。"},
  "插件页面不可用": {"en": "The plugin page is unavailable", "ja": "プラグインのページを表示できません"},
  "插件服务不可用": {"en": "The plugin service is unavailable", "ja": "プラグインサービスを利用できません"},
  "插件操作失败或超时": {"en": "The plugin action failed or timed out", "ja": "プラグイン操作に失敗したか、タイムアウトしました"},
  "插件返回了无效数据": {"en": "The plugin returned invalid data", "ja": "プラグインから無効なデータが返されました"},
  "插件操作失败": {"en": "The plugin action failed", "ja": "プラグイン操作に失敗しました"},
  "未知插件接口": {"en": "Unknown plugin API", "ja": "不明なプラグインAPI"},
  "已激活，等待射频就绪": {"en": "Activated, waiting for radio readiness", "ja": "アクティベート済み、無線機能の準備待ち"},
  "设备尚未准备好，请在“关于本机”查看激活状态": {"en": "The device is not ready. Check activation status in About this device.", "ja": "本体の準備ができていません。「このデバイスについて」でアクティベーション状態を確認してください。"},
  "请输入设备底部标签的管理密码": {"en": "Enter the admin password on the device label", "ja": "本体底面ラベルの管理パスワードを入力"},
  "未找到有效的出厂设置。请上传这台 LG6151M 在线刷前保存的完整 fh_data 分区备份。": {"en": "Factory settings are unavailable. Upload the complete fh_data backup saved from this LG6151M before flashing.", "ja": "有効な出荷時の設定がありません。書き込み前にこの LG6151M から保存した fh_data パーティションの完全なバックアップを選択してください。"},
  "选择 fh_data 备份": {"en": "Choose fh_data backup", "ja": "fh_data バックアップを選択"},
  "完整分区镜像 · 160 MiB · 请先解压备份包": {"en": "Complete partition image · 160 MiB · Extract your backup archive first", "ja": "完全なパーティションイメージ · 160 MiB · バックアップを先に展開してください"},
  "请选择完整的 160 MiB fh_data 分区备份": {"en": "Choose a complete 160 MiB fh_data partition backup", "ja": "完全な 160 MiB の fh_data パーティションバックアップを選択してください"},
  "我确认此备份属于这台 LG6151M，SN 与机身标签一致。": {"en": "This backup belongs to this LG6151M, and its SN matches the device label.", "ja": "この LG6151M のバックアップであり、SN が本体ラベルと一致することを確認しました。"},
  "找不到匹配的 fh_data 分区，请先刷入 LG6151M 分区表": {"en": "The expected fh_data partition is missing or mismatched. Flash the LG6151M partition layout first.", "ja": "対応する fh_data パーティションがないか構成が異なります。先に LG6151M のパーティション構成を書き込んでください。"},
  "备份不包含有效的 LG6151M 出厂配置和无线校准数据": {"en": "The backup does not contain valid LG6151M factory settings and Wi-Fi calibration data", "ja": "有効な LG6151M の出荷時設定と Wi-Fi 校正データが含まれていません"},
  "原厂分区正在使用，无法安全恢复": {"en": "The factory partition is in use and cannot be safely restored", "ja": "出荷時パーティションが使用中のため、安全に復元できません"},
  "无法保存恢复前的原厂分区": {"en": "Could not save the factory partition before recovery", "ja": "復元前の出荷時パーティションを保存できません"},
  "原厂数据恢复尚未完成": {"en": "Factory data recovery has not completed", "ja": "出荷時データの復元が完了していません"},
  "未知恢复操作": {"en": "Unknown recovery operation", "ja": "不明な復元操作"},
  "恢复原厂数据": {"en":"Restore factory data","ja":"出荷時のデータを復元"},
  "备份不完整或原厂数据副本不一致": {"en":"The backup is incomplete or its factory data copies do not match","ja":"バックアップが不完全か、出荷時データの複製が一致しません"},
  "设备存储空间不足，请释放空间后重试": {"en":"Device storage is low. Free up space and try again.","ja":"本体の空き容量が不足しています。空き容量を確保してから再試行してください。"},
  "设备尚未重新连接，请检查电源和网络连接后重试。": {"en":"The device has not reconnected. Check its power and network connection, then try again.","ja":"本体に再接続できていません。電源とネットワーク接続を確認してから再試行してください。"},
  "正在等待设备完成恢复和重启。请保持连接，随后使用机身标签上的管理密码登录。": {"en":"Waiting for recovery and restart to finish. Stay connected, then sign in with the admin password on the device label.","ja":"復元と再起動の完了を待っています。接続を保ち、完了後に本体ラベルの管理パスワードでログインしてください。"},
  "原厂数据已恢复": {"en":"Factory data restored","ja":"出荷時のデータを復元しました"},
  "设备正在重新启动。请保持连接，随后使用机身标签上的管理密码登录。": {"en":"The device is restarting. Stay connected, then sign in with the admin password on its label.","ja":"再起動しています。接続を保ち、再起動後に本体ラベルの管理パスワードでログインしてください。"},
  "未找到有效的出厂设置。请上传这台设备在线刷前保存的完整 raw1 分区备份。": {"en":"Factory settings are unavailable. Upload the complete raw1 backup saved from this device before flashing.","ja":"有効な出荷時の設定がありません。書き込み前にこの本体から保存した raw1 パーティションの完全なバックアップを選択してください。"},
  "请使用上次恢复时选择的同一份备份": {"en":"Select the same backup you used for the interrupted restore.","ja":"前回の復元で使用したバックアップをもう一度選択してください。"},
  "选择 qraw 备份": {"en":"Choose qraw backup","ja":"qraw バックアップを選択"},
  "请选择完整的 3 MiB qraw 分区备份": {"en":"Choose a complete 3 MiB qraw partition backup","ja":"完全な 3 MiB の qraw パーティションのバックアップを選択してください"},
  "请选择完整的 Air6 原厂 qraw 备份，文件格式或机型不匹配": {"en":"Select a complete factory qraw backup for Air6. The format or model does not match.","ja":"ファイル形式または機種が一致しません。Air6 の工場出荷時の完全な qraw バックアップを選択してください。"},
  "缺少有效的 qraw 数据。请上传这台 Air6 在线刷前保存的完整 qraw 分区备份。": {"en":"Valid qraw data is missing. Upload the complete qraw partition backup saved from this Air6 before flashing.","ja":"有効な qraw データがありません。書き込み前にこの Air6 から保存した完全な qraw バックアップをアップロードしてください。"},
  "完整分区镜像 · 3 MiB · 无需压缩": {"en":"Full partition image · 3 MiB · Uncompressed","ja":"完全なパーティションイメージ · 3 MiB · 非圧縮"},
  "qraw 备份无法核对设备序列号。下方的 SN 只用于确认当前设备。": {"en":"The qraw backup cannot identify the device. The SN below only confirms the current Air6.","ja":"qraw バックアップから端末のシリアル番号を確認できません。以下の SN は現在の端末の確認にのみ使用します。"},
  "我确认该 qraw 备份来自这台 Air6。": {"en":"I confirm this qraw backup came from this Air6.","ja":"この qraw バックアップがこの Air6 のものであることを確認しました。"},
  "无法安全确认原厂分区，请检查分区表和读取状态后重试。": {"en":"Cannot verify the factory partitions. Check their layout and readability, then retry.","ja":"工場出荷時のパーティションを確認できません。構成と読み取り状態を確認して再試行してください。"},
  "无法核对本机出厂信息": {"en":"Cannot verify this device’s factory identity","ja":"この端末の工場出荷情報を確認できません"},
  "选择 raw1 备份": {"en":"Choose raw1 backup","ja":"raw1 バックアップを選択"},
  "重新选择备份": {"en":"Choose another backup","ja":"バックアップを選び直す"},
  "完整分区镜像 · 2 MiB · 无需压缩": {"en":"Complete partition image · 2 MiB · Uncompressed","ja":"完全なパーティションイメージ · 2 MiB · 非圧縮"},
  "输入机身标签上的 SN": {"en":"Enter the SN on this device’s label","ja":"本体ラベルの SN を入力"},
  "我确认此备份属于这台设备，SN 和 MAC 与机身标签一致。": {"en":"This backup belongs to this device, and its SN and MAC match the label.","ja":"この本体のバックアップであり、SN と MAC が本体ラベルと一致することを確認しました。"},
  "恢复完成后设备会重启，请勿断电。": {"en":"The device will restart after recovery. Keep the power connected.","ja":"復元後に再起動します。電源を切らないでください。"},
  "恢复并重启": {"en":"Restore and restart","ja":"復元して再起動"},
  "正在恢复…": {"en":"Restoring…","ja":"復元中…"},
  "正在处理…": {"en":"Processing…","ja":"処理中…"},
  "设备正在重新启动": {"en":"The device is restarting","ja":"本体を再起動しています"},
  "原厂数据恢复失败": {"en":"Factory data recovery failed","ja":"出荷時のデータを復元できませんでした"},
  "请选择完整的 2 MiB raw1 分区备份": {"en":"Choose a complete 2 MiB raw1 partition backup","ja":"完全な 2 MiB の raw1 パーティションバックアップを選択してください"},
  "备份中的原厂数据副本不一致": {"en":"The factory data copies in this backup do not match","ja":"バックアップ内の出荷時データの複製が一致しません"},
  "备份不包含有效的 Air6 原厂数据": {"en":"This backup does not contain valid Air6 factory data","ja":"有効な Air6 の出荷時データが含まれていません"},
  "恢复目录不可用": {"en":"Recovery storage is unavailable","ja":"復元用ストレージを利用できません"},
  "无法保存恢复数据": {"en":"Could not save recovery data","ja":"復元用データを保存できません"},
  "无法读取恢复数据": {"en":"Could not read recovery data","ja":"復元用データを読み取れません"},
  "无法读取完整分区": {"en":"Could not read the complete partition","ja":"パーティション全体を読み取れません"},
  "无法校验恢复数据": {"en":"Could not verify recovery data","ja":"復元用データを検証できません"},
  "找不到有效的 raw1 分区": {"en":"A valid raw1 partition could not be found","ja":"有効な raw1 パーティションが見つかりません"},
  "当前设备不需要原厂数据恢复": {"en":"Factory recovery is not available in the current device state","ja":"現在の本体の状態では出荷時データの復元を利用できません"},
  "无法创建恢复会话": {"en":"Could not start a recovery session","ja":"復元セッションを開始できません"},
  "备份确认已过期，请重新选择文件": {"en":"Backup confirmation expired. Select the file again.","ja":"確認の有効期限が切れました。ファイルを選び直してください。"},
  "分区状态已变化，请重新选择备份": {"en":"The partition changed. Select the backup again.","ja":"パーティションの状態が変わりました。バックアップを選び直してください。"},
  "备份已变化，请重新选择文件": {"en":"The backup changed. Select the file again.","ja":"バックアップが変わりました。ファイルを選び直してください。"},
  "请核对并输入本机标签上的 SN": {"en":"Check and enter the SN on this device’s label","ja":"この本体のラベルにある SN を確認して入力してください"},
  "写入校验失败，恢复未完成，请重新上传备份": {"en":"Write verification failed. Recovery is incomplete; upload the backup again.","ja":"書き込みの検証に失敗し、復元は未完了です。バックアップを再度アップロードしてください。"},
  "无法重新启动设备，请手动重启": {"en":"The device could not restart. Restart it manually.","ja":"再起動できませんでした。手動で再起動してください。"},
  "无法锁定原厂数据": {"en":"Could not lock factory data","ja":"出荷時データをロックできません"},
  "原厂数据正在处理中，请稍后重试": {"en":"Factory data is being processed. Try again shortly.","ja":"出荷時データを処理中です。しばらくしてから再試行してください。"},
  "原厂信息读取失败": {"en": "Factory settings unavailable", "ja": "工場出荷時の情報を読み取れません"},
  "无法读取设备的出厂设置，请检查原厂数据后重试。": {"en": "The device factory settings could not be read. Check the factory data and try again.", "ja": "本体の工場出荷時の設定を読み取れません。出荷時のデータを確認して再試行してください。"},
  "设备信息由原厂数据自动读取": {"en": "Device identity is read from factory data", "ja": "本体の識別情報は工場出荷時のデータから取得します"},
  "稍后激活": {"en": "Activate later", "ja": "後でアクティベート"},
  "激活状态": {"en": "Activation status", "ja": "アクティベーション状態"},
  "激活": {"en": "Activate", "ja": "アクティベート"},
  "APN 凭据无效": {"en": "Invalid APN credentials", "ja": "APN 認証情報が無効です"},
  "APN 参数无效": {"en": "Invalid APN settings", "ja": "APN 設定が無効です"},
  "APN 名称": {"en": "APN name", "ja": "APN 名"},
  "APN 名称无效": {"en": "Invalid APN name", "ja": "APN 名が無効です"},
  "APN 认证方式无效": {"en": "Invalid APN authentication method", "ja": "APN 認証方式が無効です"},
  "APN 配置回读失败": {"en": "Could not verify APN settings", "ja": "APN 設定を確認できませんでした"},
  "IP 类型": {"en": "IP type", "ja": "IP タイプ"},
  "IP 类型无效": {"en": "Invalid IP type", "ja": "IP タイプが無効です"},
  "IPK 插件文件": {"en": "IPK package file", "ja": "IPK パッケージファイル"},
  "LED 参数无效": {"en": "Invalid LED settings", "ja": "LED 設定が無効です"},
  "LED 控制": {"en": "LED control", "ja": "LED 制御"},
  "LED 服务暂不可用": {"en": "LED service unavailable", "ja": "LED サービスを利用できません"},
  "LED 设置已改变，请刷新后重试": {"en": "LED settings changed. Refresh and try again.", "ja": "LED 設定が変更されました。更新して再試行してください。"},
  "LED 设置正在处理中": {"en": "LED settings are being applied", "ja": "LED 設定を適用中です"},
  "MAC 地址": {"en": "MAC address", "ja": "MAC アドレス"},
  "MLO 频段组合": {"en": "MLO band combination", "ja": "MLO バンドの組み合わせ"},
  "MLO 频段组合无效": {"en": "Invalid MLO band combination", "ja": "MLO バンドの組み合わせが無効です"},
  "PCI 或频点超出范围": {"en": "PCI or channel number is out of range", "ja": "PCI またはチャネル番号が範囲外です"},
  "PCI 锁定参数无效": {"en": "Invalid cell lock settings", "ja": "セルロック設定が無効です"},
  "PCI 锁定网络类型无效": {"en": "Invalid cell lock network type", "ja": "セルロックのネットワーク種別が無効です"},
  "上传": {"en": "Upload", "ja": "アップロード"},
  "上传上限": {"en": "Upload limit", "ja": "上り速度の上限"},
  "上传中断，请重试": {"en": "Upload interrupted. Try again.", "ja": "アップロードが中断されました。再試行してください。"},
  "上传进度无效": {"en": "Invalid upload progress", "ja": "アップロードの進行状態が無効です"},
  "下载": {"en": "Download", "ja": "ダウンロード"},
  "下载上限": {"en": "Download limit", "ja": "下り速度の上限"},
  "不限速": {"en": "Unlimited", "ja": "制限なし"},
  "亮度": {"en": "Brightness", "ja": "明るさ"},
  "亮灯时段": {"en": "Lighting hours", "ja": "点灯時間帯"},
  "保存": {"en": "Save", "ja": "保存"},
  "保留关键配置": {"en": "Keep key settings", "ja": "主要な設定を保持"},
  "保留已保存密码": {"en": "Keep saved password", "ja": "保存済みのパスワードを保持"},
  "保留网络、登录、无线和流量记录后升级": {"en": "Keep network, login, Wi-Fi and usage data when upgrading", "ja": "ネットワーク、ログイン、Wi-Fi 設定と通信量の記録を保持して更新"},
  "全天": {"en": "All day", "ja": "終日"},
  "刷新状态": {"en": "Refresh status", "ja": "状態を更新"},
  "升级选项无效": {"en": "Invalid upgrade option", "ja": "更新オプションが無効です"},
  "可用运营商": {"en": "Available operators", "ja": "利用可能な通信事業者"},
  "同步": {"en": "Synchronize", "ja": "同期"},
  "同步当前设备时间": {"en": "Sync with this device", "ja": "この端末の時刻に同期"},
  "启用规则": {"en": "Enable rule", "ja": "ルールを有効にする"},
  "周一": {"en": "Mon", "ja": "月"},
  "周二": {"en": "Tue", "ja": "火"},
  "周三": {"en": "Wed", "ja": "水"},
  "周四": {"en": "Thu", "ja": "木"},
  "周五": {"en": "Fri", "ja": "金"},
  "周六": {"en": "Sat", "ja": "土"},
  "周日": {"en": "Sun", "ja": "日"},
  "填入 0 表示该方向不限速": {"en": "Enter 0 for no limit in that direction", "ja": "0 を入力すると、その方向の速度は制限されません"},
  "备份包含登录和网络配置，请妥善保管。": {"en": "This backup contains login and network settings. Keep it secure.", "ja": "バックアップにはログイン情報とネットワーク設定が含まれます。安全に保管してください。"},
  "安装": {"en": "Install", "ja": "インストール"},
  "安装本地插件": {"en": "Install local package", "ja": "ローカルパッケージをインストール"},
  "定时": {"en": "Scheduled", "ja": "時間指定"},
  "密码": {"en": "Password", "ja": "パスワード"},
  "导出": {"en": "Export", "ja": "エクスポート"},
  "导出配置备份": {"en": "Export configuration backup", "ja": "設定のバックアップをエクスポート"},
  "将使用当前浏览器所在设备的时间校准系统，并重新检查流量账期和定时任务。": {"en": "The router will use this device's clock, then recheck the billing period and schedules.", "ja": "このブラウザーを使用中の端末の時刻に合わせ、通信量の集計期間とスケジュールを再確認します。"},
  "将恢复备份中的配置并重新启动，网络地址和登录密码可能改变。": {"en": "The router will restore the backup and restart. Its network address and login password may change.", "ja": "バックアップの設定を復元して再起動します。接続先アドレスとログインパスワードが変更される場合があります。"},
  "局域网接口未就绪": {"en": "LAN interface is not ready", "ja": "LAN インターフェースが準備できていません"},
  "已保存，等待 LED 服务确认": {"en": "Saved; waiting for LED confirmation", "ja": "保存済み・LED サービスの確認待ち"},
  "已完成": {"en": "Completed", "ja": "完了"},
  "已应用": {"en": "Applied", "ja": "適用済み"},
  "已有其他服务管理限速规则": {"en": "Another service manages bandwidth rules", "ja": "別のサービスが帯域制限ルールを管理しています"},
  "已校准": {"en": "Synchronized", "ja": "同期済み"},
  "应用": {"en": "Apply", "ja": "適用"},
  "开启时间": {"en": "On time", "ja": "点灯時刻"},
  "开始时间": {"en": "Start time", "ja": "開始時刻"},
  "当前 LED 不支持亮度调节": {"en": "These LEDs do not support dimming", "ja": "この LED は明るさを調整できません"},
  "当前密码": {"en": "Current password", "ja": "現在のパスワード"},
  "当前拨号接口不支持 APN 配置": {"en": "This data interface does not support APN settings", "ja": "現在のデータ接続インターフェースは APN 設定に対応していません"},
  "当前无线状态未就绪": {"en": "Wi-Fi is not ready", "ja": "Wi-Fi が準備できていません"},
  "当前选择": {"en": "Current selection", "ja": "現在の選択"},
  "当前锁定": {"en": "Current lock", "ja": "現在のロック"},
  "恢复": {"en": "Restore", "ja": "復元"},
  "恢复系统配置": {"en": "Restore configuration", "ja": "システム設定を復元"},
  "手动": {"en": "Manual", "ja": "手動"},
  "手动输入": {"en": "Enter manually", "ja": "手動入力"},
  "打开 LuCI": {"en": "Open LuCI", "ja": "LuCI を開く"},
  "拨号接口重载失败，请检查网络状态": {"en": "Data interface reload failed. Check the connection.", "ja": "データ接続の再読み込みに失敗しました。接続状態を確認してください。"},
  "指示灯": {"en": "Indicator lights", "ja": "インジケーター"},
  "按设备分别设置上传和下载速率": {"en": "Set upload and download limits for each device", "ja": "端末ごとに上り・下り速度を設定"},
  "接入点 APN": {"en": "Access point (APN)", "ja": "アクセスポイント（APN）"},
  "插件信息无效": {"en": "Invalid package information", "ja": "パッケージ情報が無効です"},
  "插件可以修改系统。请确认文件来自可信来源。": {"en": "Packages can modify the system. Only install files from a trusted source.", "ja": "パッケージはシステムを変更できます。信頼できる提供元のファイルを使用してください。"},
  "插件安装失败，请检查依赖和系统日志": {"en": "Installation failed. Check dependencies and system logs.", "ja": "インストールに失敗しました。依存関係とシステムログを確認してください。"},
  "插件文件无效": {"en": "Invalid package file", "ja": "パッケージファイルが無効です"},
  "插件暂存文件不可用": {"en": "Staged package is unavailable", "ja": "一時保存したパッケージを利用できません"},
  "插件架构不兼容": {"en": "Incompatible package architecture", "ja": "パッケージのアーキテクチャが非対応です"},
  "插件架构与设备不兼容": {"en": "Package architecture does not match this device", "ja": "パッケージのアーキテクチャが端末と一致しません"},
  "插件空间信息无效": {"en": "Invalid package size information", "ja": "パッケージの容量情報が無効です"},
  "搜索期间蜂窝连接可能短暂中断。是否继续？": {"en": "Searching may briefly interrupt the cellular connection. Continue?", "ja": "検索中はモバイル接続が一時的に切れる場合があります。続行しますか？"},
  "搜索运营商": {"en": "Search operators", "ja": "通信事業者を検索"},
  "操作失败": {"en": "Operation failed", "ja": "操作に失敗しました"},
  "文件大小无效": {"en": "Invalid file size", "ja": "ファイルサイズが無効です"},
  "文件完整性校验失败": {"en": "File integrity check failed", "ja": "ファイルの整合性確認に失敗しました"},
  "文件尚未上传完整": {"en": "File upload is incomplete", "ja": "ファイルのアップロードが完了していません"},
  "文件尚未通过校验": {"en": "File has not passed validation", "ja": "ファイルの検証が完了していません"},
  "文件已就绪": {"en": "File ready", "ja": "ファイルの準備完了"},
  "文件用途无效": {"en": "Invalid file purpose", "ja": "ファイルの用途が無効です"},
  "无法保存 APN 配置": {"en": "Could not save APN settings", "ja": "APN 設定を保存できません"},
  "无法保存 LED 设置": {"en": "Could not save LED settings", "ja": "LED 設定を保存できません"},
  "无法保存维护状态": {"en": "Could not save maintenance status", "ja": "メンテナンスの状態を保存できません"},
  "无法保存蜂窝设置": {"en": "Could not save cellular settings", "ja": "モバイルネットワーク設定を保存できません"},
  "无法保存设备限速配置": {"en": "Could not save bandwidth limits", "ja": "端末の速度制限を保存できません"},
  "无法创建维护任务": {"en": "Could not create maintenance task", "ja": "メンテナンスタスクを作成できません"},
  "无法启动维护任务": {"en": "Could not start maintenance task", "ja": "メンテナンスタスクを開始できません"},
  "无法启动蜂窝操作": {"en": "Could not start cellular operation", "ja": "モバイルネットワークの操作を開始できません"},
  "无法暂存文件": {"en": "Could not stage file", "ja": "ファイルを一時保存できません"},
  "无法读取网络接口": {"en": "Could not read network interfaces", "ja": "ネットワークインターフェースを取得できません"},
  "无法读取网络配置": {"en": "Could not read network settings", "ja": "ネットワーク設定を読み込めません"},
  "无法锁定无线配置": {"en": "Could not lock Wi-Fi settings", "ja": "Wi-Fi 設定をロックできません"},
  "无需认证": {"en": "None", "ja": "認証なし"},
  "时间保存失败": {"en": "Could not save time", "ja": "時刻を保存できません"},
  "时间参数无效": {"en": "Invalid time", "ja": "時刻が無効です"},
  "时间同步状态": {"en": "Time synchronization", "ja": "時刻の同期状態"},
  "暂存文件不完整": {"en": "Staged file is incomplete", "ja": "一時保存したファイルが不完全です"},
  "暂存文件发生变化，请重新上传": {"en": "Staged file changed. Upload it again.", "ja": "一時保存したファイルが変更されました。再度アップロードしてください。"},
  "暂无限速规则": {"en": "No bandwidth rules", "ja": "速度制限ルールはありません"},
  "更改后蜂窝连接可能重新建立。是否继续？": {"en": "The cellular connection may reconnect after this change. Continue?", "ja": "変更後にモバイル接続が再接続される場合があります。続行しますか？"},
  "未知 LED 设置": {"en": "Unknown LED setting", "ja": "不明な LED 設定です"},
  "未知维护操作": {"en": "Unknown maintenance operation", "ja": "不明なメンテナンス操作です"},
  "未知蜂窝设置": {"en": "Unknown cellular setting", "ja": "不明なモバイルネットワーク設定です"},
  "未知设备限速操作": {"en": "Unknown bandwidth operation", "ja": "不明な速度制限操作です"},
  "未锁定": {"en": "Unlocked", "ja": "ロックなし"},
  "架构": {"en": "Architecture", "ja": "アーキテクチャ"},
  "模组未确认设置，请刷新后重试": {"en": "Module did not confirm the setting. Refresh and try again.", "ja": "モジュールから設定を確認できませんでした。更新して再試行してください。"},
  "模组状态暂不可用": {"en": "Module status unavailable", "ja": "モジュールの状態を取得できません"},
  "正在处理": {"en": "Processing", "ja": "処理中"},
  "正在搜索运营商，最长需要三分钟": {"en": "Searching operators. This may take up to three minutes.", "ja": "通信事業者を検索中です。最大 3 分かかります。"},
  "正在校验": {"en": "Validating", "ja": "検証中"},
  "正在等待设备完成重新启动": {"en": "Waiting for the router to restart", "ja": "ルーターの再起動を待っています"},
  "正在读取或应用蜂窝设置": {"en": "Reading or applying cellular settings", "ja": "モバイルネットワーク設定を取得・適用中"},
  "添加设备": {"en": "Add device", "ja": "端末を追加"},
  "清除配置和流量记录，升级后重新初始化": {"en": "Clear settings and usage data, then set up after upgrading", "ja": "設定と通信量の記録を消去し、更新後に初期設定"},
  "熄灭时间": {"en": "Off time", "ja": "消灯時刻"},
  "版本": {"en": "Version", "ja": "バージョン"},
  "物理小区 PCI": {"en": "Physical cell ID (PCI)", "ja": "物理セル ID（PCI）"},
  "物理小区锁定": {"en": "Cell lock", "ja": "セルロック"},
  "状态": {"en": "Status", "ja": "状態"},
  "生效中": {"en": "Active", "ja": "適用中"},
  "生效时段": {"en": "Active hours", "ja": "適用時間帯"},
  "硬件加速控制不可用": {"en": "Hardware acceleration control unavailable", "ja": "ハードウェア高速化を制御できません"},
  "确认": {"en": "Confirm", "ja": "確認"},
  "确认蜂窝设置": {"en": "Confirm cellular settings", "ja": "モバイルネットワーク設定を確認"},
  "禁止接入": {"en": "Forbidden", "ja": "接続不可"},
  "移除限速规则": {"en": "Remove bandwidth rule", "ja": "速度制限ルールを削除"},
  "等待应用": {"en": "Waiting to apply", "ja": "適用待ち"},
  "等待时段": {"en": "Outside active hours", "ja": "適用時間外"},
  "等待时间校准，暂时按全天亮灯": {"en": "Waiting for time sync; lights stay on for now", "ja": "時刻の同期待ち・現在は終日点灯"},
  "等待网络校时": {"en": "Waiting for time sync", "ja": "時刻の同期待ち"},
  "系统时间": {"en": "System time", "ja": "システム時刻"},
  "系统未完成重启，请重试": {"en": "Restart did not complete. Try again.", "ja": "再起動が完了しませんでした。再試行してください。"},
  "系统维护": {"en": "System maintenance", "ja": "システムメンテナンス"},
  "系统维护失败，请重试": {"en": "Maintenance failed. Try again.", "ja": "メンテナンスに失敗しました。再試行してください。"},
  "系统维护正在进行，请稍后重试": {"en": "System maintenance is in progress. Try again later.", "ja": "システムメンテナンス中です。しばらくしてから再試行してください。"},
  "结束时间": {"en": "End time", "ja": "終了時刻"},
  "统一网络来源无效": {"en": "Invalid shared network source", "ja": "共通ネットワークの参照元が無効です"},
  "维护任务": {"en": "Maintenance task", "ja": "メンテナンスタスク"},
  "维护任务中断，请重试": {"en": "Maintenance task interrupted. Try again.", "ja": "メンテナンスタスクが中断されました。再試行してください。"},
  "维护任务已失效，请重试": {"en": "Maintenance task expired. Try again.", "ja": "メンテナンスタスクが失効しました。再試行してください。"},
  "维护任务已改变，请重新选择文件": {"en": "Maintenance task changed. Select the file again.", "ja": "メンテナンスタスクが変更されました。ファイルを選び直してください。"},
  "维护暂存区不可用": {"en": "Maintenance staging area unavailable", "ja": "メンテナンス用の一時領域を利用できません"},
  "编辑": {"en": "Edit", "ja": "編集"},
  "网络配置存在尚未保存的更改": {"en": "Network settings have unsaved changes", "ja": "ネットワーク設定に未保存の変更があります"},
  "网络配置已改变，请重试": {"en": "Network settings changed. Try again.", "ja": "ネットワーク設定が変更されました。再試行してください。"},
  "蜂窝操作中断，请刷新后重试": {"en": "Cellular operation interrupted. Refresh and try again.", "ja": "モバイルネットワーク操作が中断されました。更新して再試行してください。"},
  "蜂窝设置不可用": {"en": "Cellular settings unavailable", "ja": "モバイルネットワーク設定を利用できません"},
  "蜂窝设置失败，请重试": {"en": "Cellular settings failed. Try again.", "ja": "モバイルネットワーク設定に失敗しました。再試行してください。"},
  "蜂窝设置已改变，请刷新后重试": {"en": "Cellular settings changed. Refresh and try again.", "ja": "モバイルネットワーク設定が変更されました。更新して再試行してください。"},
  "蜂窝设置正在处理中": {"en": "Cellular settings are being applied", "ja": "モバイルネットワーク設定を適用中です"},
  "认证方式": {"en": "Authentication", "ja": "認証方式"},
  "设备": {"en": "Device", "ja": "端末"},
  "设备备注": {"en": "Device label", "ja": "端末の名前"},
  "设备存储空间不足": {"en": "Not enough device storage", "ja": "端末の空き容量が不足しています"},
  "设备限速": {"en": "Device bandwidth limits", "ja": "端末の速度制限"},
  "设备限速参数无效": {"en": "Invalid bandwidth limits", "ja": "速度制限の設定値が無効です"},
  "设备限速暂不可用": {"en": "Bandwidth limits unavailable", "ja": "速度制限を利用できません"},
  "设备限速正在处理中": {"en": "Bandwidth limits are being applied", "ja": "速度制限を適用中です"},
  "设备限速规则": {"en": "Device bandwidth rule", "ja": "端末の速度制限ルール"},
  "设备限速规则应用失败": {"en": "Could not apply bandwidth rules", "ja": "速度制限ルールを適用できません"},
  "设备限速规则读回不一致": {"en": "Bandwidth rule verification failed", "ja": "速度制限ルールの確認に失敗しました"},
  "设备限速配置已改变，请刷新后重试": {"en": "Bandwidth settings changed. Refresh and try again.", "ja": "速度制限の設定が変更されました。更新して再試行してください。"},
  "设备限速配置无效": {"en": "Invalid bandwidth configuration", "ja": "速度制限の設定が無効です"},
  "请先关闭软件流量卸载，再启用设备限速": {"en": "Disable software flow offloading before enabling bandwidth limits", "ja": "ソフトウェアフローオフロードを無効にしてから速度制限を有効にしてください"},
  "请求编号无效": {"en": "Invalid request ID", "ja": "リクエスト ID が無効です"},
  "请确认维护操作": {"en": "Confirm this maintenance operation", "ja": "メンテナンス操作を確認してください"},
  "请确认蜂窝设置操作": {"en": "Confirm the cellular settings operation", "ja": "モバイルネットワーク設定の操作を確認してください"},
  "请确认重启并等待当前操作完成": {"en": "Confirm restart and wait for the current operation to finish", "ja": "再起動を確認し、現在の操作が完了するまでお待ちください"},
  "请输入有效的速率": {"en": "Enter a valid rate", "ja": "有効な速度を入力してください"},
  "请选择至少两个支持 MLO 的频段": {"en": "Select at least two MLO-capable bands", "ja": "MLO 対応のバンドを 2 つ以上選択してください"},
  "软件包": {"en": "Package", "ja": "パッケージ"},
  "运营商代码必须为 5 或 6 位数字": {"en": "Operator code must contain 5 or 6 digits", "ja": "事業者コードは 5 桁または 6 桁の数字で入力してください"},
  "运营商代码（MCC + MNC）": {"en": "Operator code (MCC + MNC)", "ja": "事業者コード（MCC + MNC）"},
  "运营商选择": {"en": "Operator selection", "ja": "通信事業者の選択"},
  "运营商选择模式无效": {"en": "Invalid operator selection mode", "ja": "通信事業者の選択方式が無効です"},
  "选择方式": {"en": "Selection mode", "ja": "選択方式"},
  "速率单位": {"en": "Rate unit", "ja": "速度の単位"},
  "配置备份与恢复": {"en": "Configuration backup and restore", "ja": "設定のバックアップと復元"},
  "配置备份文件": {"en": "Configuration backup file", "ja": "設定バックアップファイル"},
  "配置备份无效或与设备不兼容": {"en": "Backup is invalid or incompatible with this device", "ja": "バックアップが無効か、この端末に対応していません"},
  "配置恢复失败，已还原原配置": {"en": "Restore failed. Previous settings were recovered.", "ja": "復元に失敗しました。元の設定に戻しました。"},
  "配置方式": {"en": "Configuration mode", "ja": "設定方式"},
  "重启请求失败": {"en": "Restart request failed", "ja": "再起動の要求に失敗しました"},
  "重复日期": {"en": "Repeat on", "ja": "繰り返す曜日"},
  "重新启动": {"en": "Restart", "ja": "再起動"},
  "重新启动期间网络会暂时中断。": {"en": "The network will be briefly unavailable during restart.", "ja": "再起動中はネットワークが一時的に利用できなくなります。"},
  "重新启动系统": {"en": "Restart system", "ja": "システムを再起動"},
  "频点 ARFCN": {"en": "Channel number (ARFCN)", "ja": "チャネル番号（ARFCN）"},
  "高级管理界面": {"en": "Advanced management", "ja": "詳細管理画面"},
  "设备标识": {"en": "Device identity", "ja": "デバイス識別情報"},
  "模组与固件": {"en": "Module and firmware", "ja": "モジュールとファームウェア"},
  "存储空间": {"en": "Storage", "ja": "ストレージ容量"},
  "设备厂商": {"en": "Manufacturer", "ja": "メーカー"},
  "设备型号": {"en": "Device model", "ja": "機種名"},
  "设备 SN": {"en": "Serial number (SN)", "ja": "シリアル番号（SN）"},
  "模组当前 IMEI": {"en": "Current module IMEI", "ja": "現在のモジュール IMEI"},
  "设备 MAC": {"en": "MAC address", "ja": "MAC アドレス"},
  "设备模组型号": {"en": "Cellular module model", "ja": "通信モジュール型番"},
  "设备固件版本": {"en": "Firmware version", "ja": "ファームウェアバージョン"},
  "无线 ADB 调试已开启": {"en":"Wireless ADB debugging enabled","ja":"ワイヤレス ADB デバッグを有効にしました"},
  "无线 ADB 调试开启失败": {"en":"Couldn’t enable wireless ADB debugging","ja":"ワイヤレス ADB デバッグを有効にできませんでした"},
  "请先开启局域网 SSH 服务": {"en":"Enable SSH on the LAN first","ja":"先に LAN の SSH を有効にしてください"},
  "请通过管理局域网开启无线 ADB": {"en":"Enable wireless ADB from the management LAN","ja":"管理用 LAN からワイヤレス ADB を有効にしてください"},
  "设备固件编译时间": {"en": "Firmware build time", "ja": "ファームウェアビルド日時"},
  "基带固件版本": {"en": "Baseband version", "ja": "ベースバンドバージョン"},
  "基带编译时间": {"en": "Baseband build time", "ja": "ベースバンドビルド日時"},
  "总量": {"en": "Total", "ja": "合計容量"},
  "空闲": {"en": "Free", "ja": "空き容量"},
  "未挂载": {"en": "Not mounted", "ja": "未マウント"},
  "使用率": {"en": "Usage", "ja": "使用率"},
  "共享文件系统": {"en": "Shared filesystem", "ja": "共有ファイルシステム"},
  "临时存储": {"en": "Temporary storage", "ja": "一時ストレージ"},
  "只读": {"en": "Read only", "ja": "読み取り専用"},
  "正在读取设备信息": {"en": "Reading device information", "ja": "デバイス情報を取得中"},
  "连接概况": {"en": "Connection overview", "ja": "接続概要"},
  "协议与签约信息": {"en": "Protocol and subscription", "ja": "プロトコルと契約情報"},
  "网络标识": {"en": "Network identity", "ja": "ネットワーク識別情報"},
  "协议状态": {"en": "Protocol status", "ja": "プロトコル状態"},
  "签约速率": {"en": "Subscribed rates", "ja": "契約速度"},
  "详细诊断": {"en": "Detailed diagnostics", "ja": "詳細診断"},
  "展开全部详情": {"en": "Expand all details", "ja": "すべての詳細を展開"},
  "收起全部详情": {"en": "Collapse all details", "ja": "すべての詳細を閉じる"},
  "详细指标": {"en": "Details", "ja": "詳細指標"},
  "{carrier} 详细指标": {"en": "Details for {carrier}", "ja": "{carrier} の詳細指標"},
  "小区与频点": {"en": "Cell and frequency", "ja": "セルと周波数"},
  "信号与功率": {"en": "Signal and power", "ja": "信号と電力"},
  "链路传输": {"en": "Link transmission", "ja": "リンク伝送"},
  "其他指标": {"en": "Other metrics", "ja": "その他の指標"},
  "带宽": {"en": "Bandwidth", "ja": "帯域幅"},
  "BWP 带宽": {"en": "BWP bandwidth", "ja": "BWP 帯域幅"},
  "调制": {"en": "Modulation", "ja": "変調方式"},
  "MIMO 层数": {"en": "MIMO layers", "ja": "MIMO レイヤー数"},
  "传输模式": {"en": "Transmission mode", "ja": "伝送モード"},
  "吞吐量": {"en": "Throughput", "ja": "スループット"},
  "连接与协议状态": {"en": "Connection and protocol", "ja": "接続とプロトコル"},
  "MAC 层调度与误块率": {"en": "MAC scheduling and block errors", "ja": "MAC スケジューリングとブロック誤り率"},
  "信道与波束测量": {"en": "Channel and beam measurements", "ja": "チャネルとビームの測定"},
  "TDD 时隙配置": {"en": "TDD slot configuration", "ja": "TDD スロット設定"},
  "信道反馈与缓冲状态": {"en": "Channel feedback and buffer status", "ja": "チャネルフィードバックとバッファ状態"},
  "接入与切换统计": {"en": "Access and handover statistics", "ja": "アクセスとハンドオーバー統計"},
  "4G 连接态": {"en": "4G connected", "ja": "4G 接続中"},
  "5G 空闲态": {"en": "5G idle", "ja": "5G アイドル"},
  "5G 连接态": {"en": "5G connected", "ja": "5G 接続中"},
  "CA · 已激活 {active} / 已配置 {configured}": {"en": "CA · {active} active / {configured} configured", "ja": "CA · 有効 {active} / 設定済み {configured}"},
  "DCNR 限制": {"en": "DCNR restriction", "ja": "DCNR 制限"},
  "EN-DC 支持": {"en": "EN-DC availability", "ja": "EN-DC 対応"},
  "IMS 签约上行": {"en": "IMS uplink AMBR", "ja": "IMS 上り AMBR"},
  "IMS 签约下行": {"en": "IMS downlink AMBR", "ja": "IMS 下り AMBR"},
  "LTE CSI 周期": {"en": "LTE CSI periodicity", "ja": "LTE CSI 周期"},
  "MAC 上行": {"en": "MAC uplink", "ja": "MAC 上り"},
  "MAC 下行": {"en": "MAC downlink", "ja": "MAC 下り"},
  "NR CSI {slot} 周期": {"en": "NR CSI {slot} periodicity", "ja": "NR CSI {slot} 周期"},
  "NR CSI {slot} 类型": {"en": "NR CSI {slot} type", "ja": "NR CSI {slot} 種類"},
  "RACH 失败": {"en": "RACH failures", "ja": "RACH 失敗"},
  "RACH 尝试": {"en": "RACH attempts", "ja": "RACH 試行"},
  "RRC 失败": {"en": "RRC failures", "ja": "RRC 失敗"},
  "RRC 尝试": {"en": "RRC attempts", "ja": "RRC 試行"},
  "RRC 时长": {"en": "RRC duration", "ja": "RRC 接続時間"},
  "RRC 状态": {"en": "RRC state", "ja": "RRC 状態"},
  "RRC 阶段": {"en": "RRC stage", "ja": "RRC フェーズ"},
  "SCG 故障": {"en": "SCG failures", "ja": "SCG 障害"},
  "SCG 变更失败": {"en": "SCG change failures", "ja": "SCG 変更失敗"},
  "SCG 变更次数": {"en": "SCG changes", "ja": "SCG 変更回数"},
  "SSB 平均 RSRP": {"en": "SSB average RSRP", "ja": "SSB 平均 RSRP"},
  "SSB 平均 SINR": {"en": "SSB average SINR", "ja": "SSB 平均 SINR"},
  "SSB 最佳波束": {"en": "Best SSB beam", "ja": "最適 SSB ビーム"},
  "TRS 平均 RSRP": {"en": "TRS average RSRP", "ja": "TRS 平均 RSRP"},
  "TRS 平均 SINR": {"en": "TRS average SINR", "ja": "TRS 平均 SINR"},
  "{network} BSR 类型": {"en": "{network} BSR type", "ja": "{network} BSR 種類"},
  "{network} MAC BSR": {"en": "{network} MAC BSR", "ja": "{network} MAC BSR"},
  "上行 BLER": {"en": "Uplink BLER", "ja": "上り BLER"},
  "下行 BLER": {"en": "Downlink BLER", "ja": "下り BLER"},
  "上行调度": {"en": "Uplink grants", "ja": "上りスケジューリング"},
  "下行调度": {"en": "Downlink grants", "ja": "下りスケジューリング"},
  "下行 ARFCN": {"en": "Downlink ARFCN", "ja": "下り ARFCN"},
  "不支持": {"en": "Unavailable", "ja": "非対応"},
  "仅短信": {"en": "SMS only", "ja": "SMS のみ"},
  "会话拒绝码": {"en": "Session reject code", "ja": "セッション拒否コード"},
  "位置更新拒绝码": {"en": "Location update reject code", "ja": "位置更新拒否コード"},
  "信号等级": {"en": "Signal level", "ja": "信号レベル"},
  "切换尝试": {"en": "Handover attempts", "ja": "ハンドオーバー試行"},
  "切换失败次数": {"en": "Handover failures", "ja": "ハンドオーバー失敗"},
  "双工接入": {"en": "Radio access", "ja": "無線アクセス"},
  "受限": {"en": "Restricted", "ja": "制限あり"},
  "受限服务": {"en": "Limited service", "ja": "限定サービス"},
  "合计": {"en": "Total", "ja": "合計"},
  "支持": {"en": "Available", "ja": "対応"},
  "无服务": {"en": "No service", "ja": "圏外"},
  "无线链路故障": {"en": "Radio link failures", "ja": "無線リンク障害"},
  "显示未激活载波": {"en": "Show inactive carriers", "ja": "非アクティブなキャリアを表示"},
  "最佳波束 RSRP": {"en": "Best beam RSRP", "ja": "最適ビーム RSRP"},
  "服务拒绝": {"en": "Service denied", "ja": "サービス拒否"},
  "服务拒绝码": {"en": "Service reject code", "ja": "サービス拒否コード"},
  "未受限": {"en": "Not restricted", "ja": "制限なし"},
  "未知": {"en": "Unknown", "ja": "不明"},
  "核心网": {"en": "Core network", "ja": "コアネットワーク"},
  "正在搜索": {"en": "Searching", "ja": "検索中"},
  "注册更新拒绝码": {"en": "Registration update reject code", "ja": "登録更新拒否コード"},
  "漫游仅短信": {"en": "Roaming, SMS only", "ja": "ローミング・SMS のみ"},
  "漫游服务": {"en": "Roaming service", "ja": "ローミングサービス"},
  "空闲态": {"en": "Idle", "ja": "アイドル"},
  "运营商": {"en": "Operator", "ja": "通信事業者"},
  "连接态": {"en": "Connected", "ja": "接続中"},
  "鉴权拒绝码": {"en": "Authentication reject code", "ja": "認証拒否コード"},
  "链路": {"en": "Link", "ja": "リンク"},
  "附着拒绝码": {"en": "Attach reject code", "ja": "アタッチ拒否コード"},
  "隐藏未激活载波": {"en": "Hide inactive carriers", "ja": "非アクティブなキャリアを非表示"},
  "本月已用流量": {"en": "Used this month", "ja": "今月の通信量"},
  "本次开机已用流量": {"en": "Used since startup", "ja": "起動後の通信量"},
  "累计已用": {"en": "Total used", "ja": "累計使用量"},
  "校准": {"en": "Calibrate", "ja": "補正"},
  "恢复联网": {"en": "Resume connection", "ja": "接続を再開"},
  "限制类型": {"en": "Plan type", "ja": "プランの種類"},
  "月度流量包": {"en": "Monthly allowance", "ja": "月間データプラン"},
  "一次性流量包": {"en": "One-time allowance", "ja": "使い切りデータプラン"},
  "重置时间": {"en": "Reset time", "ja": "リセット時刻"},
  "每月 {day} 日": {"en": "Day {day} of each month", "ja": "毎月{day}日"},
  "数据暂停": {"en": "Data paused", "ja": "データ通信を一時停止"},
  "流量上限": {"en": "Data allowance", "ja": "データ上限"},
  "警告阈值": {"en": "Warning threshold", "ja": "警告しきい値"},
  "通知号码": {"en": "Notification number", "ja": "通知先電話番号"},
  "短信语言": {"en": "SMS language", "ja": "SMSの言語"},
  "不限量": {"en": "Unlimited", "ja": "無制限"},
  "应用后可能自动断开蜂窝网络。": {"en": "Applying this setting may disconnect the cellular network.", "ja": "適用するとモバイル通信が自動的に切断される場合があります。"},
  "已达到流量上限": {"en": "Data limit reached", "ja": "データ上限に達しました"},
  "已用流量 {used}，已达到或超过设定的 {limit} 上限。应用后可能自动断开蜂窝网络。": {"en": "You’ve used {used}, which meets or exceeds the {limit} limit. Applying this setting may disconnect the cellular network.", "ja": "使用量は {used} で、設定した上限 {limit} に達しているか上回っています。適用するとモバイル通信が自動的に切断される場合があります。"},
  "仍要应用": {"en": "Apply anyway", "ja": "このまま適用"},
  "校准流量": {"en": "Calibrate usage", "ja": "使用量を補正"},
  "已用流量": {"en": "Used data", "ja": "使用済みデータ"},
  "清零": {"en": "Clear", "ja": "ゼロにする"},
  "已用": {"en": "Used", "ja": "使用済み"},
  "剩余": {"en": "Remaining", "ja": "残り"},
  "本期已解除限制": {"en": "Limit suspended for this period", "ja": "今期の制限を解除済み"},
  "恢复后，本周期将不再自动断网。": {"en": "After resuming, the connection will not be cut off again during this period.", "ja": "再開すると、今期は上限に達しても自動切断されません。"},
  "流量服务暂不可用": {"en": "Data usage service is unavailable", "ja": "データ使用量サービスを利用できません"},
  "流量操作失败": {"en": "Data usage operation failed", "ja": "データ使用量の操作に失敗しました"},
  "流量存储不可用": {"en": "Data usage storage is unavailable", "ja": "データ使用量の保存先を利用できません"},
  "流量记录损坏": {"en": "Data usage records are damaged", "ja": "データ使用量の記録が破損しています"},
  "流量配置无效": {"en": "Invalid data limit settings", "ja": "データ制限の設定が無効です"},
  "校准数值无效": {"en": "Invalid calibration values", "ja": "補正値が無効です"},
  "请先启用流量限制": {"en": "Enable the data limit first", "ja": "先にデータ使用量制限を有効にしてください"},
  "当前没有流量限制触发的断网": {"en": "The connection was not stopped by a data limit", "ja": "データ制限による切断はありません"},
  "蜂窝网络切换失败": {"en": "Unable to change cellular connection state", "ja": "モバイル接続の状態を変更できません"},
  "蜂窝控制暂不可用": {"en": "Cellular controls are currently unavailable", "ja": "現在モバイルネットワークを制御できません"},
  "正在切换蜂窝网络，请稍后重试": {"en": "Cellular connection is changing. Please retry shortly.", "ja": "モバイル接続を切り替えています。しばらくしてから再試行してください。"},
  "流量统计暂不可用": {"en": "Data usage measurement is unavailable", "ja": "データ使用量を計測できません"},
  "等待时间同步": {"en": "Waiting for time synchronization", "ja": "時刻の同期を待っています"},
  "设置已变化，请刷新后重试": {"en": "Settings have changed. Refresh and try again.", "ja": "設定が変更されました。更新してから再試行してください。"},
  "语音信箱": {"en": "Voicemail", "ja": "留守番電話"},
  "语音留言": {"en": "Voicemail", "ja": "留守番電話"},
  "新建通话": {"en": "New call", "ja": "新規通話"},
  "启用麦克风": {"en": "Enable microphone", "ja": "マイクを有効にする"},
  "麦克风已就绪": {"en": "Microphone ready", "ja": "マイク準備完了"},
  "麦克风未授权": {"en": "Microphone not allowed", "ja": "マイク未許可"},

  "去电": {"en": "Outgoing", "ja": "発信"},
  "允许麦克风": {"en": "Allow microphone", "ja": "マイクを許可"},
  "麦克风已授权": {"en": "Microphone allowed", "ja": "マイク許可済み"},
  "麦克风不可用": {"en": "Microphone unavailable", "ja": "マイクを利用できません"},
  "通话音频已断开": {"en": "Call audio disconnected", "ja": "通話音声が切断されました"},
  "自动应答": {"en": "Auto answered", "ja": "自動応答"},
  "选择会话": {"en": "Select a conversation", "ja": "会話を選択"},
  "未读留言": {"en": "Unread voicemail", "ja": "未再生の留守番電話"},
  "播放留言": {"en": "Play voicemail", "ja": "留守番電話を再生"},
  "暂停": {"en": "Pause", "ja": "一時停止"},
  "留言进度": {"en": "Voicemail position", "ja": "留守番電話の再生位置"},
  "播放失败": {"en": "Playback failed", "ja": "再生できません"},
  "下载留言": {"en": "Download voicemail", "ja": "留守番電話をダウンロード"},
  "删除留言": {"en": "Delete voicemail", "ja": "留守番電話を削除"},
  "删除全部留言": {"en": "Delete all voicemails", "ja": "留守番電話をすべて削除"},
  "删除通话会话": {"en": "Delete call conversation", "ja": "通話履歴を削除"},
  "短信中心": {"en": "SMS service center", "ja": "SMS センター"},
  "短信中心号码": {"en": "Service center number", "ja": "SMS センター番号"},
  "SIM 短信存储已满": {"en": "SIM message storage full", "ja": "SIM の SMS 保存容量がいっぱいです"},
  "操作已过期，请刷新后重试": {"en": "Operation expired. Refresh and retry.", "ja": "操作が期限切れです。更新して再試行してください。"},
  "语音留言录制中": {"en": "Recording voicemail", "ja": "留守番電話を録音中"},
  "留言不存在": {"en": "Voicemail unavailable", "ja": "留守番電話がありません"},
  "留言删除失败": {"en": "Unable to delete voicemail", "ja": "留守番電話を削除できません"},
  "厂商": {"en": "Manufacturer", "ja": "メーカー"},
  "固件版本": {"en": "Firmware version", "ja": "ファームウェアバージョン"},
  '雷达检测中（DFS）': { 'en': 'Radar check (DFS)', 'ja': 'レーダー検出中（DFS）' },
  '自动选频中': { 'en': 'Selecting channel', 'ja': 'チャネル選択中' },
  "当前版本更新日志": {"en": "Current release notes", "ja": "現在のバージョンの更新履歴"},
  "暂无更新日志": {"en": "No release notes available", "ja": "更新履歴はありません"},
  "本次更新内容": {"en": "What’s new", "ja": "今回の更新内容"},
  "更新日志读取失败": {"en": "Unable to read release notes", "ja": "更新履歴を読み込めません"},
  "更新日志内容无效": {"en": "Invalid release notes", "ja": "更新履歴の内容が無効です"},
  "更新日志保存失败": {"en": "Unable to save release notes", "ja": "更新履歴を保存できません"},
  "升级包信息与固件不匹配": {"en": "The bundle information does not match the firmware", "ja": "更新パッケージの情報がファームウェアと一致しません"},
  "升级包缺少更新日志": {"en": "The bundle is missing release notes", "ja": "更新パッケージに更新履歴がありません"},
  "配置": {
    "en": "Configuration",
    "ja": "設定"
  },
  "总览": {
    "en": "Overview",
    "ja": "概要"
  },
  "蜂窝网络指标": {
    "en": "Cellular metrics",
    "ja": "モバイル通信の指標"
  },
  "锁定控制": {
    "en": "Lock controls",
    "ja": "ロック設定"
  },
  "网络配置": {
    "en": "Network settings",
    "ja": "ネットワーク設定"
  },
  "流量限制": {
    "en": "Data limits",
    "ja": "データ使用量の制限"
  },
  "短信": {
    "en": "Messages",
    "ja": "SMS"
  },
  "通话": {
    "en": "Calls",
    "ja": "通話"
  },
  "多频合一 / MLO": {
    "en": "Unified Wi-Fi / MLO",
    "ja": "バンド統合 / MLO"
  },
  "UPnP IGD 和 PCP/NAT-PMP 服务": {
    "en": "UPnP IGD and PCP/NAT-PMP",
    "ja": "UPnP IGD・PCP/NAT-PMP"
  },
  "防火墙": {
    "en": "Firewall",
    "ja": "ファイアウォール"
  },
  "管理权": {
    "en": "Administration",
    "ja": "管理アクセス"
  },
  "辅助按钮配置": {
    "en": "Auxiliary button",
    "ja": "補助ボタン設定"
  },
  "USB 接口配置": {
    "en": "USB settings",
    "ja": "USB 設定"
  },
  "系统升级": {
    "en": "System update",
    "ja": "システム更新"
  },
  "关于本机": {
    "en": "About this device",
    "ja": "このデバイスについて"
  },
  "AT 调试": {
    "en": "AT console",
    "ja": "AT コンソール"
  },
  "网络测速": {
    "en": "Speed test",
    "ja": "速度テスト"
  },
  "信令分析": {
    "en": "Signaling analysis",
    "ja": "シグナリング解析"
  },
  "蜂窝网络": {
    "en": "Cellular",
    "ja": "モバイル通信"
  },
  "系统偏好设置": {
    "en": "Settings",
    "ja": "設定"
  },
  "工具箱": {
    "en": "Tools",
    "ja": "ツール"
  },
  "39Wrt 总览": {
    "en": "39Wrt overview",
    "ja": "39Wrt 概要"
  },
  "打开菜单": {
    "en": "Open menu",
    "ja": "メニューを開く"
  },
  "浅色": {
    "en": "Light",
    "ja": "ライト"
  },
  "深色": {
    "en": "Dark",
    "ja": "ダーク"
  },
  "跟随系统": {
    "en": "System",
    "ja": "システムに合わせる"
  },
  "外观": {
    "en": "Appearance",
    "ja": "外観"
  },
  "选择外观": {
    "en": "Choose appearance",
    "ja": "外観を選択"
  },
  "跳至内容": {
    "en": "Skip to content",
    "ja": "コンテンツに移動"
  },
  "来电": {
    "en": "Incoming call",
    "ja": "着信"
  },
  "未知号码": {
    "en": "Unknown number",
    "ja": "不明な番号"
  },
  "接听": {
    "en": "Answer",
    "ja": "応答"
  },
  "拒接": {
    "en": "Decline",
    "ja": "拒否"
  },
  "查看通话": {
    "en": "View call",
    "ja": "通話を表示"
  },
  "正在重试…": {
    "en": "Retrying…",
    "ja": "再試行中…"
  },
  "当前页面将保留": {
    "en": "Your current page will stay open",
    "ja": "現在のページは開いたままです"
  },
  "在新标签页打开": {
    "en": "Open in a new tab",
    "ja": "新しいタブで開く"
  },
  "重新打开": {
    "en": "Reopen",
    "ja": "開き直す"
  },
  "关闭": {
    "en": "Off",
    "ja": "オフ"
  },
  "载波信息": {
    "en": "Carriers",
    "ja": "キャリア情報"
  },
  "无线详情": {
    "en": "Radio details",
    "ja": "無線の詳細"
  },
  "暂无载波信息": {
    "en": "No carrier information",
    "ja": "キャリア情報なし"
  },
  "设备与上行地址": {
    "en": "Device and uplink addresses",
    "ja": "デバイスと上位回線のアドレス"
  },
  "基带版本": {
    "en": "Baseband version",
    "ja": "ベースバンドバージョン"
  },
  "退出中…": {
    "en": "Signing out…",
    "ja": "ログアウト中…"
  },
  "退出登录": {
    "en": "Sign out",
    "ja": "ログアウト"
  },
  "暂无数据": {
    "en": "No data",
    "ja": "データなし"
  },
  "原始值，单位尚未验证": {
    "en": "Raw value; unit not verified",
    "ja": "未検証の単位を持つ生値"
  },
  "原始": {
    "en": "Raw",
    "ja": "生値"
  },
  "最近": {
    "en": "Recent",
    "ja": "最近"
  },
  "最近观测，非当前采样：原采样 {stamp} 毫秒，{age} 秒前，剩余 {left} 秒": {
    "en": "Recent observation, not current: sampled at {stamp} ms, {age}s ago, {left}s until expiry",
    "ja": "最近の観測（現在値ではありません）：{stamp} ミリ秒に取得、{age} 秒前、残り {left} 秒"
  },
  "导航": {
    "en": "Navigation",
    "ja": "ナビゲーション"
  },
  "关闭菜单": {
    "en": "Close menu",
    "ja": "メニューを閉じる"
  },
  "移动导航": {
    "en": "Mobile navigation",
    "ja": "モバイルナビゲーション"
  },
  "主导航": {
    "en": "Main navigation",
    "ja": "メインナビゲーション"
  },
  "查看": {
    "en": "View",
    "ja": "表示"
  },
  "下行和上行速率曲线": {
    "en": "Download and upload speed chart",
    "ja": "ダウンロード・アップロード速度のグラフ"
  },
  "RC 模式": {
    "en": "RC mode",
    "ja": "RC モード"
  },
  "EP 模式": {
    "en": "EP mode",
    "ja": "EP モード"
  },
  "USB 角色": {
    "en": "USB role",
    "ja": "USB の役割"
  },
  "USB 网络共享": {
    "en": "USB tethering",
    "ja": "USB テザリング"
  },
  "共享模式": {
    "en": "Tethering mode",
    "ja": "テザリングモード"
  },
  "已连接设备": {
    "en": "Connected devices",
    "ja": "接続中のデバイス"
  },
  "已连接 USB 设备": {
    "en": "Connected USB devices",
    "ja": "接続中の USB デバイス"
  },
  "未连接设备": {
    "en": "No devices connected",
    "ja": "接続デバイスなし"
  },
  "正在连接": {
    "en": "Connecting",
    "ja": "接続中"
  },
  "中断当前命令": {
    "en": "Interrupt command",
    "ja": "コマンドを中断"
  },
  "粘贴": {
    "en": "Paste",
    "ja": "ペースト"
  },
  "发送 Ctrl+X": {
    "en": "Send Ctrl+X",
    "ja": "Ctrl+X を送信"
  },
  "补全": {
    "en": "Complete",
    "ja": "補完"
  },
  "退出当前操作": {
    "en": "Exit current operation",
    "ja": "現在の操作を終了"
  },
  "发送 EOF": {
    "en": "Send EOF",
    "ja": "EOF を送信"
  },
  "刷新终端": {
    "en": "Refresh terminal",
    "ja": "ターミナルを再描画"
  },
  "上一条 / 向上": {
    "en": "Previous / Up",
    "ja": "前へ / 上へ"
  },
  "下一条 / 向下": {
    "en": "Next / Down",
    "ja": "次へ / 下へ"
  },
  "向左": {
    "en": "Left",
    "ja": "左へ"
  },
  "向右": {
    "en": "Right",
    "ja": "右へ"
  },
  "回车": {
    "en": "Enter",
    "ja": "Enter"
  },
  "[输出过快，已跳过较早的内容]": {
    "en": "[Output too fast; earlier content skipped]",
    "ja": "[出力が速すぎるため、古い内容を省略しました]"
  },
  "已连接": {
    "en": "Connected",
    "ja": "接続済み"
  },
  "会话已结束": {
    "en": "Session ended",
    "ja": "セッション終了"
  },
  "正在恢复连接": {
    "en": "Reconnecting",
    "ja": "再接続中"
  },
  "连接中断": {
    "en": "Disconnected",
    "ja": "接続が切断されました"
  },
  "输入未确认，请重连": {
    "en": "Input unconfirmed. Reconnect.",
    "ja": "入力を確認できません。再接続してください。"
  },
  "粘贴内容过长": {
    "en": "Pasted text is too long",
    "ja": "ペーストする内容が長すぎます"
  },
  "AT 通道等待响应": {
    "en": "Waiting for AT response",
    "ja": "AT 応答を待機中"
  },
  "无法连接": {
    "en": "Unable to connect",
    "ja": "接続できません"
  },
  "终端会话已满": {
    "en": "Terminal session limit reached",
    "ja": "ターミナルのセッション数が上限に達しました"
  },
  "终端服务不可用": {
    "en": "Terminal service unavailable",
    "ja": "ターミナルサービスを利用できません"
  },
  "终端输入": {
    "en": "Terminal input",
    "ja": "ターミナル入力"
  },
  "复制": {
    "en": "Copy",
    "ja": "コピー"
  },
  "清屏": {
    "en": "Clear",
    "ja": "画面を消去"
  },
  "重新连接": {
    "en": "Reconnect",
    "ja": "再接続"
  },
  "收起": {
    "en": "Collapse",
    "ja": "折りたたむ"
  },
  "展开": {
    "en": "Expand",
    "ja": "展開"
  },
  "终端快捷键": {
    "en": "Terminal shortcuts",
    "ja": "ターミナルショートカット"
  },
  "键盘": {
    "en": "Keyboard",
    "ja": "キーボード"
  },
  "粘贴内容": {
    "en": "Paste text",
    "ja": "テキストをペースト"
  },
  "复制内容": {
    "en": "Copy text",
    "ja": "テキストをコピー"
  },
  "取消": {
    "en": "Cancel",
    "ja": "キャンセル"
  },
  "发送到终端": {
    "en": "Send to terminal",
    "ja": "ターミナルに送信"
  },
  "SSID 名称": {
    "en": "SSID",
    "ja": "SSID 名"
  },
  "兼容网络": {"en": "Compatibility mode", "ja": "互換モード"},
  "兼容网络不支持当前加密方式。请重新选择加密方式，或关闭兼容网络。": {"en":"This security mode is unavailable in compatibility mode. Choose another security mode or turn off compatibility mode.","ja":"互換モードは現在の暗号化方式に対応していません。暗号化方式を変更するか、互換モードをオフにしてください。"},
  "兼容网络说明": {"en": "About compatibility mode", "ja": "互換モードについて"},
  "老旧设备或物联网设备无法连接时，请开启此开关。2.4 GHz 将停用 Wi-Fi 7，改用 802.11b/g/n，速率可能降低。": {"en": "Turn this on if older or IoT devices can’t connect. The 2.4 GHz network will switch from Wi-Fi 7 to 802.11b/g/n. Speeds may drop.", "ja": "古い機器や IoT 機器が接続できない場合にオンにしてください。2.4 GHz 帯で Wi-Fi 7 が無効になり、802.11b/g/n に切り替わるため、通信速度が低下することがあります。"},
  "无效的兼容网络设置": {"en": "Invalid compatibility mode setting", "ja": "互換モードの設定が無効です"},
  "当前射频模式不支持切换兼容网络": {"en": "The current radio mode does not support compatibility mode.", "ja": "現在の無線モードでは互換モードに切り替えられません。"},
  "请先将同一射频上的其他网络改为兼容的加密方式，并解除 MLO 联动。": {"en": "Use compatible security on the other networks on this radio and remove them from MLO first.", "ja": "先に同じ無線帯域の他のネットワークを対応する暗号化方式に変更し、MLO を解除してください。"},
  "如需将 2.4 GHz 加入多频合一或 MLO，请先关闭兼容网络。": {"en": "Turn off compatibility mode before adding 2.4 GHz to a unified network or MLO.", "ja": "2.4 GHz 帯をマルチバンド統合または MLO に追加するには、まず互換モードをオフにしてください。"},
  "SSID 广播": {
    "en": "SSID broadcast",
    "ja": "SSID のブロードキャスト"
  },
  "加密方式": {
    "en": "Security",
    "ja": "暗号化方式"
  },
  "Wi-Fi 密码": {
    "en": "Wi-Fi password",
    "ja": "Wi-Fi パスワード"
  },
  "已设置": { "en": "Password set", "ja": "設定済み" },
  "设备初始化": { "en": "Device setup", "ja": "初期設定" },
  "正在准备设备存储": { "en": "Preparing device storage", "ja": "デバイスストレージを準備中" },
  "设备存储尚未就绪，请稍后重试": { "en": "Device storage is not ready. Please try again shortly.", "ja": "デバイスストレージの準備ができていません。しばらくしてから再試行してください。" },
  "留空保留": {
    "en": "Leave blank to keep",
    "ja": "空欄で現在の値を保持"
  },
  "8–63 字节": {
    "en": "8–63 bytes",
    "ja": "8～63 バイト"
  },
  "AP 隔离": {
    "en": "AP isolation",
    "ja": "AP 分離"
  },
  "隐藏密码": {
    "en": "Hide password",
    "ja": "パスワードを隠す"
  },
  "显示密码": {
    "en": "Show password",
    "ja": "パスワードを表示"
  },
  "低（25%）": {
    "en": "Low (25%)",
    "ja": "低 (25%)"
  },
  "中（50%）": {
    "en": "Medium (50%)",
    "ja": "中 (50%)"
  },
  "高（75%）": {
    "en": "High (75%)",
    "ja": "高 (75%)"
  },
  "最大（100%）": {
    "en": "Maximum (100%)",
    "ja": "最大 (100%)"
  },
  "自动": {
    "en": "Auto",
    "ja": "自動"
  },
  "发射功率": {
    "en": "Transmit power",
    "ja": "送信電力"
  },
  "信道": {
    "en": "Channel",
    "ja": "チャンネル"
  },
  "暂时无法连接管理服务": {
    "en": "Cannot connect to the administration service",
    "ja": "管理サービスに接続できません"
  },
  "管理操作失败": {
    "en": "Administration action failed",
    "ja": "管理操作に失敗しました"
  },
  "请求超时，请刷新": {
    "en": "Request timed out. Refresh and try again.",
    "ja": "要求がタイムアウトしました。更新してください。"
  },
  "请输入 14 位数字": {
    "en": "Enter 14 digits",
    "ja": "14 桁の数字を入力してください"
  },
  "请输入有效的 12 位 MAC 地址": {
    "en": "Enter a valid 12-digit MAC address",
    "ja": "有効な 12 桁の MAC アドレスを入力してください"
  },
  "请输入 15 位数字": {
    "en": "Enter 15 digits",
    "ja": "15 桁の数字を入力してください"
  },
  "IMEI 校验不通过": {
    "en": "IMEI validation failed",
    "ja": "IMEI の検証に失敗しました"
  },
  "AT 指令最多 1021 字节。": {
    "en": "AT commands can contain up to 1021 bytes.",
    "ja": "AT コマンドは 1021 バイト以内で入力してください。"
  },
  "指令须以 AT 开头": {
    "en": "Commands must start with AT",
    "ja": "コマンドは AT で始めてください"
  },
  "正在执行": {
    "en": "Running",
    "ja": "実行中"
  },
  "执行结果未确认": {
    "en": "Result unconfirmed",
    "ja": "実行結果を確認できません"
  },
  "已取消": {
    "en": "Canceled",
    "ja": "キャンセル済み"
  },
  "执行失败": {
    "en": "Command failed",
    "ja": "実行失敗"
  },
  "响应过长，已截断显示。": {
    "en": "Response truncated because it is too long.",
    "ja": "応答が長すぎるため、表示を省略しました。"
  },
  "等待执行": {
    "en": "Queued",
    "ja": "実行待ち"
  },
  "连接中断或指令未完成，未重复发送。": {
    "en": "Connection lost or command incomplete. Not resent.",
    "ja": "接続が切断されたかコマンドが未完了です。再送信していません。"
  },
  "AT 服务暂时不可用。": {
    "en": "AT service is temporarily unavailable.",
    "ja": "AT サービスは一時的に利用できません。"
  },
  "取消中，等待响应": {
    "en": "Canceling; waiting for response",
    "ja": "キャンセル中、応答を待機しています"
  },
  "短信操作失败": {
    "en": "Message action failed",
    "ja": "SMS の操作に失敗しました"
  },
  "暂时无法连接短信服务": {
    "en": "Cannot connect to the messaging service",
    "ja": "SMS サービスに接続できません"
  },
  "页面加载失败": {
    "en": "Page could not be loaded",
    "ja": "ページを読み込めませんでした"
  },
  "请先应用或撤销 Wi-Fi 修改": {
    "en": "Apply or discard your Wi-Fi changes first",
    "ja": "先に Wi-Fi の変更を適用するか取り消してください"
  },
  "8–16 位字符": {
    "en": "8–16 characters",
    "ja": "8～16 文字"
  },
  "包含大写和小写英文字母": {
    "en": "Uppercase and lowercase letters",
    "ja": "英大文字と英小文字を含む"
  },
  "包含数字": {
    "en": "At least one number",
    "ja": "数字を含む"
  },
  "包含英文符号（如 !、@、#）": {
    "en": "A symbol such as !, @ or #",
    "ja": "半角記号（!、@、# など）を含む"
  },
  "数字": {
    "en": "Numbers",
    "ja": "数字"
  },
  "符号": {
    "en": "Symbols",
    "ja": "記号"
  },
  "连接暂时不可用": {
    "en": "Connection temporarily unavailable",
    "ja": "一時的に接続できません"
  },
  "升级操作失败": {
    "en": "Update failed",
    "ja": "更新に失敗しました"
  },
  "暂时无法连接设备": {
    "en": "Cannot connect to the device",
    "ja": "デバイスに接続できません"
  },
  "暂时无法连接 UPnP 服务": {
    "en": "Cannot connect to the UPnP service",
    "ja": "UPnP サービスに接続できません"
  },
  "UPnP 操作失败": {
    "en": "UPnP action failed",
    "ja": "UPnP の操作に失敗しました"
  },
  "认证失败": {
    "en": "Authentication failed",
    "ja": "認証に失敗しました"
  },
  "连接超时": {
    "en": "Connection timed out",
    "ja": "接続がタイムアウトしました"
  },
  "请先完成登录和密码设置": {
    "en": "Sign in and finish setting your password first",
    "ja": "先にログインとパスワード設定を完了してください"
  },
  "读取失败": {
    "en": "Could not read data",
    "ja": "読み取りに失敗しました"
  },
  "保存失败": {
    "en": "Could not save",
    "ja": "保存に失敗しました"
  },
  "切换失败": {
    "en": "Could not switch",
    "ja": "切り替えに失敗しました"
  },
  "未能确认，请重试": {
    "en": "Could not confirm. Try again.",
    "ja": "確認できませんでした。再試行してください。"
  },
  "状态已更新，请重试": {
    "en": "State changed. Try again.",
    "ja": "状態が更新されました。再試行してください。"
  },
  "请稍后重试": {
    "en": "Try again later",
    "ja": "しばらくしてから再試行してください"
  },
  "通话服务暂不可用": {
    "en": "Call service unavailable",
    "ja": "通話サービスを利用できません"
  },
  "操作结果待确认": {
    "en": "Awaiting confirmation",
    "ja": "操作結果の確認待ち"
  },
  "操作未确认，请检查通话状态": {
    "en": "Action unconfirmed. Check the call status.",
    "ja": "操作を確認できません。通話状態を確認してください。"
  },
  "正在呼叫": {
    "en": "Calling",
    "ja": "発信中"
  },
  "通话中": {
    "en": "In call",
    "ja": "通話中"
  },
  "已保持": {
    "en": "On hold",
    "ja": "保留中"
  },
  "正在挂断": {
    "en": "Ending call",
    "ja": "通話を終了中"
  },
  "通话进行中": {
    "en": "Call in progress",
    "ja": "通話進行中"
  },
  "已结束": {
    "en": "Ended",
    "ja": "終了"
  },
  "未接来电": {
    "en": "Missed call",
    "ja": "不在着信"
  },
  "呼叫失败": {
    "en": "Call failed",
    "ja": "発信失敗"
  },
  "通话状态待确认": {
    "en": "Call status unconfirmed",
    "ja": "通話状態の確認待ち"
  },
  "飞行模式": {
    "en": "Airplane mode",
    "ja": "機内モード"
  },
  "网络模式": {
    "en": "Network mode",
    "ja": "ネットワークモード"
  },
  "蜂窝数据网络": {
    "en": "Cellular data",
    "ja": "モバイルデータ通信"
  },
  "漫游蜂窝网络数据": {
    "en": "Data roaming",
    "ja": "データローミング"
  },
  "5G 载波聚合": {
    "en": "5G carrier aggregation",
    "ja": "5G キャリアアグリゲーション"
  },
  "4G 载波聚合": {
    "en": "4G carrier aggregation",
    "ja": "4G キャリアアグリゲーション"
  },
  "天线选择": {"en": "Antenna selection", "ja": "アンテナ選択"},
  "自动模式": {"en": "Automatic", "ja": "自動モード"},
  "内置天线": {"en": "Internal antenna", "ja": "内蔵アンテナ"},
  "外置天线": {"en": "External antenna", "ja": "外部アンテナ"},
  "当前使用{route}": {"en": "Using {route}", "ja": "現在は{route}を使用中です"},
  "智能天线": {"en": "Smart antenna", "ja": "スマートアンテナ"},
  "前定向": {"en": "Front", "ja": "前方"},
  "后定向": {"en": "Rear", "ja": "後方"},
  "前后组合": {"en": "Front and rear", "ja": "前方と後方"},
  "当前方向为{route}": {"en": "Using {route}", "ja": "使用中の方向は{route}です"},
  "正在切换天线": {"en": "Switching antennas", "ja": "アンテナを切り替えています"},
  "已接入外置天线，内置天线暂不可选": {"en": "Disconnect the external antenna to select an internal antenna.", "ja": "外部アンテナを外すと内蔵アンテナを選択できます。"},
  "正在检测天线": {"en": "Detecting antennas", "ja": "アンテナを検出しています"},
  "未能确认天线方向": {"en": "Could not verify the antenna direction.", "ja": "アンテナの方向を確認できませんでした。"},
  "天线控制暂不可用": {"en": "Antenna control is unavailable.", "ja": "アンテナを操作できません。"},
  "天线切换失败": {"en": "Could not switch antennas.", "ja": "アンテナを切り替えられませんでした。"},
  "自动切换失败，已暂停重试": {"en": "Automatic switching failed. Retries paused.", "ja": "自動切替に失敗し、再試行を一時停止しました。"},
  "SRS 天线轮发": {
    "en": "SRS antenna switching",
    "ja": "SRS アンテナ切り替え"
  },
  "应用失败": {
    "en": "Could not apply",
    "ja": "適用に失敗しました"
  },
  "状态已变更": {
    "en": "State changed",
    "ja": "状態が変更されました"
  },
  "连接中断，正在确认结果": {
    "en": "Disconnected; checking the result",
    "ja": "接続が切断されたため、結果を確認しています"
  },
  "USB 配置未生效": {
    "en": "USB settings did not take effect",
    "ja": "USB 設定が反映されていません"
  },
  "暂时无法连接无线配置服务": {
    "en": "Cannot connect to the Wi-Fi settings service",
    "ja": "Wi-Fi 設定サービスに接続できません"
  },
  "无线配置失败": {
    "en": "Wi-Fi configuration failed",
    "ja": "Wi-Fi の設定に失敗しました"
  },
  "读取超时": {
    "en": "Read timed out",
    "ja": "読み取りがタイムアウトしました"
  },
  "正在应用": {
    "en": "Applying",
    "ja": "適用中"
  },
  "配置已变更，请刷新": {
    "en": "Settings changed. Refresh to continue.",
    "ja": "設定が変更されました。更新してください。"
  },
  "仍在应用，请刷新": {
    "en": "Still applying. Refresh to check.",
    "ja": "適用中です。更新して確認してください。"
  },
  "实时": {
    "en": "Live",
    "ja": "リアルタイム"
  },
  "部分": {
    "en": "Partial",
    "ja": "一部"
  },
  "过期": {
    "en": "Expired",
    "ja": "期限切れ"
  },
  "无效": {
    "en": "Invalid",
    "ja": "無効"
  },
  "未上报": {
    "en": "Not reported",
    "ja": "未報告"
  },
  "等待数据": {
    "en": "Waiting for data",
    "ja": "データ待ち"
  },
  "频段": {
    "en": "Band",
    "ja": "バンド"
  },
  "下行带宽": {
    "en": "DL bandwidth",
    "ja": "下り帯域幅"
  },
  "上行带宽": {
    "en": "UL bandwidth",
    "ja": "上り帯域幅"
  },
  "下行 EARFCN": {
    "en": "DL EARFCN",
    "ja": "下り EARFCN"
  },
  "上行 EARFCN": {
    "en": "UL EARFCN",
    "ja": "上り EARFCN"
  },
  "路径损耗": {
    "en": "Path loss",
    "ja": "伝搬損失"
  },
  "秩指示": {
    "en": "Rank indicator",
    "ja": "ランク指標"
  },
  "服务小区 RSRP": {
    "en": "Serving RSRP",
    "ja": "サービングセル RSRP"
  },
  "服务小区 RSRQ": {
    "en": "Serving RSRQ",
    "ja": "サービングセル RSRQ"
  },
  "服务小区 SINR": {
    "en": "Serving SINR",
    "ja": "サービングセル SINR"
  },
  "服务小区 RSSI": {
    "en": "Serving RSSI",
    "ja": "サービングセル RSSI"
  },
  "连接状态": {
    "en": "Connection state",
    "ja": "接続状態"
  },
  "签约下行": {
    "en": "DL AMBR",
    "ja": "下り AMBR"
  },
  "签约上行": {
    "en": "UL AMBR",
    "ja": "上り AMBR"
  },
  "网络类型": {
    "en": "Network type",
    "ja": "ネットワーク種別"
  },
  "网络注册": {
    "en": "Registration",
    "ja": "ネットワーク登録"
  },
  "已注册": {
    "en": "Registered",
    "ja": "登録済み"
  },
  "未注册": {
    "en": "Not registered",
    "ja": "未登録"
  },
  "漫游": {
    "en": "Roaming",
    "ja": "ローミング"
  },
  "漫游中": {
    "en": "Roaming",
    "ja": "ローミング中"
  },
  "未漫游": {
    "en": "Not roaming",
    "ja": "ローミングなし"
  },
  "网络": {
    "en": "Network",
    "ja": "ネットワーク"
  },
  "下行 MIMO 层数": {
    "en": "DL MIMO layers",
    "ja": "下り MIMO レイヤー"
  },
  "上行 MIMO 层数": {
    "en": "UL MIMO layers",
    "ja": "上り MIMO レイヤー"
  },
  "下行调制": {
    "en": "DL modulation",
    "ja": "下り変調方式"
  },
  "上行调制": {
    "en": "UL modulation",
    "ja": "上り変調方式"
  },
  "下行 RB": {
    "en": "DL RBs",
    "ja": "下り RB"
  },
  "上行 RB": {
    "en": "UL RBs",
    "ja": "上り RB"
  },
  "下行 MCS": {
    "en": "DL MCS",
    "ja": "下り MCS"
  },
  "上行 MCS": {
    "en": "UL MCS",
    "ja": "上り MCS"
  },
  "PUCCH 发射功率": {
    "en": "PUCCH power",
    "ja": "PUCCH 送信電力"
  },
  "PUSCH 发射功率": {
    "en": "PUSCH power",
    "ja": "PUSCH 送信電力"
  },
  "下行传输模式": {
    "en": "DL transmission mode",
    "ja": "下り伝送モード"
  },
  "上行传输模式": {
    "en": "UL transmission mode",
    "ja": "上り伝送モード"
  },
  "下行吞吐量": {
    "en": "DL throughput",
    "ja": "下りスループット"
  },
  "上行吞吐量": {
    "en": "UL throughput",
    "ja": "上りスループット"
  },
  "下行 BWP 带宽": {
    "en": "DL BWP bandwidth",
    "ja": "下り BWP 帯域幅"
  },
  "上行 BWP 带宽": {
    "en": "UL BWP bandwidth",
    "ja": "上り BWP 帯域幅"
  },
  "上行 ARFCN": {
    "en": "UL ARFCN",
    "ja": "上り ARFCN"
  },
  "子载波间隔": {
    "en": "Subcarrier spacing",
    "ja": "サブキャリア間隔"
  },
  "载波状态": {
    "en": "Carrier state",
    "ja": "キャリア状態"
  },
  "上行启用": {
    "en": "Uplink enabled",
    "ja": "上り有効化"
  },
  "已激活": {
    "en": "Active",
    "ja": "アクティブ"
  },
  "未激活": {
    "en": "Inactive",
    "ja": "非アクティブ"
  },
  "开启": {
    "en": "On",
    "ja": "オン"
  },
  "主载波": {
    "en": "Primary carrier",
    "ja": "プライマリキャリア"
  },
  "已配置": {
    "en": "Configured",
    "ja": "設定済み"
  },
  "配置未知": {
    "en": "Configuration unknown",
    "ja": "設定不明"
  },
  "状态未知": {
    "en": "State unknown",
    "ja": "状態不明"
  },
  "已配置，当前未激活": {
    "en": "Configured, currently inactive",
    "ja": "設定済み、現在は非アクティブ"
  },
  "载波状态未上报": {
    "en": "Carrier state not reported",
    "ja": "キャリア状態が報告されていません"
  },
  "指标": {
    "en": "Metric",
    "ja": "指標"
  },
  "蜂窝上行": {
    "en": "Cellular uplink",
    "ja": "モバイル回線"
  },
  "以太网上行": {
    "en": "Ethernet uplink",
    "ja": "有線回線"
  },
  "未连接": {
    "en": "Disconnected",
    "ja": "未接続"
  },
  "路由器密码": {
    "en": "Router password",
    "ja": "ルーターのパスワード"
  },
  "SSH 访问": {
    "en": "SSH access",
    "ja": "SSH アクセス"
  },
  "SSH 公钥": {
    "en": "SSH public keys",
    "ja": "SSH 公開鍵"
  },
  "全部接口": {
    "en": "All interfaces",
    "ja": "すべてのインターフェース"
  },
  "（未找到）": {
    "en": " (not found)",
    "ja": "（見つかりません）"
  },
  "新密码须为 8–16 位，包含大小写英文字母、数字和符号": {
    "en": "Use 8–16 characters with uppercase and lowercase letters, numbers and symbols",
    "ja": "新しいパスワードは 8～16 文字で、英大文字・英小文字・数字・記号を含めてください"
  },
  "两次输入的密码不一致": {
    "en": "Passwords do not match",
    "ja": "パスワードが一致しません"
  },
  "SSH 端口须为 1–65535 的整数": {
    "en": "SSH port must be an integer from 1 to 65535",
    "ja": "SSH ポートは 1～65535 の整数で指定してください"
  },
  "一次最多选择 16 个公钥文件": {
    "en": "Select up to 16 public key files at a time",
    "ja": "一度に選択できる公開鍵ファイルは 16 個までです"
  },
  "请选择 .pub 公钥文件": {
    "en": "Choose .pub public key files",
    "ja": ".pub 公開鍵ファイルを選択してください"
  },
  "公钥文件过大": {
    "en": "Public key file is too large",
    "ja": "公開鍵ファイルが大きすぎます"
  },
  "仅支持公钥（.pub）": {
    "en": "Only public keys (.pub) are supported",
    "ja": "公開鍵（.pub）のみ対応しています"
  },
  "公钥内容过大": {
    "en": "Public key content is too large",
    "ja": "公開鍵の内容が大きすぎます"
  },
  "刷新": {
    "en": "Refresh",
    "ja": "更新"
  },
  "放弃未保存的修改？": {
    "en": "Discard unsaved changes?",
    "ja": "未保存の変更を破棄しますか？"
  },
  "保留修改": {
    "en": "Keep changes",
    "ja": "変更を保持"
  },
  "重新读取": {
    "en": "Reload",
    "ja": "再読み込み"
  },
  "正在读取管理设置…": {
    "en": "Loading administration settings…",
    "ja": "管理設定を読み込み中…"
  },
  "管理设置": {
    "en": "Administration settings",
    "ja": "管理設定"
  },
  "root 密码已设置": {
    "en": "Root password set",
    "ja": "root パスワード設定済み"
  },
  "未设置 root 密码": {
    "en": "Root password not set",
    "ja": "root パスワード未設定"
  },
  "新密码": {
    "en": "New password",
    "ja": "新しいパスワード"
  },
  "确认密码": {
    "en": "Confirm password",
    "ja": "パスワードの確認"
  },
  "正在保存…": {
    "en": "Saving…",
    "ja": "保存中…"
  },
  "保存密码": {
    "en": "Save password",
    "ja": "パスワードを保存"
  },
  "设备未安装 Dropbear": {
    "en": "Dropbear is not installed",
    "ja": "Dropbear がインストールされていません"
  },
  "尚未配置 SSH 访问": {
    "en": "SSH access is not configured",
    "ja": "SSH アクセスが設定されていません"
  },
  "SSH 实例": {
    "en": "SSH instance",
    "ja": "SSH インスタンス"
  },
  "移除": {
    "en": "Remove",
    "ja": "削除"
  },
  "启用": {
    "en": "Enable",
    "ja": "有効化"
  },
  "监听接口": {
    "en": "Listen interface",
    "ja": "待ち受けインターフェース"
  },
  "SSH 端口": {
    "en": "SSH port",
    "ja": "SSH ポート"
  },
  "密码验证": {
    "en": "Password authentication",
    "ja": "パスワード認証"
  },
  "允许 root 用户凭密码登录": {
    "en": "Allow root password login",
    "ja": "root のパスワードログインを許可"
  },
  "网关端口": {
    "en": "Gateway ports",
    "ja": "ゲートウェイポート"
  },
  "添加实例": {
    "en": "Add instance",
    "ja": "インスタンスを追加"
  },
  "撤销修改": {
    "en": "Discard changes",
    "ja": "変更を取り消す"
  },
  "正在应用…": {
    "en": "Applying…",
    "ja": "適用中…"
  },
  "应用设置": {
    "en": "Apply settings",
    "ja": "設定を適用"
  },
  "暂无 SSH 公钥": {
    "en": "No SSH public keys",
    "ja": "SSH 公開鍵なし"
  },
  "已授权的 SSH 公钥": {
    "en": "Authorized SSH public keys",
    "ja": "認証済み SSH 公開鍵"
  },
  "未命名公钥": {
    "en": "Unnamed public key",
    "ja": "名前のない公開鍵"
  },
  "格式无效": {
    "en": "Invalid format",
    "ja": "形式が無効です"
  },
  "不支持此类型": {
    "en": "Unsupported type",
    "ja": "未対応の種類です"
  },
  "确认删除": {
    "en": "Confirm deletion",
    "ja": "削除を確定"
  },
  "删除": {
    "en": "Delete",
    "ja": "削除"
  },
  "添加 SSH 公钥": {
    "en": "Add SSH public key",
    "ja": "SSH 公開鍵を追加"
  },
  "选择公钥文件": {
    "en": "Choose public key files",
    "ja": "公開鍵ファイルを選択"
  },
  "选择文件": {
    "en": "Choose files",
    "ja": "ファイルを選択"
  },
  "添加公钥": {
    "en": "Add public key",
    "ja": "公開鍵を追加"
  },
  "复制失败，请重试": {
    "en": "Copy failed. Try again.",
    "ja": "コピーに失敗しました。再試行してください。"
  },
  "默认密码为设备 SN": {
    "en": "Default password: device SN",
    "ja": "初期パスワードはデバイスの SN"
  },
  "默认空密码": {
    "en": "Default password is blank",
    "ja": "初期パスワードは空欄"
  },
  "正在连接设备": {
    "en": "Connecting to device",
    "ja": "デバイスに接続中"
  },
  "连接暂时中断": {
    "en": "Connection temporarily lost",
    "ja": "接続が一時的に切断されました"
  },
  "初始化 · 1 / 3": {
    "en": "Setup · 1 / 3",
    "ja": "初期設定 · 1 / 3"
  },
  "设备激活": {
    "en": "Device activation",
    "ja": "デバイスの有効化"
  },
  "正在读取设备信息…": {
    "en": "Loading device information…",
    "ja": "デバイス情報を読み込み中…"
  },
  "本机机器码": {
    "en": "Device machine code",
    "ja": "このデバイスのマシンコード"
  },
  "机器码已复制": {
    "en": "Machine code copied",
    "ja": "マシンコードをコピーしました"
  },
  "复制完整机器码": {
    "en": "Copy full machine code",
    "ja": "マシンコード全体をコピー"
  },
  "已复制": {
    "en": "Copied",
    "ja": "コピー済み"
  },
  "申请解锁码": {
    "en": "Request unlock code",
    "ja": "解除コードを申請"
  },
  "解锁码": {
    "en": "Unlock code",
    "ja": "解除コード"
  },
  "A1. 开头，共 89 位": {
    "en": "89 characters, starting with A1.",
    "ja": "A1. で始まる 89 文字"
  },
  "正在激活…": {
    "en": "Activating…",
    "ja": "有効化中…"
  },
  "激活并继续": {
    "en": "Activate and continue",
    "ja": "有効化して続ける"
  },
  "初始化 · 2 / 3": {
    "en": "Setup · 2 / 3",
    "ja": "初期設定 · 2 / 3"
  },
  "设备信息": {
    "en": "Device information",
    "ja": "デバイス情報"
  },
  "14 位数字": {
    "en": "14 digits",
    "ja": "14 桁の数字"
  },
  "12 位字母和数字": {
    "en": "12 letters and digits",
    "ja": "12 桁の英数字"
  },
  "15 位数字": {
    "en": "15 digits",
    "ja": "15 桁の数字"
  },
  "确认并继续": {
    "en": "Confirm and continue",
    "ja": "確認して続ける"
  },
  "初始化 · 3 / 3": {
    "en": "Setup · 3 / 3",
    "ja": "初期設定 · 3 / 3"
  },
  "首次登录": {
    "en": "First sign-in",
    "ja": "初回ログイン"
  },
  "设置新密码": {
    "en": "Set a new password",
    "ja": "新しいパスワードを設定"
  },
  "登录": {
    "en": "Sign in",
    "ja": "ログイン"
  },
  "用户名": {
    "en": "Username",
    "ja": "ユーザー名"
  },
  "root 密码": {
    "en": "Root password",
    "ja": "root パスワード"
  },
  "请输入密码": {
    "en": "Enter password",
    "ja": "パスワードを入力"
  },
  "新密码要求": {
    "en": "New password requirements",
    "ja": "新しいパスワードの条件"
  },
  "已满足：": {
    "en": "Met: ",
    "ja": "条件達成："
  },
  "需满足：": {
    "en": "Required: ",
    "ja": "必要条件："
  },
  "再次输入新密码": {
    "en": "Re-enter new password",
    "ja": "新しいパスワードを再入力"
  },
  "正在验证…": {
    "en": "Verifying…",
    "ja": "確認中…"
  },
  "保存并登录": {
    "en": "Save and sign in",
    "ja": "保存してログイン"
  },
  "返回登录": {
    "en": "Back to sign-in",
    "ja": "ログインに戻る"
  },
  "风扇循环顺序": {
    "en": "Fan cycle order",
    "ja": "ファンの切り替え順序"
  },
  "循环": {
    "en": "Repeat",
    "ja": "繰り返し"
  },
  "暂时无法读取设备信息": {
    "en": "Cannot read device information",
    "ja": "デバイス情報を読み取れません"
  },
  "此机型的辅助按钮模板待适配": {
    "en": "Auxiliary button support is not available for this model",
    "ja": "この機種の補助ボタンには未対応です"
  },
  "正在连接通话服务…": {
    "en": "Connecting to call service…",
    "ja": "通話サービスに接続中…"
  },
  "通话接口不可用": {
    "en": "Call interface unavailable",
    "ja": "通話インターフェースを利用できません"
  },
  "通话记录不可用": {
    "en": "Call history unavailable",
    "ja": "通話履歴を利用できません"
  },
  "电话号码": {
    "en": "Phone number",
    "ja": "電話番号"
  },
  "输入电话号码": {
    "en": "Enter phone number",
    "ja": "電話番号を入力"
  },
  "呼叫": {
    "en": "Call",
    "ja": "発信"
  },
  "挂断": {
    "en": "End call",
    "ja": "通話を終了"
  },
  "通话按键": {
    "en": "Call keypad",
    "ja": "通話キーパッド"
  },
  "通话记录": {
    "en": "Call history",
    "ja": "通話履歴"
  },
  "暂无通话记录": {
    "en": "No call history",
    "ja": "通話履歴なし"
  },
  "填写此号码": {
    "en": "Use this number",
    "ja": "この番号を入力"
  },
  "暂不可用": {
    "en": "Unavailable",
    "ja": "現在利用できません"
  },
  "防火墙状态": {
    "en": "Firewall status",
    "ja": "ファイアウォールの状態"
  },
  "运行状态": {
    "en": "Status",
    "ja": "稼働状態"
  },
  "默认策略": {
    "en": "Default policy",
    "ja": "既定のポリシー"
  },
  "活动连接": {
    "en": "Active connections",
    "ja": "アクティブな接続"
  },
  "访问策略": {
    "en": "Access policies",
    "ja": "アクセス方針"
  },
  "管理规则": {
    "en": "Manage rules",
    "ja": "ルールを管理"
  },
  "频段锁定": {
    "en": "Band locking",
    "ja": "バンドロック"
  },
  "解除": {
    "en": "Unlock ",
    "ja": "解除"
  },
  "解除锁定": {
    "en": "Unlock",
    "ja": "ロック解除"
  },
  "配置存储不可用": {
    "en": "Configuration storage unavailable",
    "ja": "設定ストレージを利用できません"
  },
  "正在读取短信…": {
    "en": "Loading messages…",
    "ja": "SMS を読み込み中…"
  },
  "未检测到 SIM 卡": {
    "en": "No SIM detected",
    "ja": "SIM カードが検出されません"
  },
  "短信接口不可用": {
    "en": "Messaging interface unavailable",
    "ja": "SMS インターフェースを利用できません"
  },
  "短信服务暂不可用": {
    "en": "Messaging service unavailable",
    "ja": "SMS サービスを利用できません"
  },
  "短信存储不可用": {
    "en": "Message storage unavailable",
    "ja": "SMS ストレージを利用できません"
  },
  "等待发送": {
    "en": "Queued",
    "ja": "送信待ち"
  },
  "正在发送": {
    "en": "Sending",
    "ja": "送信中"
  },
  "已发送": {
    "en": "Sent",
    "ja": "送信済み"
  },
  "发送失败": {
    "en": "Send failed",
    "ja": "送信失敗"
  },
  "发送结果待确认": {
    "en": "Send status unconfirmed",
    "ja": "送信結果の確認待ち"
  },
  "SIM 卡已更换，提交已取消": {
    "en": "SIM changed; submission canceled",
    "ja": "SIM が変更されたため、送信を取り消しました"
  },
  "删除失败": {
    "en": "Deletion failed",
    "ja": "削除失敗"
  },
  "会话列表": {
    "en": "Conversations",
    "ja": "会話一覧"
  },
  "新建短信": {
    "en": "New message",
    "ja": "新規 SMS"
  },
  "搜索": {
    "en": "Search",
    "ja": "検索"
  },
  "搜索会话": {
    "en": "Search conversations",
    "ja": "会話を検索"
  },
  "正在读取…": {
    "en": "Loading…",
    "ja": "読み込み中…"
  },
  "没有匹配的会话": {
    "en": "No matching conversations",
    "ja": "一致する会話がありません"
  },
  "暂无短信": {
    "en": "No messages",
    "ja": "SMS なし"
  },
  "条未读": {
    "en": "unread",
    "ja": "件の未読"
  },
  "发送失败 ·": {
    "en": "Send failed ·",
    "ja": "送信失敗 ·"
  },
  "存储": {
    "en": "Storage",
    "ja": "ストレージ"
  },
  "正在删除…": {
    "en": "Deleting…",
    "ja": "削除中…"
  },
  "选择一个会话": {
    "en": "Select a conversation",
    "ja": "会話を選択"
  },
  "返回会话列表": {
    "en": "Back to conversations",
    "ja": "会話一覧に戻る"
  },
  "收件人": {
    "en": "Recipient",
    "ja": "宛先"
  },
  "手机号码": {
    "en": "Phone number",
    "ja": "電話番号"
  },
  "收件人号码": {
    "en": "Recipient number",
    "ja": "宛先の番号"
  },
  "会话操作": {
    "en": "Conversation actions",
    "ja": "会話の操作"
  },
  "短信记录": {
    "en": "Message history",
    "ja": "SMS 履歴"
  },
  "更早的短信": {
    "en": "Earlier messages",
    "ja": "以前の SMS"
  },
  "重新发送这条短信": {
    "en": "Resend this message",
    "ja": "この SMS を再送信"
  },
  "点击立即重发": {
    "en": "Tap to resend",
    "ja": "タップして再送信"
  },
  "正在重试": {
    "en": "Retrying",
    "ja": "再試行中"
  },
  "正在接收剩余内容…": {
    "en": "Receiving the rest of the message…",
    "ja": "残りの内容を受信中…"
  },
  "短信内容": {
    "en": "Message",
    "ja": "メッセージ"
  },
  "发送短信": {
    "en": "Send message",
    "ja": "SMS を送信"
  },
  "确认中…": {
    "en": "Confirming…",
    "ja": "確認中…"
  },
  "暂时无法发送": {
    "en": "Sending unavailable",
    "ja": "送信できません"
  },
  "短信内容超出单条长度": {
    "en": "Message exceeds the single-message limit",
    "ja": "SMS 1 通の文字数制限を超えています"
  },
  "含不支持的字符": {
    "en": "Contains unsupported characters",
    "ja": "未対応の文字が含まれています"
  },
  "重试连接": {
    "en": "Retry connection",
    "ja": "接続を再試行"
  },
  "关闭提示": {
    "en": "Dismiss notice",
    "ja": "通知を閉じる"
  },
  "删除会话": {
    "en": "Delete conversation",
    "ja": "会話を削除"
  },
  "删除会话？": {
    "en": "Delete conversation?",
    "ja": "会話を削除しますか？"
  },
  "条短信": {
    "en": "messages",
    "ja": "件の SMS"
  },
  "邻区报告": {
    "en": "Neighbor cells",
    "ja": "隣接セル"
  },
  "接收路径": {
    "en": "Receive paths",
    "ja": "受信パス"
  },
  "信号与频段": {
    "en": "Signal and bands",
    "ja": "信号と周波数帯"
  },
  "仅 4G": {
    "en": "4G only",
    "ja": "4G のみ"
  },
  "仅 5G": {
    "en": "5G only",
    "ja": "5G のみ"
  },
  "CPU 占用率": {
    "en": "CPU usage",
    "ja": "CPU 使用率"
  },
  "内存使用率": {
    "en": "Memory usage",
    "ja": "メモリ使用率"
  },
  "芯片温度": {
    "en": "Chip temperature",
    "ja": "チップ温度"
  },
  "天": {
    "en": "d",
    "ja": "日"
  },
  "小时": {
    "en": "h",
    "ja": "時間"
  },
  "分钟": {
    "en": "min",
    "ja": "分"
  },
  "设备资源": {
    "en": "Device resources",
    "ja": "デバイスリソース"
  },
  "运行时间": {
    "en": "Uptime",
    "ja": "稼働時間"
  },
  "载波聚合已激活": {
    "en": "Carrier aggregation active",
    "ja": "キャリアアグリゲーション有効"
  },
  "载波聚合已配置": {
    "en": "Carrier aggregation configured",
    "ja": "キャリアアグリゲーション設定済み"
  },
  "网络速率": {
    "en": "Network speed",
    "ja": "通信速度"
  },
  "下行": {
    "en": "Download",
    "ja": "下り"
  },
  "上行": {
    "en": "Upload",
    "ja": "上り"
  },
  "常规设置": {
    "en": "General",
    "ja": "一般設定"
  },
  "高级设置": {
    "en": "Advanced",
    "ja": "詳細設定"
  },
  "访问规则": {
    "en": "Access rules",
    "ja": "アクセスルール"
  },
  "自动检测": {
    "en": "Auto-detect",
    "ja": "自動検出"
  },
  "启动服务": {
    "en": "Enable service",
    "ja": "サービスを有効化"
  },
  "安全模式": {
    "en": "Secure mode",
    "ja": "セキュアモード"
  },
  "IGDv1 模式": {
    "en": "IGDv1 mode",
    "ja": "IGDv1 モード"
  },
  "详细日志": {
    "en": "Verbose logging",
    "ja": "詳細ログ"
  },
  "下行速率（KByte/s）": {
    "en": "Download rate (KByte/s)",
    "ja": "下り速度（KByte/s）"
  },
  "不指定": {
    "en": "Not specified",
    "ja": "指定なし"
  },
  "上行速率（KByte/s）": {
    "en": "Upload rate (KByte/s)",
    "ja": "上り速度（KByte/s）"
  },
  "服务端口": {
    "en": "Service port",
    "ja": "サービスポート"
  },
  "自动生成": {
    "en": "Auto-generated",
    "ja": "自動生成"
  },
  "序列号": {
    "en": "Serial number",
    "ja": "シリアル番号"
  },
  "服务默认值": {
    "en": "Service default",
    "ja": "サービスの既定値"
  },
  "型号": {
    "en": "Model",
    "ja": "モデル"
  },
  "广播间隔（秒）": {
    "en": "Advertisement interval (s)",
    "ja": "通知間隔（秒）"
  },
  "闲置映射清理阈值（包）": {
    "en": "Idle mapping threshold (packets)",
    "ja": "未使用マッピングの削除基準（パケット）"
  },
  "闲置映射清理间隔（秒）": {
    "en": "Idle mapping cleanup interval (s)",
    "ja": "未使用マッピングの確認間隔（秒）"
  },
  "展示地址": {
    "en": "Presentation URL",
    "ja": "管理ページ URL"
  },
  "租约文件": {
    "en": "Lease file",
    "ja": "リースファイル"
  },
  "待确认": {
    "en": "Pending confirmation",
    "ja": "確認待ち"
  },
  "未支持": {
    "en": "Unsupported",
    "ja": "未対応"
  },
  "未安装": {
    "en": "Not installed",
    "ja": "未インストール"
  },
  "运行中": {
    "en": "Running",
    "ja": "稼働中"
  },
  "已关闭": {
    "en": "Off",
    "ja": "オフ"
  },
  "已停止": {
    "en": "Stopped",
    "ja": "停止中"
  },
  "刷新失败": {
    "en": "Refresh failed",
    "ja": "更新できませんでした"
  },
  "设置正在应用，离开页面？": {
    "en": "Settings are being applied. Leave this page?",
    "ja": "設定を適用中です。このページを離れますか？"
  },
  "服务状态": {
    "en": "Service status",
    "ja": "サービスの状態"
  },
  "活动映射": {
    "en": "Active mappings",
    "ja": "有効なマッピング"
  },
  "条": {
    "en": "entries",
    "ja": "件"
  },
  "协议 / 外部端口": {
    "en": "Protocol / external port",
    "ja": "プロトコル / 外部ポート"
  },
  "客户端 / 端口": {
    "en": "Client / port",
    "ja": "クライアント / ポート"
  },
  "描述": {
    "en": "Description",
    "ja": "説明"
  },
  "删除映射": {
    "en": "Delete mapping",
    "ja": "マッピングを削除"
  },
  "暂无活动映射": {
    "en": "No active mappings",
    "ja": "有効なマッピングはありません"
  },
  "MiniUPnP 设置": {
    "en": "MiniUPnP settings",
    "ja": "MiniUPnP 設定"
  },
  "自定义配置：": {
    "en": "Custom configuration:",
    "ja": "カスタム設定："
  },
  "使用系统运行时间": {
    "en": "Use system uptime",
    "ja": "システム稼働時間を使用"
  },
  "禁用 IPv6": {
    "en": "Disable IPv6",
    "ja": "IPv6 を無効化"
  },
  "外部 IPv4 接口": {
    "en": "External IPv4 interface",
    "ja": "外部 IPv4 インターフェース"
  },
  "外部 IPv6 接口": {
    "en": "External IPv6 interface",
    "ja": "外部 IPv6 インターフェース"
  },
  "外部防火墙区域": {
    "en": "External firewall zone",
    "ja": "外部ファイアウォールゾーン"
  },
  "内部接口": {
    "en": "Internal interfaces",
    "ja": "内部インターフェース"
  },
  "外部 IPv4 地址": {
    "en": "External IPv4 address",
    "ja": "外部 IPv4 アドレス"
  },
  "使用 STUN": {
    "en": "Use STUN",
    "ja": "STUN を使用"
  },
  "STUN 服务器": {
    "en": "STUN server",
    "ja": "STUN サーバー"
  },
  "STUN 端口": {
    "en": "STUN port",
    "ja": "STUN ポート"
  },
  "添加规则": {
    "en": "Add rule",
    "ja": "ルールを追加"
  },
  "暂无访问规则": {
    "en": "No access rules",
    "ja": "アクセスルールはありません"
  },
  "规则": {
    "en": "Rule",
    "ja": "ルール"
  },
  "上移规则": {
    "en": "Move rule up",
    "ja": "ルールを上へ移動"
  },
  "上移": {
    "en": "Move up",
    "ja": "上へ移動"
  },
  "下移规则": {
    "en": "Move rule down",
    "ja": "ルールを下へ移動"
  },
  "下移": {
    "en": "Move down",
    "ja": "下へ移動"
  },
  "移除规则": {
    "en": "Remove rule",
    "ja": "ルールを削除"
  },
  "名称": {
    "en": "Name",
    "ja": "名前"
  },
  "外部端口": {
    "en": "External port",
    "ja": "外部ポート"
  },
  "内部地址": {
    "en": "Internal address",
    "ja": "内部アドレス"
  },
  "内部端口": {
    "en": "Internal port",
    "ja": "内部ポート"
  },
  "动作": {
    "en": "Action",
    "ja": "動作"
  },
  "允许": {
    "en": "Allow",
    "ja": "許可"
  },
  "拒绝": {
    "en": "Deny",
    "ja": "拒否"
  },
  "规则动作": {
    "en": "Rule action",
    "ja": "ルールの動作"
  },
  "撤销更改": {
    "en": "Discard changes",
    "ja": "変更を破棄"
  },
  "保存并应用": {
    "en": "Save and apply",
    "ja": "保存して適用"
  },
  "流量用量": {
    "en": "Data usage",
    "ja": "データ使用量"
  },
  "本期已用": {
    "en": "Used this period",
    "ja": "今期の使用量"
  },
  "流量配额": {
    "en": "Data allowance",
    "ja": "データ上限"
  },
  "剩余流量": {
    "en": "Data remaining",
    "ja": "データ残量"
  },
  "配额与阈值": {
    "en": "Allowance and thresholds",
    "ja": "データ上限としきい値"
  },
  "暂无流量数据": {
    "en": "No usage data",
    "ja": "使用量データはありません"
  },
  "配置配额": {
    "en": "Set allowance",
    "ja": "データ上限を設定"
  },
  "连接中断，请重试": {
    "en": "Connection lost. Try again.",
    "ja": "接続が切れました。再試行してください。"
  },
  "升级处理失败": {
    "en": "Update failed",
    "ja": "アップデートに失敗しました"
  },
  "请选择一个系统升级文件": {
    "en": "Choose a system update file.",
    "ja": "システムアップデートファイルを選択してください。"
  },
  "固件文件无效": {
    "en": "Invalid firmware file",
    "ja": "無効なファームウェアファイルです"
  },
  "暂存空间不足，请选择较小的升级文件": {
    "en": "Not enough temporary storage. Choose a smaller update file.",
    "ja": "一時保存領域が不足しています。より小さいアップデートファイルを選択してください。"
  },
  "系统升级文件": {
    "en": "System update file",
    "ja": "システムアップデートファイル"
  },
  "松开以上传固件": {
    "en": "Drop to upload firmware",
    "ja": "ドロップしてファームウェアをアップロード"
  },
  "拖拽固件到此处，或点击选择": {
    "en": "Drop firmware here or click to choose",
    "ja": "ファームウェアをドロップするか、クリックして選択"
  },
  "正在上传": {
    "en": "Uploading",
    "ja": "アップロード中"
  },
  "上传已中断，请移除后重试": {
    "en": "Upload interrupted. Remove the file and try again.",
    "ja": "アップロードが中断されました。ファイルを削除して再試行してください。"
  },
  "固件上传进度": {
    "en": "Firmware upload progress",
    "ja": "ファームウェアのアップロード状況"
  },
  "正在校验固件…": {
    "en": "Verifying firmware…",
    "ja": "ファームウェアを検証中…"
  },
  "固件已就绪": {
    "en": "Firmware ready",
    "ja": "ファームウェアの準備完了"
  },
  "立即升级": {
    "en": "Update now",
    "ja": "今すぐアップデート"
  },
  "正在重新连接": {
    "en": "Reconnecting",
    "ja": "再接続中"
  },
  "正在升级": {
    "en": "Updating",
    "ja": "アップデート中"
  },
  "正在准备升级": {
    "en": "Preparing update",
    "ja": "アップデートを準備中"
  },
  "预计剩余": {
    "en": "Estimated time remaining",
    "ja": "推定残り時間"
  },
  "秒": {
    "en": "s",
    "ja": "秒"
  },
  "预计需要": {
    "en": "Estimated duration",
    "ja": "推定所要時間"
  },
  "打开首页": {
    "en": "Open overview",
    "ja": "概要を開く"
  },
  "立即升级？": {
    "en": "Update now?",
    "ja": "今すぐアップデートしますか？"
  },
  "秒，请勿断电。倒计时结束后将自动连接并打开首页。": {
    "en": "s. Keep the power connected. The overview will open after reconnection.",
    "ja": "秒。電源を切らないでください。再接続後に概要ページが開きます。"
  },
  "稍后": {
    "en": "Later",
    "ja": "後で"
  },
  "此机型暂不支持 USB 接口配置": {
    "en": "USB configuration is unavailable on this model.",
    "ja": "このモデルでは USB 設定を利用できません。"
  },
  "未检测到 Wi-Fi 接口": {
    "en": "No Wi-Fi interfaces detected",
    "ja": "Wi-Fi インターフェースが検出されませんでした"
  },
  "独立配置": {
    "en": "Separate bands",
    "ja": "個別設定"
  },
  "多频合一": {
    "en": "Unified bands",
    "ja": "周波数帯を統合"
  },
  "此设备没有该频段": {
    "en": "This band is unavailable on this device.",
    "ja": "このデバイスにはこの周波数帯がありません。"
  },
  "配置已变更，请撤销草稿": {
    "en": "Configuration changed. Discard the draft.",
    "ja": "設定が変更されました。下書きを破棄してください。"
  },
  "请先应用或撤销修改": {
    "en": "Apply or discard your changes first.",
    "ja": "先に変更を適用するか破棄してください。"
  },
  "正在读取无线配置…": {
    "en": "Loading Wi-Fi configuration…",
    "ja": "Wi-Fi 設定を読み込み中…"
  },
  "工作模式": {
    "en": "Operating mode",
    "ja": "動作モード"
  },
  "AP 接口": {
    "en": "AP interfaces",
    "ja": "AP インターフェース"
  },
  "统一网络": {
    "en": "Unified network",
    "ja": "統合ネットワーク"
  },
  "射频设置": {
    "en": "Radio settings",
    "ja": "無線設定"
  },
  "长按": {
    "en": "Long press",
    "ja": "長押し"
  },
  "双击": {
    "en": "Double press",
    "ja": "2 回押す"
  },
  "三击": {
    "en": "Triple press",
    "ja": "3 回押す"
  },
  "不执行操作": {
    "en": "No action",
    "ja": "何もしない"
  },
  "开/关 飞行模式": {
    "en": "Toggle airplane mode",
    "ja": "機内モードを切り替え"
  },
  "开/关 LED 指示灯": {
    "en": "Toggle LEDs",
    "ja": "LED を切り替え"
  },
  "开/关 2.4 GHz 射频": {
    "en": "Toggle 2.4 GHz radio",
    "ja": "2.4 GHz 無線を切り替え"
  },
  "开/关 5 GHz 射频": {
    "en": "Toggle 5 GHz radio",
    "ja": "5 GHz 無線を切り替え"
  },
  "开/关 6 GHz 射频": {
    "en": "Toggle 6 GHz radio",
    "ja": "6 GHz 無線を切り替え"
  },
  "关闭全部 Wi-Fi 射频": {
    "en": "Turn off all Wi-Fi radios",
    "ja": "すべての Wi-Fi 無線をオフ"
  },
  "开/关 多频合一": {
    "en": "Toggle unified bands",
    "ja": "周波数帯の統合を切り替え"
  },
  "风扇档位循环": {
    "en": "Cycle fan speed",
    "ja": "ファンの動作を切り替え"
  },
  "三档后恢复自动，低温时立即停转": {
    "en": "After High, Auto stops the fan immediately if cool.",
    "ja": "強の次は自動に戻り、低温時はすぐに停止します。"
  },
  "风扇切换失败": {
    "en": "Could not change the fan setting",
    "ja": "ファンの動作を切り替えられませんでした"
  },
  "风扇：自动 → 一档 → 二档 → 三档": {
    "en": "Fan: Auto → Low → Medium → High",
    "ja": "ファン：自動 → 弱 → 中 → 強"
  },
  "一档": {
    "en": "Low",
    "ja": "弱"
  },
  "二档": {
    "en": "Medium",
    "ja": "中"
  },
  "三档": {
    "en": "High",
    "ja": "強"
  },
  "该接口暂不支持配置": {
    "en": "Configuration is unavailable for this interface.",
    "ja": "このインターフェースは設定に対応していません。"
  },
  "无效请求": {
    "en": "Invalid request",
    "ja": "無効なリクエストです"
  },
  "无效的 Wi-Fi 开关": {
    "en": "Invalid Wi-Fi switch value",
    "ja": "Wi-Fi スイッチの値が無効です"
  },
  "无效的发射功率": {
    "en": "Invalid transmit power",
    "ja": "送信出力が無効です"
  },
  "信道已不可用，请刷新后重选": {
    "en": "Channel unavailable. Refresh and choose again.",
    "ja": "チャネルが利用できません。更新して選び直してください。"
  },
  "此频段或模式不支持所选加密方式": {
    "en": "This band or mode does not support the selected security type.",
    "ja": "この周波数帯またはモードは、選択した暗号化方式に対応していません。"
  },
  "请输入 SSID 名称": {
    "en": "Enter an SSID",
    "ja": "SSID を入力してください"
  },
  "SSID 包含无效字符": {
    "en": "The SSID contains invalid characters.",
    "ja": "SSID に無効な文字が含まれています"
  },
  "已超出 {count} 字节": {
    "en": "Bytes over the limit: {count}",
    "ja": "{count} バイト超過"
  },
  "{count} / 32 字节": {
    "en": "{count} / 32 bytes",
    "ja": "{count} / 32 バイト"
  },
  "SSID 必须为 1–32 字节，且不能含控制字符": {
    "en": "SSID must be 1–32 bytes without control characters.",
    "ja": "SSID は 1～32 バイトで、制御文字を含めることはできません。"
  },
  "无效的开关设置": {
    "en": "Invalid switch setting",
    "ja": "スイッチの設定が無効です"
  },
  "密码需为 8–63 字节；WPA2 也支持 64 位十六进制密钥": {
    "en": "Use an 8–63 byte password. WPA2 also accepts a 64-digit hexadecimal key.",
    "ja": "パスワードは 8～63 バイトで入力してください。WPA2 は 64 桁の 16 進数キーにも対応しています。"
  },
  "多频合一或 MLO 模式不允许单独开关频段": {
    "en": "Bands cannot be toggled separately in unified or MLO mode.",
    "ja": "統合モードまたは MLO モードでは、周波数帯を個別にオン・オフできません。"
  },
  "无线接口不存在": {
    "en": "Wi-Fi interface not found",
    "ja": "Wi-Fi インターフェースが見つかりません"
  },
  "请选择设备支持的国家或地区": {
    "en": "Choose a country or region supported by this device.",
    "ja": "デバイスが対応している国または地域を選択してください。"
  },
  "接口已不存在，请刷新": {
    "en": "Interface no longer exists. Refresh the page.",
    "ja": "インターフェースが存在しません。ページを更新してください。"
  },
  "网络正在联动，请使用统一配置页": {
    "en": "Bands are linked. Use the unified settings page.",
    "ja": "周波数帯が連携中です。統合設定ページを使用してください。"
  },
  "该 AP 属于 MLO 组，请先解除联动": {
    "en": "This AP belongs to an MLO group. Unlink it first.",
    "ja": "この AP は MLO グループに属しています。先に連携を解除してください。"
  },
  "缺少配置": {
    "en": "Configuration missing",
    "ja": "設定がありません"
  },
  "无效的工作模式": {
    "en": "Invalid operating mode",
    "ja": "動作モードが無効です"
  },
  "现有 MLO 组包含其他 AP，请先在原配置中解除这些成员": {
    "en": "The MLO group contains other APs. Unlink them in the original configuration first.",
    "ja": "MLO グループに他の AP が含まれています。先に元の設定でこれらのメンバーを解除してください。"
  },
  "至少需要两个实际存在的 0 号 AP 接口": {
    "en": "At least two existing primary AP interfaces (index 0) are required.",
    "ja": "実在する 0 番の AP インターフェースが 2 つ以上必要です。"
  },
  "当前无线驱动或射频模式不支持 MLO": {
    "en": "The current wireless driver or radio mode does not support MLO.",
    "ja": "現在の無線ドライバーまたは無線モードは MLO に対応していません。"
  },
  "联动模式不支持独立射频设置": {
    "en": "Separate radio settings are unavailable in linked mode.",
    "ja": "連携モードでは無線を個別に設定できません。"
  },
  "缺少统一网络设置": {
    "en": "Unified network settings missing",
    "ja": "統合ネットワークの設定がありません"
  },
  "此模式不支持所选加密方式": {
    "en": "This mode does not support the selected security type.",
    "ja": "このモードは選択した暗号化方式に対応していません。"
  },
  "联动模式仅支持 SSID、加密、密码和统一功率": {
    "en": "Linked mode supports only SSID, security, password and shared transmit power.",
    "ja": "連携モードでは SSID、暗号化、パスワード、共通の送信出力のみ設定できます。"
  },
  "缺少统一发射功率": {
    "en": "Shared transmit power missing",
    "ja": "共通の送信出力が指定されていません"
  },
  "MLO 配置名称冲突": {
    "en": "MLO configuration name conflict",
    "ja": "MLO 設定名が重複しています"
  },
  "Wi-Fi 配置名称冲突": {
    "en": "Wi-Fi configuration name conflict",
    "ja": "Wi-Fi 設定名が重複しています"
  },
  "未知配置操作": {
    "en": "Unknown configuration operation",
    "ja": "不明な設定操作です"
  },
  "没有可配置的无线接口": {
    "en": "No configurable Wi-Fi interfaces",
    "ja": "設定可能な Wi-Fi インターフェースがありません"
  },
  "配置路径不可写": {
    "en": "Configuration path is not writable",
    "ja": "設定先に書き込めません"
  },
  "无法保存配置": {
    "en": "Unable to save configuration",
    "ja": "設定を保存できません"
  },
  "无法启动配置工具": {
    "en": "Unable to start the configuration tool",
    "ja": "設定ツールを起動できません"
  },
  "无法校验配置": {
    "en": "Unable to validate configuration",
    "ja": "設定を検証できません"
  },
  "无法创建管理会话": {
    "en": "Unable to create an administration session",
    "ja": "管理セッションを作成できません"
  },
  "无法读取 root 密码状态": {
    "en": "Unable to read root password status",
    "ja": "root パスワードの状態を読み取れません"
  },
  "认证目录不可用": {
    "en": "Authentication directory unavailable",
    "ja": "認証ディレクトリが利用できません"
  },
  "无法创建认证目录": {
    "en": "Unable to create the authentication directory",
    "ja": "認証ディレクトリを作成できません"
  },
  "无法保护认证目录": {
    "en": "Unable to secure the authentication directory",
    "ja": "認証ディレクトリを保護できません"
  },
  "无法锁定认证状态": {
    "en": "Unable to lock authentication state",
    "ja": "認証状態をロックできません"
  },
  "其他认证操作正在进行，请稍后重试": {
    "en": "Another authentication operation is in progress. Try again later.",
    "ja": "別の認証操作が進行中です。しばらくしてから再試行してください。"
  },
  "登录已失效，请重新登录": {
    "en": "Session expired. Sign in again.",
    "ja": "セッションの有効期限が切れました。再度ログインしてください。"
  },
  "请先设置新的 root 密码": {
    "en": "Set a new root password first.",
    "ja": "先に新しい root パスワードを設定してください。"
  },
  "登录会话过多，请稍后重试": {
    "en": "Too many sign-in sessions. Try again later.",
    "ja": "ログインセッションが多すぎます。しばらくしてから再試行してください。"
  },
  "密码格式错误": {
    "en": "Invalid password format",
    "ja": "パスワードの形式が無効です"
  },
  "尝试次数过多，请一分钟后重试": {
    "en": "Too many attempts. Try again in one minute.",
    "ja": "試行回数が多すぎます。1 分後に再試行してください。"
  },
  "root 密码不正确": {
    "en": "Incorrect root password",
    "ja": "root パスワードが正しくありません"
  },
  "设备不支持初始化向导": {
    "en": "This device does not support the setup assistant.",
    "ja": "このデバイスは初期設定ウィザードに対応していません。"
  },
  "设备已初始化": {
    "en": "Device already initialized",
    "ja": "デバイスは初期設定済みです"
  },
  "请检查设备信息": {
    "en": "Check the device information.",
    "ja": "デバイス情報を確認してください。"
  },
  "设备信息保存失败，请重试": {
    "en": "Could not save device information. Try again.",
    "ja": "デバイス情報を保存できませんでした。再試行してください。"
  },
  "请先完成设备初始化": {
    "en": "Complete device setup first.",
    "ja": "先にデバイスの初期設定を完了してください。"
  },
  "新密码不能与当前密码相同": {
    "en": "The new password must differ from the current password.",
    "ja": "新しいパスワードは現在のパスワードと異なるものにしてください。"
  },
  "密码保存失败，请重试": {
    "en": "Could not save the password. Try again.",
    "ja": "パスワードを保存できませんでした。再試行してください。"
  },
  "设备不支持激活": {
    "en": "This device does not support activation.",
    "ja": "このデバイスはアクティベーションに対応していません。"
  },
  "当前无需激活": {
    "en": "Activation is not required.",
    "ja": "アクティベーションは不要です。"
  },
  "请使用设备地址访问管理页面": {
    "en": "Open the administration page using the device address.",
    "ja": "デバイスのアドレスから管理ページにアクセスしてください。"
  },
  "需要同源请求": {
    "en": "A same-origin request is required.",
    "ja": "同一オリジンからのリクエストが必要です。"
  },
  "密码不能包含空字符": {
    "en": "The password cannot contain null characters.",
    "ja": "パスワードにヌル文字を含めることはできません。"
  },
  "认证操作失败，请重试": {
    "en": "Authentication failed. Try again.",
    "ja": "認証に失敗しました。再試行してください。"
  },
  "新密码须为 8–16 位": {
    "en": "The new password must be 8–16 characters.",
    "ja": "新しいパスワードは 8～16 文字にしてください。"
  },
  "新密码须包含大写字母、小写字母、数字和符号": {
    "en": "Include uppercase and lowercase letters, numbers and symbols.",
    "ja": "大文字、小文字、数字、記号を含めてください。"
  },
  "请求无效": {
    "en": "Invalid request",
    "ja": "無効なリクエストです"
  },
  "未知操作": {
    "en": "Unknown operation",
    "ja": "不明な操作です"
  },
  "操作编号无效": {
    "en": "Invalid operation ID",
    "ja": "操作 ID が無効です"
  },
  "号码无效": {
    "en": "Invalid phone number",
    "ja": "電話番号が無効です"
  },
  "按键无效": {
    "en": "Invalid key",
    "ja": "無効なキーです"
  },
  "操作编号已被使用": {
    "en": "Operation ID already used",
    "ja": "操作 ID は使用済みです"
  },
  "正在处理，请稍后": {
    "en": "Processing. Please wait.",
    "ja": "処理中です。お待ちください。"
  },
  "通话操作记录已满": {
    "en": "Call operation log is full",
    "ja": "通話操作の記録がいっぱいです"
  },
  "请先结束当前通话": {
    "en": "End the current call first.",
    "ja": "先に現在の通話を終了してください。"
  },
  "当前没有通话": {
    "en": "No active call",
    "ja": "通話中ではありません"
  },
  "当前没有来电": {
    "en": "No incoming call",
    "ja": "着信はありません"
  },
  "通话尚未接通": {
    "en": "Call not yet connected",
    "ja": "まだ通話が接続されていません"
  },
  "通话记录已满": {
    "en": "Call history is full",
    "ja": "通話履歴がいっぱいです"
  },
  "记录保存失败，未提交操作": {
    "en": "Could not save the record. The operation was not submitted.",
    "ja": "記録を保存できませんでした。操作は送信されていません。"
  },
  "通话操作失败": {
    "en": "Call operation failed",
    "ja": "通話操作に失敗しました"
  },
  "请求格式错误": {
    "en": "Invalid request format",
    "ja": "リクエストの形式が無効です"
  },
  "无法保存升级状态": {
    "en": "Unable to save update status",
    "ja": "アップデートの状態を保存できません"
  },
  "暂存区不可用": {
    "en": "Temporary storage unavailable",
    "ja": "一時保存領域が利用できません"
  },
  "无法创建暂存区": {
    "en": "Unable to create temporary storage",
    "ja": "一時保存領域を作成できません"
  },
  "另一个升级操作正在进行，请稍后重试": {
    "en": "Another update is in progress. Try again later.",
    "ja": "別のアップデートが進行中です。しばらくしてから再試行してください。"
  },
  "无法创建上传任务": {
    "en": "Unable to create the upload task",
    "ja": "アップロード処理を作成できません"
  },
  "暂存固件已改变，请重新上传": {
    "en": "Staged firmware has changed. Upload it again.",
    "ja": "一時保存したファームウェアが変更されました。再度アップロードしてください。"
  },
  "无法启动升级任务": {
    "en": "Unable to start the update",
    "ja": "アップデートを開始できません"
  },
  "升级任务中断，请重新上传": {
    "en": "Update interrupted. Upload the firmware again.",
    "ja": "アップデートが中断されました。ファームウェアを再度アップロードしてください。"
  },
  "设备正在处理固件，请稍候": {
    "en": "The device is processing firmware. Please wait.",
    "ja": "デバイスがファームウェアを処理中です。お待ちください。"
  },
  "已有暂存固件，请先移除": {
    "en": "Firmware is already staged. Remove it first.",
    "ja": "ファームウェアが一時保存されています。先に削除してください。"
  },
  "文件名无效": {
    "en": "Invalid filename",
    "ja": "ファイル名が無効です"
  },
  "无法暂存固件": {
    "en": "Unable to stage firmware",
    "ja": "ファームウェアを一時保存できません"
  },
  "固件尚未上传完整": {
    "en": "Firmware upload is incomplete",
    "ja": "ファームウェアのアップロードが未完了です"
  },
  "请确认立即升级": {
    "en": "Confirm that you want to update now.",
    "ja": "今すぐアップデートすることを確認してください。"
  },
  "固件尚未通过校验": {
    "en": "Firmware has not passed validation",
    "ja": "ファームウェアの検証が完了していません"
  },
  "未知升级操作": {
    "en": "Unknown update operation",
    "ja": "不明なアップデート操作です"
  },
  "上传进度已改变，请重新上传": {
    "en": "Upload state has changed. Upload again.",
    "ja": "アップロードの状態が変更されました。再度アップロードしてください。"
  },
  "上传数据无效": {
    "en": "Invalid upload data",
    "ja": "アップロードデータが無効です"
  },
  "上传中断，请重新上传": {
    "en": "Upload interrupted. Upload again.",
    "ja": "アップロードが中断されました。再度アップロードしてください。"
  },
  "暂存固件不完整，请重新上传": {
    "en": "Staged firmware is incomplete. Upload again.",
    "ja": "一時保存したファームウェアが不完全です。再度アップロードしてください。"
  },
  "暂存空间不足，请重新上传": {
    "en": "Temporary storage is full. Upload again.",
    "ja": "一時保存領域が不足しています。再度アップロードしてください。"
  },
  "无法运行校验工具": {
    "en": "Unable to run the validation tool",
    "ja": "検証ツールを実行できません"
  },
  "固件完整性校验失败": {
    "en": "Firmware integrity check failed",
    "ja": "ファームウェアの整合性検証に失敗しました"
  },
  "固件文件无效或不完整": {
    "en": "Firmware file is invalid or incomplete",
    "ja": "ファームウェアファイルが無効または不完全です"
  },
  "固件内容无效": {
    "en": "Invalid firmware content",
    "ja": "ファームウェアの内容が無効です"
  },
  "固件内容过大": {
    "en": "Firmware content is too large",
    "ja": "ファームウェアの容量が大きすぎます"
  },
  "固件解包空间不足": {
    "en": "Not enough space to extract firmware",
    "ja": "ファームウェアの展開に必要な空き領域が不足しています"
  },
  "请选择完整的系统升级文件": {
    "en": "Choose a complete system update file.",
    "ja": "完全なシステムアップデートファイルを選択してください。"
  },
  "固件设备信息无效": {
    "en": "Invalid firmware device information",
    "ja": "ファームウェアのデバイス情報が無効です"
  },
  "固件与当前设备不匹配": {
    "en": "Firmware does not match this device",
    "ja": "ファームウェアがこのデバイスに適合していません"
  },
  "固件上传不完整": {
    "en": "Firmware upload incomplete",
    "ja": "ファームウェアのアップロードが不完全です"
  },
  "升级压缩包无效": {
    "en": "Invalid update archive",
    "ja": "アップデートアーカイブが無効です"
  },
  "请选择系统升级包": {
    "en": "Choose a system update package.",
    "ja": "システムアップデートパッケージを選択してください。"
  },
  "升级压缩包内容无效": {
    "en": "Invalid update archive contents",
    "ja": "アップデートアーカイブの内容が無効です"
  },
  "暂存空间不足": {
    "en": "Not enough temporary storage",
    "ja": "一時保存領域が不足しています"
  },
  "升级压缩包不完整": {
    "en": "Incomplete update archive",
    "ja": "アップデートアーカイブが不完全です"
  },
  "这份固件不支持 A/B 试启动，请选择支持自动回退的新版固件": {
    "en": "This firmware cannot run an A/B trial boot. Choose a newer image that supports automatic rollback.",
    "ja": "このファームウェアは A/B 試験起動に対応していません。自動ロールバックに対応した新しいファームウェアを選択してください。"
  },
  "新系统正在试启动，请等待启动确认后再升级": {
    "en": "The new system is starting up for verification. Wait for boot confirmation before updating again.",
    "ja": "新しいシステムの試験起動中です。起動の確認が完了してから再度更新してください。"
  },
  "备用系统尚未同步完成，请等待同步并检查备用槽状态": {
    "en": "The backup system is not fully synchronized. Wait for the copy to finish and check the backup slot.",
    "ja": "予備システムの同期が完了していません。同期の完了を待ち、予備スロットの状態を確認してください。"
  },
  "启动槽与根分区不一致，已停止升级。请检查设备的引导程序": {
    "en": "The boot slot and root partition do not match. The update has stopped. Check the device bootloader.",
    "ja": "起動スロットとルートパーティションが一致しないため、更新を停止しました。ブートローダーを確認してください。"
  },
  "基带升级尚未完成，请稍后再升级系统": {
    "en": "A modem update is still pending. Wait for it to finish before updating the system.",
    "ja": "モデムの更新が完了していません。完了してからシステムを更新してください。"
  },
  "固件项目与设备硬件型号不匹配，请选择对应型号的升级包": {
    "en": "The firmware project does not match the device hardware. Choose an update for this model.",
    "ja": "ファームウェアのプロジェクトとデバイスのハードウェア型番が一致しません。この機種用の更新ファイルを選択してください。"
  },
  "固件的项目标识缺失或无效，请更换升级包": {
    "en": "The firmware project ID is missing or invalid. Choose another update file.",
    "ja": "ファームウェアのプロジェクト ID がないか無効です。別の更新ファイルを選択してください。"
  },
  "无法读取设备的硬件型号，请检查设备信息后重试": {
    "en": "Unable to read the hardware model. Check the device information and try again.",
    "ja": "ハードウェア型番を読み取れません。デバイス情報を確認してから再試行してください。"
  },
  "升级包格式或签名校验失败，请使用适配此设备的原始签名升级包": {
    "en": "The update format or signature could not be verified. Use the original signed update for this device.",
    "ja": "更新ファイルの形式または署名を検証できません。この機種用の署名済みファイルを変更せずに使用してください。"
  },
  "固件与设备的射频配置不兼容，请选择对应硬件版本的升级包": {
    "en": "The firmware does not support this radio configuration. Choose an update for your hardware revision.",
    "ja": "ファームウェアがこの無線構成に対応していません。ハードウェアのバージョンに合う更新ファイルを選択してください。"
  },
  "X300 GT 兼容性校验失败，请核对模组型号、射频配置和分区布局": {
    "en": "X300 GT compatibility check failed. Check the module model, radio configuration and partition layout.",
    "ja": "X300 GT の互換性チェックに失敗しました。モジュール型番、無線構成、パーティション構成を確認してください。"
  },
  "系统校验超时，请稍后重试": {
    "en": "Firmware validation timed out. Try again later.",
    "ja": "ファームウェアの検証がタイムアウトしました。しばらくしてから再試行してください。"
  },
  "固件未通过系统校验，请使用适配此设备的升级文件": {
    "en": "Firmware validation failed. Use an update file for this device.",
    "ja": "ファームウェアの検証に失敗しました。このデバイス用のアップデートファイルを使用してください。"
  },
  "校验时固件发生变化，请重新上传": {
    "en": "Firmware changed during validation. Upload again.",
    "ja": "検証中にファームウェアが変更されました。再度アップロードしてください。"
  },
  "暂存固件不可用": {
    "en": "Staged firmware unavailable",
    "ja": "一時保存したファームウェアが利用できません"
  },
  "暂存固件发生变化，请重新上传": {
    "en": "Staged firmware has changed. Upload again.",
    "ja": "一時保存したファームウェアが変更されました。再度アップロードしてください。"
  },
  "系统升级未能启动，请重试": {
    "en": "System update did not start. Try again.",
    "ja": "システムアップデートを開始できませんでした。再試行してください。"
  },
  "升级处理失败，请重新上传": {
    "en": "Update failed. Upload the firmware again.",
    "ja": "アップデートに失敗しました。ファームウェアを再度アップロードしてください。"
  },
  "请输入完整的 89 位解锁码": {
    "en": "Enter the complete 89-character unlock code.",
    "ja": "89 桁のロック解除コードをすべて入力してください。"
  },
  "设备尚未就绪": {
    "en": "Device not ready",
    "ja": "デバイスの準備ができていません"
  },
  "正在激活，请稍候": {
    "en": "Activating. Please wait.",
    "ja": "アクティベーション中です。お待ちください。"
  },
  "结果待确认": {
    "en": "Awaiting confirmation",
    "ja": "結果の確認待ち"
  },
  "短信网络未就绪，点击重试": {
    "en": "SMS network not ready. Tap to retry.",
    "ja": "SMS ネットワークが未準備です。タップして再試行してください。"
  },
  "SIM 卡已变化": {
    "en": "SIM card changed",
    "ja": "SIM カードが変更されました"
  },
  "短信读取未完成，请重试": {
    "en": "Message loading incomplete. Try again.",
    "ja": "SMS の読み込みが未完了です。再試行してください。"
  },
  "发送失败，点击重试": {
    "en": "Could not send. Tap to retry.",
    "ja": "送信できませんでした。タップして再試行してください。"
  },
  "[非文本短信]": {
    "en": "[Non-text message]",
    "ja": "[テキスト以外の SMS]"
  },
  "正在读取 SIM 卡": {
    "en": "Reading SIM card",
    "ja": "SIM カードを読み込み中"
  },
  "SIM 卡已变化，请刷新": {
    "en": "SIM card changed. Refresh the page.",
    "ja": "SIM カードが変更されました。ページを更新してください。"
  },
  "历史记录已变化": {
    "en": "History has changed",
    "ja": "履歴が変更されました"
  },
  "短信保存失败": {
    "en": "Could not save the message",
    "ja": "SMS を保存できませんでした"
  },
  "短信操作记录已满": {
    "en": "Message operation log is full",
    "ja": "SMS 操作の記録がいっぱいです"
  },
  "短信内容超长或含不支持的字符": {
    "en": "Message is too long or contains unsupported characters.",
    "ja": "SMS が長すぎるか、未対応の文字が含まれています。"
  },
  "这条短信当前不能重试": {
    "en": "This message cannot be retried right now.",
    "ja": "この SMS は現在再送信できません。"
  },
  "短信存储已满，请先删除部分会话": {
    "en": "Message storage is full. Delete some conversations first.",
    "ja": "SMS の保存領域がいっぱいです。先に会話をいくつか削除してください。"
  },
  "此会话正在处理，请稍后重试": {
    "en": "This conversation is being processed. Try again later.",
    "ja": "この会話を処理中です。しばらくしてから再試行してください。"
  },
  "短信保存失败，未提交操作": {
    "en": "Could not save the message. The operation was not submitted.",
    "ja": "SMS を保存できませんでした。操作は送信されていません。"
  },
  "删除未完成，请重试": {
    "en": "Deletion incomplete. Try again.",
    "ja": "削除が完了していません。再試行してください。"
  },
  "服务暂不可用": {
    "en": "Service temporarily unavailable",
    "ja": "サービスは一時的に利用できません"
  },
  "设置包含无效字符或内容过长": {
    "en": "Settings contain invalid characters or are too long.",
    "ja": "設定に無効な文字が含まれているか、内容が長すぎます。"
  },
  "无效的 UPnP 配置": {
    "en": "Invalid UPnP configuration",
    "ja": "UPnP 設定が無効です"
  },
  "无效的服务开关": {
    "en": "Invalid service switch value",
    "ja": "サービススイッチの値が無効です"
  },
  "数值超出允许范围：": {
    "en": "Value outside the allowed range: ",
    "ja": "許容範囲外の値です："
  },
  "请填写服务端口，0 表示自动分配": {
    "en": "Enter a service port. Use 0 for automatic assignment.",
    "ja": "サービスポートを入力してください。0 は自動割り当てです。"
  },
  "请同时填写上行和下行速率，或同时留空": {
    "en": "Enter both upload and download rates, or leave both blank.",
    "ja": "上り・下り速度の両方を入力するか、両方を空欄にしてください。"
  },
  "UUID 格式不正确": {
    "en": "Invalid UUID format",
    "ja": "UUID の形式が正しくありません"
  },
  "展示地址须为 HTTP 或 HTTPS 地址": {
    "en": "The presentation URL must use HTTP or HTTPS.",
    "ja": "管理ページ URL は HTTP または HTTPS にしてください。"
  },
  "STUN 服务器地址不正确": {
    "en": "Invalid STUN server address",
    "ja": "STUN サーバーのアドレスが正しくありません"
  },
  "请填写 STUN 服务器": {
    "en": "Enter a STUN server.",
    "ja": "STUN サーバーを入力してください。"
  },
  "外部 IPv4 地址不正确": {
    "en": "Invalid external IPv4 address",
    "ja": "外部 IPv4 アドレスが正しくありません"
  },
  "网络接口不存在：": {
    "en": "Network interface not found: ",
    "ja": "ネットワークインターフェースが見つかりません："
  },
  "防火墙区域不存在": {
    "en": "Firewall zone not found",
    "ja": "ファイアウォールゾーンが見つかりません"
  },
  "至少选择一个内部接口": {
    "en": "Select at least one internal interface.",
    "ja": "内部インターフェースを 1 つ以上選択してください。"
  },
  "内部接口不存在或重复": {
    "en": "Internal interface is missing or duplicated",
    "ja": "内部インターフェースが存在しないか、重複しています"
  },
  "租约文件须位于 /var/run 或 /tmp，并以 .leases 结尾": {
    "en": "The lease file must be in /var/run or /tmp and end in .leases.",
    "ja": "リースファイルは /var/run または /tmp 内に置き、拡張子を .leases にしてください。"
  },
  "端口须为 0–65535，范围示例：1024-65535": {
    "en": "Ports must be 0–65535. Example range: 1024-65535.",
    "ja": "ポートは 0～65535 で指定してください。範囲の例：1024-65535。"
  },
  "无效的访问规则": {
    "en": "Invalid access rule",
    "ja": "アクセスルールが無効です"
  },
  "访问规则标识重复或无效": {
    "en": "Access rule ID is duplicated or invalid",
    "ja": "アクセスルールの ID が重複しているか、無効です"
  },
  "内部地址须为 IPv4 地址或 CIDR 网段": {
    "en": "Use an IPv4 address or CIDR subnet for the internal address.",
    "ja": "内部アドレスには IPv4 アドレスまたは CIDR サブネットを指定してください。"
  },
  "访问规则动作无效": {
    "en": "Invalid access rule action",
    "ja": "アクセスルールの動作が無効です"
  },
  "最多配置 16 个 SSH 实例": {
    "en": "You can configure up to 16 SSH instances.",
    "ja": "SSH インスタンスは最大 16 個まで設定できます。"
  },
  "SSH 实例格式错误": {
    "en": "Invalid SSH instance format",
    "ja": "SSH インスタンスの形式が無効です"
  },
  "SSH 实例已变化，请刷新": {
    "en": "SSH instances changed. Refresh the page.",
    "ja": "SSH インスタンスが変更されました。ページを更新してください。"
  },
  "所选网络接口不存在": {
    "en": "Selected network interface not found",
    "ja": "選択したネットワークインターフェースが見つかりません"
  },
  "SSH 开关格式错误": {
    "en": "Invalid SSH switch value",
    "ja": "SSH スイッチの値が無効です"
  },
  "SSH 实例的监听接口和端口重叠": {
    "en": "SSH instances have overlapping listen interfaces and ports.",
    "ja": "SSH インスタンスの待ち受けインターフェースとポートが重複しています。"
  },
  "公钥内容不完整": {
    "en": "Public key is incomplete",
    "ja": "公開鍵が不完全です"
  },
  "公钥格式错误": {
    "en": "Invalid public key format",
    "ja": "公開鍵の形式が無効です"
  },
  "请添加公钥（.pub），不能上传私钥": {
    "en": "Add a public key (.pub). Private keys cannot be uploaded.",
    "ja": "公開鍵（.pub）を追加してください。秘密鍵はアップロードできません。"
  },
  "请使用 Ed25519、RSA 或 ECDSA 格式的 OpenSSH 公钥": {
    "en": "Use an Ed25519, RSA or ECDSA OpenSSH public key.",
    "ja": "Ed25519、RSA、ECDSA 形式の OpenSSH 公開鍵を使用してください。"
  },
  "公钥编码错误": {
    "en": "Invalid public key encoding",
    "ja": "公開鍵のエンコードが無効です"
  },
  "公钥类型与内容不一致": {
    "en": "Public key type does not match its contents",
    "ja": "公開鍵の種類と内容が一致しません"
  },
  "Ed25519 公钥长度或内容错误": {
    "en": "Invalid Ed25519 public key length or contents",
    "ja": "Ed25519 公開鍵の長さまたは内容が無効です"
  },
  "RSA 公钥参数错误": {
    "en": "Invalid RSA public key parameters",
    "ja": "RSA 公開鍵のパラメーターが無効です"
  },
  "ECDSA 公钥参数错误": {
    "en": "Invalid ECDSA public key parameters",
    "ja": "ECDSA 公開鍵のパラメーターが無効です"
  },
  "公钥包含多余内容": {
    "en": "Public key contains extra data",
    "ja": "公開鍵に余分なデータが含まれています"
  },
  "公钥备注包含无效字符": {
    "en": "Public key comment contains invalid characters",
    "ja": "公開鍵のコメントに無効な文字が含まれています"
  },
  "未知接口": {
    "en": "Unknown interface",
    "ja": "不明なインターフェース"
  },
  "尚未确认激活，请稍后重试": {
    "en": "Activation is not yet confirmed. Try again later.",
    "ja": "アクティベーションを確認できていません。しばらくしてから再試行してください。"
  },
  "解锁码未通过，请检查后重试": {
    "en": "Unlock code rejected. Check it and try again.",
    "ja": "ロック解除コードが拒否されました。確認して再試行してください。"
  },
  "UPnP 数据文件不可用或过大": {
    "en": "UPnP data file is unavailable or too large",
    "ja": "UPnP データファイルが利用できないか、大きすぎます"
  },
  "上行 IPv4 为内网地址；当前配置下无法建立公网映射。": {
    "en": "The uplink has a private IPv4 address. Public port mapping is unavailable with this configuration.",
    "ja": "上り回線がプライベート IPv4 アドレスを使用しています。現在の設定では外部公開用のポートマッピングを作成できません。"
  },
  "配置已在其他页面修改，请重新读取后再保存": {
    "en": "Settings changed on another page. Reload them before saving.",
    "ja": "別のページで設定が変更されました。再度読み込んでから保存してください。"
  },
  "LuCI 中有未提交的 UPnP 设置，请先处理后刷新": {
    "en": "LuCI has pending UPnP changes. Resolve them, then refresh.",
    "ja": "LuCI に未反映の UPnP 設定があります。処理してから更新してください。"
  },
  "设备未安装 MiniUPnP 服务": {
    "en": "MiniUPnP is not installed on this device",
    "ja": "このデバイスには MiniUPnP がインストールされていません"
  },
  "当前使用独立配置文件，请先在 OpenWrt 中切回常规配置": {
    "en": "A separate configuration file is in use. Switch back to standard configuration in OpenWrt first.",
    "ja": "独立した設定ファイルが使用されています。先に OpenWrt で通常の設定に戻してください。"
  },
  "无法准备配置": {
    "en": "Unable to prepare configuration",
    "ja": "設定を準備できません"
  },
  "无法创建服务配置": {
    "en": "Unable to create service configuration",
    "ja": "サービス設定を作成できません"
  },
  "无法保存服务设置": {
    "en": "Unable to save service settings",
    "ja": "サービス設定を保存できません"
  },
  "无法生成 UUID": {
    "en": "Unable to generate a UUID",
    "ja": "UUID を生成できません"
  },
  "无法添加访问规则": {
    "en": "Unable to add the access rule",
    "ja": "アクセスルールを追加できません"
  },
  "访问规则已改变，请刷新": {
    "en": "Access rules changed. Refresh the page.",
    "ja": "アクセスルールが変更されました。ページを更新してください。"
  },
  "无法保存访问规则": {
    "en": "Unable to save access rules",
    "ja": "アクセスルールを保存できません"
  },
  "无法删除访问规则": {
    "en": "Unable to delete the access rule",
    "ja": "アクセスルールを削除できません"
  },
  "无法调整访问规则顺序": {
    "en": "Unable to reorder access rules",
    "ja": "アクセスルールの順序を変更できません"
  },
  "无法准备服务配置": {
    "en": "Unable to prepare service configuration",
    "ja": "サービス設定を準備できません"
  },
  "配置已被其他程序修改，请刷新检查实际状态": {
    "en": "Another program changed the configuration. Refresh to check the current state.",
    "ja": "別のプログラムが設定を変更しました。更新して現在の状態を確認してください。"
  },
  "服务未能按设置启动，已恢复原配置；请检查端口、接口和 STUN 设置": {
    "en": "The service could not start with these settings. Original settings restored. Check the port, interface and STUN settings.",
    "ja": "この設定でサービスを起動できなかったため、元の設定に戻しました。ポート、インターフェース、STUN 設定を確認してください。"
  },
  "原配置已恢复，但服务恢复失败，请检查设备": {
    "en": "Original settings restored, but the service could not recover. Check the device.",
    "ja": "元の設定に戻しましたが、サービスを復旧できませんでした。デバイスを確認してください。"
  },
  "无效的映射标识": {
    "en": "Invalid mapping ID",
    "ja": "マッピング ID が無効です"
  },
  "独立配置文件下请通过原服务管理映射": {
    "en": "Manage mappings through the original service when using a separate configuration file.",
    "ja": "独立した設定ファイルを使用する場合は、元のサービスからマッピングを管理してください。"
  },
  "映射服务未运行": {
    "en": "Mapping service is not running",
    "ja": "マッピングサービスが停止しています"
  },
  "租约设置尚未生效，请先保存并应用": {
    "en": "Lease settings are not active. Save and apply them first.",
    "ja": "リース設定が反映されていません。先に保存して適用してください。"
  },
  "无法读取活动映射": {
    "en": "Unable to read active mappings",
    "ja": "有効なマッピングを読み取れません"
  },
  "映射已过期或改变，请刷新列表": {
    "en": "Mapping expired or changed. Refresh the list.",
    "ja": "マッピングの有効期限が切れたか、変更されました。一覧を更新してください。"
  },
  "当前映射没有完整租约记录，请先配置租约文件后由客户端重新申请": {
    "en": "This mapping has no complete lease record. Configure a lease file, then have the client request a new mapping.",
    "ja": "このマッピングには完全なリース記録がありません。リースファイルを設定し、クライアントから再要求してください。"
  },
  "无法暂停映射服务": {
    "en": "Unable to pause the mapping service",
    "ja": "マッピングサービスを一時停止できません"
  },
  "映射已改变，请刷新列表": {
    "en": "Mapping changed. Refresh the list.",
    "ja": "マッピングが変更されました。一覧を更新してください。"
  },
  "映射服务重启失败": {
    "en": "Mapping service restart failed",
    "ja": "マッピングサービスを再起動できませんでした"
  },
  "无法确认映射删除结果": {
    "en": "Unable to confirm mapping deletion",
    "ja": "マッピングの削除を確認できません"
  },
  "客户端已重新申请该映射，请检查客户端设置": {
    "en": "The client requested this mapping again. Check the client settings.",
    "ja": "クライアントがこのマッピングを再要求しました。クライアントの設定を確認してください。"
  },
  "映射操作失败，服务未能恢复，请检查设备": {
    "en": "Mapping operation failed and the service could not recover. Check the device.",
    "ja": "マッピング操作に失敗し、サービスを復旧できませんでした。デバイスを確認してください。"
  },
  "设置包含无效字符": {
    "en": "Settings contain invalid characters",
    "ja": "設定に無効な文字が含まれています"
  },
  "服务目录不可用": {
    "en": "Service directory unavailable",
    "ja": "サービスディレクトリが利用できません"
  },
  "无法创建服务目录": {
    "en": "Unable to create the service directory",
    "ja": "サービスディレクトリを作成できません"
  },
  "无法锁定 UPnP 配置": {
    "en": "Unable to lock UPnP configuration",
    "ja": "UPnP 設定をロックできません"
  },
  "UPnP 正在应用设置，请稍后重试": {
    "en": "UPnP settings are being applied. Try again later.",
    "ja": "UPnP 設定を適用中です。しばらくしてから再試行してください。"
  },
  "未知 UPnP 操作": {
    "en": "Unknown UPnP operation",
    "ja": "不明な UPnP 操作です"
  },
  "UPnP 操作失败，请刷新后重试": {
    "en": "UPnP operation failed. Refresh and try again.",
    "ja": "UPnP 操作に失敗しました。更新して再試行してください。"
  },
  "未知认证操作": {
    "en": "Unknown authentication operation",
    "ja": "不明な認証操作です"
  },
  "无法保存 Wi-Fi 操作": {
    "en": "Unable to save the Wi-Fi operation",
    "ja": "Wi-Fi 操作を保存できません"
  },
  "无法启动无线配置工具": {
    "en": "Unable to start the Wi-Fi configuration tool",
    "ja": "Wi-Fi 設定ツールを起動できません"
  },
  "无线配置进程已中断，请刷新确认实际状态": {
    "en": "Wi-Fi configuration was interrupted. Refresh to check the current state.",
    "ja": "Wi-Fi 設定処理が中断されました。更新して現在の状態を確認してください。"
  },
  "无法创建无线配置": {
    "en": "Unable to create Wi-Fi configuration",
    "ja": "Wi-Fi 設定を作成できません"
  },
  "无法保存无线配置": {
    "en": "Unable to save Wi-Fi configuration",
    "ja": "Wi-Fi 設定を保存できません"
  },
  "无法提交无线配置": {
    "en": "Unable to commit Wi-Fi configuration",
    "ja": "Wi-Fi 設定を確定できません"
  },
  "配置已被其他页面修改，请刷新后重试": {
    "en": "Settings changed on another page. Refresh and try again.",
    "ja": "別のページで設定が変更されました。更新して再試行してください。"
  },
  "驱动未确认应用成功": {
    "en": "The driver has not confirmed that settings were applied.",
    "ja": "ドライバーが設定の適用を確認していません。"
  },
  "应用失败，已恢复原无线配置": {
    "en": "Could not apply settings. Original Wi-Fi configuration restored.",
    "ja": "設定を適用できませんでした。元の Wi-Fi 設定に戻しました。"
  },
  "应用失败，已恢复配置文件；请检查无线运行状态": {
    "en": "Could not apply settings. Configuration file restored. Check Wi-Fi status.",
    "ja": "設定を適用できませんでした。設定ファイルは復元済みです。Wi-Fi の動作状態を確認してください。"
  },
  "无线设置已应用": {
    "en": "Wi-Fi settings applied",
    "ja": "Wi-Fi 設定を適用しました"
  },
  "缺少配置版本": {
    "en": "Configuration version missing",
    "ja": "設定のバージョンがありません"
  },
  "无线配置正在应用，请稍候": {
    "en": "Applying Wi-Fi configuration. Please wait.",
    "ja": "Wi-Fi 設定を適用中です。お待ちください。"
  },
  "另一个无线配置操作正在进行": {
    "en": "Another Wi-Fi configuration operation is in progress.",
    "ja": "別の Wi-Fi 設定操作が進行中です。"
  },
  "配置已更新，请刷新后重试": {
    "en": "Configuration updated. Refresh and try again.",
    "ja": "設定が更新されました。ページを更新して再試行してください。"
  },
  "无法启动无线配置操作": {
    "en": "Unable to start Wi-Fi configuration",
    "ja": "Wi-Fi 設定処理を開始できません"
  },
  "没有可联动的主 AP": {
    "en": "No primary APs available for linking",
    "ja": "連携可能なメイン AP がありません"
  },
  "无线操作已改变": {
    "en": "Wi-Fi operation changed",
    "ja": "Wi-Fi 操作が変更されました"
  },
  "无线操作失败": {
    "en": "Wi-Fi operation failed",
    "ja": "Wi-Fi 操作に失敗しました"
  },
  "无线操作超时": {
    "en": "Wi-Fi operation timed out",
    "ja": "Wi-Fi 操作がタイムアウトしました"
  },
  "无效参数": {
    "en": "Invalid parameter",
    "ja": "無効なパラメーターです"
  },
  "未知方法": {
    "en": "Unknown method",
    "ja": "不明なメソッドです"
  },
  "公钥文件过大，请通过 SSH 管理": {
    "en": "Public key file is too large. Manage it through SSH.",
    "ja": "公開鍵ファイルが大きすぎます。SSH で管理してください。"
  },
  "现有条目": {
    "en": "Existing entry",
    "ja": "既存の項目"
  },
  "配置已被其他页面更改，请刷新后重试": {
    "en": "Settings changed on another page. Refresh and try again.",
    "ja": "別のページで設定が変更されました。更新して再試行してください。"
  },
  "无法确认设备支持的公钥类型，请检查 Dropbear": {
    "en": "Unable to determine supported public key types. Check Dropbear.",
    "ja": "対応する公開鍵の種類を確認できません。Dropbear を確認してください。"
  },
  "设备的 SSH 服务不支持此公钥类型：": {
    "en": "The device SSH service does not support this public key type: ",
    "ja": "デバイスの SSH サービスはこの公開鍵の種類に対応していません："
  },
  "该公钥已存在": {
    "en": "This public key already exists",
    "ja": "この公開鍵はすでに登録されています"
  },
  "请粘贴或选择 SSH 公钥": {
    "en": "Paste or choose an SSH public key.",
    "ja": "SSH 公開鍵を貼り付けるか、選択してください。"
  },
  "最多保存 64 个 SSH 公钥": {
    "en": "You can store up to 64 SSH public keys.",
    "ja": "SSH 公開鍵は最大 64 個まで保存できます。"
  },
  "公钥目录不可写": {
    "en": "Public key directory is not writable",
    "ja": "公開鍵ディレクトリに書き込めません"
  },
  "无法创建公钥目录": {
    "en": "Unable to create the public key directory",
    "ja": "公開鍵ディレクトリを作成できません"
  },
  "公钥标识错误": {
    "en": "Invalid public key ID",
    "ja": "公開鍵 ID が無効です"
  },
  "公钥已变化，请刷新": {
    "en": "Public keys changed. Refresh the page.",
    "ja": "公開鍵が変更されました。ページを更新してください。"
  },
  "LuCI 中有未提交的 SSH 设置，请先处理后刷新": {
    "en": "LuCI has pending SSH changes. Resolve them, then refresh.",
    "ja": "LuCI に未反映の SSH 設定があります。処理してから更新してください。"
  },
  "无法准备 SSH 配置": {
    "en": "Unable to prepare SSH configuration",
    "ja": "SSH 設定を準備できません"
  },
  "无法创建 SSH 实例": {
    "en": "Unable to create the SSH instance",
    "ja": "SSH インスタンスを作成できません"
  },
  "无法保存 SSH 配置": {
    "en": "Unable to save SSH configuration",
    "ja": "SSH 設定を保存できません"
  },
  "无法保存监听接口": {
    "en": "Unable to save the listen interface",
    "ja": "待ち受けインターフェースを保存できません"
  },
  "无法删除 SSH 实例": {
    "en": "Unable to delete the SSH instance",
    "ja": "SSH インスタンスを削除できません"
  },
  "SSH 应用失败，原配置已恢复，但服务重载失败，请检查设备": {
    "en": "Could not apply SSH settings. Original configuration restored, but service reload failed. Check the device.",
    "ja": "SSH 設定を適用できませんでした。元の設定は復元済みですが、サービスを再読み込みできませんでした。デバイスを確認してください。"
  },
  "SSH 未能按设置启动，已恢复原配置；请检查端口是否被占用": {
    "en": "SSH could not start with these settings. Original settings restored. Check for port conflicts.",
    "ja": "この設定で SSH を起動できなかったため、元の設定に戻しました。ポートが使用中でないか確認してください。"
  },
  "SSH 配置已被其他程序修改，请刷新检查实际状态": {
    "en": "Another program changed SSH configuration. Refresh to check the current state.",
    "ja": "別のプログラムが SSH 設定を変更しました。更新して現在の状態を確認してください。"
  },
  "请求包含无效字符": {
    "en": "Request contains invalid characters",
    "ja": "リクエストに無効な文字が含まれています"
  },
  "密码或公钥不能包含空字符": {
    "en": "Passwords and public keys cannot contain null characters.",
    "ja": "パスワードや公開鍵にヌル文字を含めることはできません。"
  },
  "管理服务目录不可用": {
    "en": "Administration service directory unavailable",
    "ja": "管理サービスのディレクトリが利用できません"
  },
  "无法创建管理服务目录": {
    "en": "Unable to create the administration service directory",
    "ja": "管理サービスのディレクトリを作成できません"
  },
  "无法锁定管理配置": {
    "en": "Unable to lock administration configuration",
    "ja": "管理設定をロックできません"
  },
  "其他管理操作正在进行，请稍后重试": {
    "en": "Another administration operation is in progress. Try again later.",
    "ja": "別の管理操作が進行中です。しばらくしてから再試行してください。"
  },
  "未知管理操作": {
    "en": "Unknown administration operation",
    "ja": "不明な管理操作です"
  },
  "管理操作失败，请刷新后重试": {
    "en": "Administration operation failed. Refresh and try again.",
    "ja": "管理操作に失敗しました。更新して再試行してください。"
  },
  "语言": {
    "en": "Language",
    "ja": "言語"
  },
  "选择语言": {
    "en": "Choose language",
    "ja": "言語を選択"
  },
  "跟随浏览器": {
    "en": "Follow browser",
    "ja": "ブラウザーに合わせる"
  },
  "关闭窗口": {
    "en": "Close",
    "ja": "閉じる"
  },
  "查看 {title}": {
    "en": "View {title}",
    "ja": "{title}を表示"
  },
  "当前（{value}%）": {
    "en": "Current ({value}%)",
    "ja": "現在（{value}%）"
  },
  "辅载波 {slot}": {
    "en": "Secondary carrier {slot}",
    "ja": "副搬送波 {slot}"
  },
  "数据连接 {id} · {device}": {
    "en": "Data connection {id} · {device}",
    "ja": "データ接続 {id} · {device}"
  },
  "{action}（当前模式停用）": {
    "en": "{action} (unavailable in this mode)",
    "ja": "{action}（現在のモードでは無効）"
  },
  "{interface}（未找到）": {
    "en": "{interface} (not found)",
    "ja": "{interface}（見つかりません）"
  },
  "预计剩余 {seconds} 秒": {
    "en": "About {seconds} s remaining",
    "ja": "残り約 {seconds} 秒"
  },
  "预计需要 {seconds} 秒": {
    "en": "Estimated duration: {seconds} s",
    "ja": "推定所要時間：{seconds} 秒"
  },
  "删除映射 {mapping}？": {
    "en": "Delete mapping {mapping}?",
    "ja": "マッピング {mapping} を削除しますか？"
  },
  "{address}，未读 {count} 条": {
    "en": "{address}, unread: {count}",
    "ja": "{address}、未読 {count} 件"
  },
  "{address} · {count} 条短信": {
    "en": "{address} · Messages: {count}",
    "ja": "{address} · SMS {count} 件"
  },
  "解除 {generation} 频段锁定": {
    "en": "Unlock {generation} bands",
    "ja": "{generation} の周波数帯ロックを解除"
  },
  "初始化 · 1 / 2": { "en": "Setup · 1 / 2", "ja": "初期設定 · 1 / 2" },
  "初始化 · 2 / 2": { "en": "Setup · 2 / 2", "ja": "初期設定 · 2 / 2" },
  "请勿断电": {"en": "Keep power connected", "ja": "電源を切らないでください"},
  "重启并清除全部配置": {"en": "Restart and erase all settings", "ja": "再起動してすべての設定を消去"},
  "部分输出未朗读": {"en": "Some output was not announced", "ja": "一部の出力は読み上げられていません"},
  "有效": {"en": "Valid", "ja": "有効"},
  "周期": {"en": "Period", "ja": "周期"},
  "周期代码": {"en": "Period code", "ja": "周期コード"},
  "下行时隙": {"en": "DL slots", "ja": "DL スロット"},
  "上行时隙": {"en": "UL slots", "ja": "UL スロット"},
  "下行符号": {"en": "DL symbols", "ja": "DL シンボル"},
  "上行符号": {"en": "UL symbols", "ja": "UL シンボル"},
  "互联网": {"en": "Internet", "ja": "インターネット"},
  "互联网测速": {"en": "Internet test", "ja": "インターネット測定"},
  "局域网测速": {"en": "LAN test", "ja": "LAN 測定"},
  "客户端": {"en": "Client", "ja": "端末"},
  "路由器": {"en": "Router", "ja": "ルーター"},
  "客户端到路由器": {"en": "Client to router", "ja": "端末からルーター"},
  "路由器到互联网": {"en": "Router to Internet", "ja": "ルーターからインターネット"},
  "客户端到路由器，再到互联网": {"en": "Client to router, then router to Internet", "ja": "端末からルーター、次にルーターからインターネット"},
  "准备就绪": {"en": "Ready", "ja": "準備完了"},
  "准备测速": {"en": "Preparing", "ja": "準備中"},
  "延时": {"en": "Latency", "ja": "遅延"},
  "开始测速": {"en": "Start", "ja": "開始"},
  "停止测速": {"en": "Stop", "ja": "停止"},
  "重新测速": {"en": "Test again", "ja": "再測定"},
  "测速完成": {"en": "Test complete", "ja": "測定完了"},
  "测速已停止": {"en": "Test stopped", "ja": "測定停止"},
  "测速未完成": {"en": "Test incomplete", "ja": "測定未完了"},
  "无互联网连接": {"en": "No Internet connection", "ja": "インターネット接続がありません"},
  "测速结果": {"en": "Test results", "ja": "測定結果"},
  "测速任务已结束": {"en": "This test has ended", "ja": "この測定は終了しました"},
  "测速未完成，请重试": {"en": "Test incomplete. Please try again.", "ja": "測定が完了しませんでした。再試行してください。"},
  "测速服务暂不可用": {"en": "Speed test service unavailable", "ja": "速度測定サービスを利用できません"},
  "已有测速正在进行，请稍后重试": {"en": "Another test is running. Please try again later.", "ja": "別の測定を実行中です。しばらくしてから再試行してください。"},
  "局域网测速连接中断，请重试": {"en": "LAN test connection interrupted. Please try again.", "ja": "LAN 測定の接続が切れました。再試行してください。"},
  "下行测试未完成，请重试或更换节点": {"en": "Download test failed. Try again or choose another server.", "ja": "ダウンロード測定に失敗しました。再試行するか、サーバーを変更してください。"},
  "上行测试未完成，请重试或更换节点": {"en": "Upload test failed. Try again or choose another server.", "ja": "アップロード測定に失敗しました。再試行するか、サーバーを変更してください。"},
  "测速节点暂不可达，请换一个节点": {"en": "Server unreachable. Choose another server.", "ja": "サーバーに接続できません。別のサーバーを選択してください。"},
  "节点列表已更新，请重新选择": {"en": "Server list updated. Please select again.", "ja": "サーバー一覧を更新しました。もう一度選択してください。"},
  "节点列表读取失败": {"en": "Unable to load servers", "ja": "サーバー一覧を取得できません"},
  "未找到可用测速节点": {"en": "No available test servers", "ja": "利用可能な測定サーバーがありません"},
  "自动选择节点": {"en": "Automatic server selection", "ja": "サーバーを自動選択"},
  "优先选择附近可用、延时较低的节点": {"en": "Prefer available nearby servers with low latency", "ja": "近くで利用でき、遅延の少ないサーバーを優先"},
  "选择节点": {"en": "Choose server", "ja": "サーバーを選択"},
  "选择测速节点": {"en": "Choose test server", "ja": "測定サーバーを選択"},
  "搜索测速节点": {"en": "Search test servers", "ja": "測定サーバーを検索"},
  "搜索城市、运营商或节点名称": {"en": "City, provider or server name", "ja": "都市・事業者・サーバー名"},
  "正在查找节点…": {"en": "Finding servers…", "ja": "サーバーを検索中…"},
  "没有匹配的节点，试试其他关键词": {"en": "No matching servers. Try other keywords.", "ja": "一致するサーバーがありません。別のキーワードを試してください。"},
  "部分节点来源暂不可用，已显示其他可用节点。": {"en": "Some sources are unavailable. Other available servers are shown.", "ja": "一部の取得先を利用できません。他の利用可能なサーバーを表示しています。"},
  "当前步骤进度": {"en": "Current step progress", "ja": "現在のステップの進捗"},
  "流速曲线": {"en": "Speed graph", "ja": "速度グラフ"},
  "测速仪表，最高刻度 1000 Mbps": {"en": "Speed gauge, maximum scale 1000 Mbps", "ja": "速度メーター、最大目盛り 1000 Mbps"},
  "每方向约 8 秒；互联网测速会使用当前上网流量。": {"en": "About 8 seconds per direction. Internet testing uses your data allowance.", "ja": "各方向の測定は約 8 秒です。インターネット測定はデータ通信量を消費します。"},
  "当前使用兼容通道，局域网结果可能受网页服务性能限制。": {"en": "Using the compatibility connection. Web server performance may limit LAN results.", "ja": "互換接続を使用しています。Web サーバーの性能により LAN の測定値が制限される場合があります。"},
  "重试": {"en": "Retry", "ja": "再試行"},
  "短信内容过长，最多支持 8 段": { "en": "Message too long. Maximum 8 parts.", "ja": "メッセージが長すぎます。最大8分割までです。" },
  "{count} 段": { "en": "{count} parts", "ja": "{count}分割" },
  "网页通话音频暂不可用": {"en": "Browser call audio is unavailable", "ja": "ブラウザー通話の音声を利用できません"},
  "网页通话需要 HTTPS 连接": {"en": "Browser calls require an HTTPS connection", "ja": "ブラウザー通話には HTTPS 接続が必要です"},
  "切换到 HTTPS": {"en": "Switch to HTTPS", "ja": "HTTPS に切り替え"},
  "正在连接通话音频…": {"en": "Connecting call audio…", "ja": "通話音声に接続中…"},
  "通话音频连接失败，请确认 HTTPS 证书已受信任": {"en": "Call audio connection failed. Check that the HTTPS certificate is trusted.", "ja": "音声接続に失敗しました。HTTPS 証明書の信頼設定を確認してください。"},
  "通话音频连接已断开": {"en": "Call audio disconnected", "ja": "通話音声が切断されました"},
  "请允许使用麦克风，并确认已连接音频设备": {"en": "Allow microphone access and check your audio devices", "ja": "マイクの使用を許可し、音声デバイスを確認してください"},
  "其他页面正在使用通话音频": {"en": "Another page is using call audio", "ja": "別のページが通話音声を使用しています"},
  "通话会话已失效": {"en": "Call session expired", "ja": "通話セッションが期限切れです"},
  "麦克风静音": {"en": "Mute microphone", "ja": "マイクをミュート"},
  "取消麦克风静音": {"en": "Unmute microphone", "ja": "マイクのミュートを解除"},
  "扬声器音量": {"en": "Speaker volume", "ja": "スピーカー音量"},
  "下行链路": {"en": "Downlink", "ja": "下り"},
  "上行链路": {"en": "Uplink", "ja": "上り"},
  "辅助按钮登录暂不可用，另一页面可能正在等待。请稍后重试或输入标签密码。": {"en":"Button sign-in is unavailable. Another page may be waiting. Try again shortly or enter the label password.","ja":"ボタンでのログインは現在利用できません。別のページで待機中の可能性があります。しばらく待つか、ラベルのパスワードを入力してください。"},
  "正在准备辅助按钮登录，请稍候。": {"en":"Preparing button sign-in. Please wait.","ja":"ボタンでのログインを準備しています。しばらくお待ちください。"},
  "升级方式": {"en":"Upgrade type","ja":"アップグレード方法"},
  "标准系统升级": {"en":"System upgrade","ja":"システムアップグレード"},
  "单独升级基带": {"en":"Baseband only","ja":"ベースバンドのみ"},
  "上传并校验": {"en": "Upload and validate", "ja": "アップロードして検証"},
  "上次基带更新未完成，请检查升级记录后重试。": {"en": "The previous modem update did not finish. Check the update log before trying again.", "ja": "前回のモデム更新は完了していません。更新ログを確認してから再試行してください。"},
  "以内": {"en": "maximum", "ja": "以下"},
  "升级基带": {"en": "Update modem", "ja": "モデムを更新"},
  "升级并重启": {"en": "Update and restart", "ja": "更新して再起動"},
  "原基带备份失败，尚未切换启动分区": {"en": "Could not back up the current modem firmware. The boot partition has not been changed.", "ja": "現在のモデムファームウェアをバックアップできませんでした。起動パーティションは変更されていません。"},
  "另一个基带操作正在进行，请稍后重试": {"en": "Another modem operation is in progress. Try again shortly.", "ja": "別のモデム操作が進行中です。しばらくしてから再試行してください。"},
  "启动分区状态已改变，请重新校验": {"en": "The boot partition state has changed. Validate the files again.", "ja": "起動パーティションの状態が変わりました。ファイルを再検証してください。"},
  "启动切换失败，已恢复原启动设置": {"en": "Could not switch boot partitions. The original boot settings have been restored.", "ja": "起動パーティションを切り替えられませんでした。元の起動設定に戻しました。"},
  "启动设置写入异常，请保留设备供电并联系维护人员": {"en": "Could not write the boot settings correctly. Keep the device powered on and contact support.", "ja": "起動設定を正常に書き込めませんでした。電源を切らずにサポートへお問い合わせください。"},
  "基带上传中断，请重新上传": {"en": "The modem upload was interrupted. Upload the files again.", "ja": "モデムファイルのアップロードが中断されました。再度アップロードしてください。"},
  "基带上传失败": {"en": "Modem upload failed", "ja": "モデムファイルのアップロードに失敗しました"},
  "基带上传数据无效": {"en": "The uploaded modem data is invalid", "ja": "アップロードされたモデムデータが無効です"},
  "基带上传进度已改变，请重新上传": {"en": "The modem upload state has changed. Upload the files again.", "ja": "モデムファイルのアップロード状況が変わりました。再度アップロードしてください。"},
  "基带写入或读回校验失败，已保留原启动分区": {"en": "Writing or verifying the modem firmware failed. The original boot partition has been retained.", "ja": "モデムファームウェアの書き込み、または読み戻し検証に失敗しました。元の起動パーティションを維持しています。"},
  "基带升级任务中断，请重新校验后重试": {"en": "The modem update was interrupted. Validate the files again before retrying.", "ja": "モデム更新が中断されました。ファイルを再検証してから再試行してください。"},
  "基带升级任务已失效": {"en": "This modem update task is no longer valid", "ja": "このモデム更新タスクは無効になりました"},
  "基带升级任务已改变，请重新上传": {"en": "The modem update task has changed. Upload the files again.", "ja": "モデム更新タスクが変わりました。ファイルを再度アップロードしてください。"},
  "基带升级操作失败": {"en": "The modem update operation failed", "ja": "モデム更新操作に失敗しました"},
  "基带处理失败，请检查升级记录后重试": {"en": "Could not process the modem firmware. Check the update log before trying again.", "ja": "モデムファームウェアを処理できませんでした。更新ログを確認してから再試行してください。"},
  "基带已写入，但完成记录未能保存，请重启后检查": {"en": "The modem firmware was written, but the completion record could not be saved. Restart the device and check the update status.", "ja": "モデムファームウェアの書き込みは完了しましたが、完了記録を保存できませんでした。再起動後に更新状態を確認してください。"},
  "基带已写入，请手动重启设备": {"en": "The modem firmware was written. Restart the device manually.", "ja": "モデムファームウェアの書き込みが完了しました。手動で再起動してください。"},
  "基带文件与 Air6 不兼容": {"en": "The modem files are not compatible with Air6", "ja": "モデムファイルは Air6 に対応していません"},
  "基带文件内容与签名不一致": {"en": "The modem file contents do not match the signature", "ja": "モデムファイルの内容と署名が一致しません"},
  "基带文件包含无法识别的附加数据": {"en": "The modem file contains unrecognized extra data", "ja": "モデムファイルに認識できない追加データが含まれています"},
  "基带文件名无效": {"en": "The modem file name is invalid", "ja": "モデムファイル名が無効です"},
  "基带文件大小无效": {"en": "The modem file size is invalid", "ja": "モデムファイルのサイズが無効です"},
  "基带文件尚未上传完整": {"en": "The modem files have not finished uploading", "ja": "モデムファイルのアップロードが完了していません"},
  "基带文件尚未通过校验": {"en": "The modem files have not passed validation", "ja": "モデムファイルの検証が完了していません"},
  "基带文件格式无效": {"en": "The modem file format is invalid", "ja": "モデムファイルの形式が無効です"},
  "基带文件类型无效": {"en": "The modem file type is invalid", "ja": "モデムファイルの種類が無効です"},
  "基带文件读取失败": {"en": "Could not read the modem file", "ja": "モデムファイルを読み取れませんでした"},
  "基带暂存区不可用": {"en": "Temporary storage for modem files is unavailable", "ja": "モデムファイルの一時保存領域を利用できません"},
  "基带暂存空间不足": {"en": "There is not enough temporary storage for the modem files", "ja": "モデムファイルの一時保存領域が不足しています"},
  "基带更新后正在重新连接，请保持设备供电。": {"en": "Reconnecting after the modem update. Keep the device powered on.", "ja": "モデム更新後に再接続しています。電源を切らずにお待ちください。"},
  "基带更新尚待启动确认，请先完成恢复或重启后的校验": {"en": "The modem update is awaiting boot verification. Complete recovery or verification after restarting before continuing.", "ja": "モデム更新後の起動確認が完了していません。復旧、または再起動後の検証を先に完了してください。"},
  "基带更新已完成，启动、文件读回与运行版本均已确认。": {"en": "The modem update is complete. Boot, file readback, and the running version have all been verified.", "ja": "モデム更新が完了しました。起動、ファイルの読み戻し、動作中のバージョンをすべて確認しました。"},
  "基带签名不受当前固件信任": {"en": "This firmware does not trust the modem signature", "ja": "現在のファームウェアでは、このモデム署名を信頼できません"},
  "基带签名校验失败": {"en": "Modem signature verification failed", "ja": "モデム署名の検証に失敗しました"},
  "基带运行版本与上传文件不一致，更新尚未通过验收。": {"en": "The running modem version does not match the uploaded files. The update has not passed verification.", "ja": "動作中のモデムバージョンとアップロードしたファイルが一致しません。更新の確認は完了していません。"},
  "如果更新后无法启动，需要通过线刷恢复；请事先保留可用的系统固件。": {"en": "If the device cannot boot after the update, it will need to be restored with a USB flashing tool. Keep a working system firmware package available before updating.", "ja": "更新後に起動できない場合は、USB 経由の書き込みツールで復旧する必要があります。更新前に、利用可能なシステムファームウェアを用意してください。"},
  "尚未选择": {"en": "No file selected", "ja": "未選択"},
  "已有暂存基带，请先移除": {"en": "Modem files are already staged. Remove them first.", "ja": "一時保存されたモデムファイルがあります。先に削除してください。"},
  "当前启动状态尚未稳定，请重启后重试": {"en": "The current boot state is not stable yet. Restart the device and try again.", "ja": "現在の起動状態がまだ安定していません。再起動してから再試行してください。"},
  "持久存储尚未就绪，暂时无法执行系统维护": {"en": "Persistent storage is not ready. System maintenance is temporarily unavailable.", "ja": "永続ストレージの準備ができていないため、システムメンテナンスを実行できません。"},
  "持久存储空间不足或不可用，无法备份原基带": {"en": "Persistent storage is unavailable or too full to back up the current modem firmware", "ja": "永続ストレージを利用できないか空き容量が不足しているため、現在のモデムファームウェアをバックアップできません"},
  "无法保存基带升级状态": {"en": "Could not save the modem update status", "ja": "モデム更新の状態を保存できませんでした"},
  "无法保存基带升级记录": {"en": "Could not save the modem update log", "ja": "モデム更新の記録を保存できませんでした"},
  "无法创建基带升级任务": {"en": "Could not create the modem update task", "ja": "モデム更新タスクを作成できませんでした"},
  "无法创建基带暂存区": {"en": "Could not create temporary storage for the modem files", "ja": "モデムファイルの一時保存領域を作成できませんでした"},
  "无法启动基带升级任务": {"en": "Could not start the modem update task", "ja": "モデム更新タスクを開始できませんでした"},
  "无法启动基带校验工具": {"en": "Could not start the modem validation tool", "ja": "モデム検証ツールを起動できませんでした"},
  "无法启动重启": {"en": "Could not restart the device", "ja": "デバイスを再起動できませんでした"},
  "无法暂存基带文件": {"en": "Could not stage the modem files", "ja": "モデムファイルを一時保存できませんでした"},
  "无法读取基带文件": {"en": "Could not read the modem files", "ja": "モデムファイルを読み取れませんでした"},
  "暂存基带文件不完整": {"en": "The staged modem files are incomplete", "ja": "一時保存されたモデムファイルが不完全です"},
  "暂存基带文件已改变，请重新上传": {"en": "The staged modem files have changed. Upload them again.", "ja": "一時保存されたモデムファイルが変わりました。再度アップロードしてください。"},
  "未知基带升级操作": {"en": "Unknown modem update operation", "ja": "不明なモデム更新操作です"},
  "正在备份并更新基带": {"en": "Backing up and updating modem firmware", "ja": "モデムファームウェアをバックアップして更新中"},
  "正在校验基带与设备状态": {"en": "Validating modem files and device state", "ja": "モデムファイルとデバイスの状態を検証中"},
  "此设备不支持独立基带升级": {"en": "This device does not support separate modem updates", "ja": "このデバイスはモデムのみの更新に対応していません"},
  "确认升级基带": {"en": "Confirm modem update", "ja": "モデム更新の確認"},
  "移除文件": {"en": "Remove files", "ja": "ファイルを削除"},
  "系统已完成签名、配套和设备状态校验。更新期间请勿断电，完成后会自动重启。": {"en": "Signatures, file pairing, and device state have been validated. Keep the device powered on during the update. It will restart automatically when finished.", "ja": "署名、ファイルの組み合わせ、デバイス状態の検証が完了しました。更新中は電源を切らないでください。完了後に自動で再起動します。"},
  "系统的两份启动副本不一致，暂时无法单独升级基带，请先使用完整系统升级": {"en": "The two boot copies do not match. Update the full system before attempting a separate modem update.", "ja": "2 つの起動用コピーが一致していません。モデムのみを更新する前に、システム全体を更新してください。"},
  "设备分区布局与 Air6 不匹配": {"en": "The device partition layout does not match Air6", "ja": "デバイスのパーティション構成が Air6 と一致しません"},
  "设备尚未重新连接，请确认网线或 Wi-Fi 连接。若设备无法启动，需要通过线刷恢复。": {"en": "The device has not reconnected. Check your Ethernet or Wi-Fi connection. If the device cannot boot, restore it with a USB flashing tool.", "ja": "デバイスにまだ再接続できません。有線 LAN または Wi-Fi の接続を確認してください。デバイスが起動しない場合は、USB 経由の書き込みツールで復旧してください。"},
  "设备已启动，正在等待基带响应并核对运行版本。": {"en": "The device has booted. Waiting for the modem to respond and verifying its running version.", "ja": "デバイスが起動しました。モデムの応答を待ち、動作中のバージョンを確認しています。"},
  "设备已回到原启动副本，上次基带更新未生效。": {"en": "The device has returned to the original boot copy. The previous modem update did not take effect.", "ja": "デバイスは元の起動用コピーに戻りました。前回のモデム更新は反映されていません。"},
  "设备正在处理基带文件，请稍候": {"en": "The device is processing the modem files. Please wait.", "ja": "モデムファイルを処理しています。しばらくお待ちください。"},
  "该基带文件尚未签名，请使用适配本机的 SDK 签名文件": {"en": "This modem file is unsigned. Use an SDK-signed file compatible with this device.", "ja": "このモデムファイルには署名がありません。このデバイスに対応した SDK 署名済みファイルを使用してください。"},
  "请确认立即升级基带": {"en": "Confirm that you want to update the modem now", "ja": "今すぐモデムを更新することを確認してください"},
  "这组基带文件尚未通过配套验证，请使用已登记的配套文件": {"en": "This modem file pair has not been validated. Use a registered matching pair.", "ja": "このモデムファイルの組み合わせは検証されていません。登録済みの対応するファイルの組を使用してください。"},
  "选择 {kind} 文件": {"en": "Choose {kind} file", "ja": "{kind} ファイルを選択"},
  "选择同一版本的 md1img 与 md1dsp 配套文件。系统会先校验并备份，更新后自动重启。": {"en": "Choose matching md1img and md1dsp files from the same release. The system will validate the files and back up the current firmware before updating, then restart automatically.", "ja": "同じバージョンの対応する md1img と md1dsp ファイルを選択してください。検証とバックアップの後に更新し、自動で再起動します。"},
  "配套文件校验通过": {"en": "Matching files validated", "ja": "ファイルの組み合わせを検証しました"},
  "基带升级": {"en":"Baseband update","ja":"ベースバンドの更新"},
  "上次独立基带更新已完成。": {"en":"The previous baseband update completed successfully.","ja":"前回のベースバンド更新は完了しました。"},
  "基带尚未通过启动确认": {"en":"Baseband startup has not been verified yet","ja":"ベースバンドの起動確認はまだ完了していません"},
  "完成更新并重启": {"en":"Finish update and restart","ja":"更新を完了して再起動"},
  "当前系统缺少基带启动保护，请先升级完整系统": {"en":"The current system lacks baseband startup protection. Update the full system first.","ja":"現在のシステムはベースバンドの起動保護に対応していません。先にシステム全体を更新してください。"},
  "选择同一版本的 md1img 与 md1dsp 配套文件。保留当前系统和设置，更新基带后自动重启。": {"en": "Choose matching md1img and md1dsp files from the same release. Your current system and settings will be kept, and the device will restart after updating the modem.", "ja": "同じバージョンの md1img と md1dsp を選択してください。現在のシステムと設定を保持し、モデム更新後に自動で再起動します。"},
  "系统已完成校验，将先备份并保留当前系统和设置，再更新基带。更新期间请勿断电，完成后会自动重启。": {"en": "Validation is complete. The current system and settings will be backed up and kept before the modem is updated. Keep the device powered on; it will restart automatically when finished.", "ja": "検証が完了しました。現在のシステムと設定をバックアップして保持したうえで、モデムを更新します。更新中は電源を切らないでください。完了後に自動で再起動します。"},
  "设备的启动组件不一致，暂时无法安全更新基带，请先修复系统副本": {"en": "The boot components do not match. Repair the system copies before updating the modem.", "ja": "起動コンポーネントが一致しないため、安全にモデムを更新できません。先にシステムのコピーを修復してください。"},
  "持久存储空间不足或不可用，无法备份当前系统和基带": {"en": "Persistent storage is unavailable or has insufficient space to back up the system and modem firmware.", "ja": "永続ストレージを利用できないか、空き容量が不足しているため、システムとモデムをバックアップできません。"},
  "系统和基带备份失败，尚未切换启动分区": {"en": "The system and modem backup failed. The boot partition has not been switched.", "ja": "システムとモデムのバックアップに失敗しました。起動パーティションは切り替えていません。"},
  "系统尚未安全停止，已取消本次基带更新": {"en": "The system could not be stopped safely. This modem update has been canceled.", "ja": "システムを安全に停止できなかったため、今回のモデム更新を中止しました。"},
  "当前系统镜像格式无法安全识别": {"en": "The current system image format cannot be safely identified.", "ja": "現在のシステムイメージ形式を安全に識別できません。"},
  "系统状态在准备过程中发生变化，更新已停止，请检查恢复记录": {"en": "The system state changed during preparation. Updating has stopped; check the recovery record.", "ja": "準備中にシステムの状態が変わったため、更新を停止しました。復旧記録を確認してください。"},
  "系统和设置复制校验失败，已保留原启动副本": {"en": "The system and settings copy failed verification. The original boot copy has been retained.", "ja": "システムと設定のコピーを検証できませんでした。元の起動コピーを保持しています。"},
  "无法保存待更新基带文件": {"en": "Could not save the modem files for the update.", "ja": "更新用のモデムファイルを保存できませんでした。"},
  "无法进入安全更新环境": {"en": "Could not enter the safe update environment.", "ja": "安全な更新環境に移行できませんでした。"},
  "基带更新已完成，文件写入与基带响应均已确认。": {"en": "Modem update completed. File writes and modem response are confirmed.", "ja": "モデム更新が完了し、ファイルの書き込みとモデムの応答を確認しました。"},
  "设备已启动，正在等待基带响应。": {"en": "The device has booted. Waiting for the modem to respond.", "ja": "デバイスが起動しました。モデムの応答を待っています。"},
  "将保留当前系统和设置，并更新所选基带文件。更新期间请勿断电，完成后会自动重启。": {"en": "Your system and settings will be retained while the selected modem files are updated. Keep power connected until the device restarts.", "ja": "システムと設定を保持したまま、選択したモデムファイルを更新します。自動再起動が完了するまで電源を切らないでください。"},
}
