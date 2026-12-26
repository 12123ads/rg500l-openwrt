export const apStatusMessages: Record<string, { en: string; ja: string }> = {
  '外接 AP（只读）': { en: 'External AP (read only)', ja: '外部 AP（読み取り専用）' },
  '外接 AP 仅支持读取': { en: 'The external AP is read-only', ja: '外部 AP は読み取り専用です' },
  'AP 收/发': { en: 'AP RX/TX', ja: 'AP 受信/送信' },
  '尚未设置 AP 上报地址': { en: 'AP reporting address is not configured', ja: 'AP の送信元アドレスが設定されていません' },
  '等待 AP 首次上报': { en: 'Waiting for the first AP report', ja: 'AP からの初回報告を待っています' },
  'AP 数据已过期，以下为上次记录': { en: 'AP report expired. Showing the last report.', ja: 'AP の報告が途絶えています。以下は前回の記録です' },
  '上次上报': { en: 'Last report', ja: '最終報告' },
  'AP 未报告无线接口': { en: 'The AP reported no wireless interfaces', ja: 'AP から無線インターフェースの報告はありません' },
  '{count} 台关联设备': { en: 'Associated devices: {count}', ja: '接続端末 {count} 台' },
  '{count} 分钟': { en: '{count} min', ja: '{count} 分' },
}
