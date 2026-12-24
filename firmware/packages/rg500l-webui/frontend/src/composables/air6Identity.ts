export type IdentityFields = { sn: string; mac: string; imei: string }
export function identityErrors(p: IdentityFields): Partial<IdentityFields> {
  const errors: Partial<IdentityFields> = {}
  if (!/^\d{14}$/.test(p.sn) || /^0+$/.test(p.sn)) errors.sn = '请输入 14 位数字'
  const mac = Number.parseInt(p.mac, 16), last = mac + 136
  if (!/^[0-9a-f]{12}$/i.test(p.mac) || !mac || last >= 2 ** 48 || Math.floor(mac / 2 ** 40) % 2 || Math.floor(last / 2 ** 40) % 2) errors.mac = '请输入有效的 12 位 MAC 地址'
  if (!/^\d{15}$/.test(p.imei) || /^0+$/.test(p.imei)) errors.imei = '请输入 15 位数字'
  else if ([...p.imei].reduce((sum, digit, index) => { let d = Number(digit) * (index % 2 ? 2 : 1); return sum + (d > 9 ? d - 9 : d) }, 0) % 10) errors.imei = 'IMEI 校验不通过'
  return errors
}
