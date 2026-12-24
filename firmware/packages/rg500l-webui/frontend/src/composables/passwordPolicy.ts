export const passwordRules = (value: string) => [
  { label: '8–16 位字符', valid: Array.from(value).length >= 8 && Array.from(value).length <= 16 && !/[\x00-\x1f\x7f]/.test(value) },
  { label: '包含大写和小写英文字母', valid: /[A-Z]/.test(value) && /[a-z]/.test(value) },
  { label: '包含数字', valid: /[0-9]/.test(value) },
  { label: '包含英文符号（如 !、@、#）', valid: /[!-/:-@[-`{-~]/.test(value) },
]
export const validPassword = (value: string) => passwordRules(value).every(rule => rule.valid)
