// Serving-network operator name shared by the overview and metrics pages.
// A reported name is only used for the PLMN it was reported with (the native
// RIL already checks the name's MCC/MNC against registration), and a proven
// name is remembered as metadata for that PLMN and modem generation only.
// Unknown PLMNs keep their numeric code; SIM/home identity is never used here.
export interface OperatorIdentity {
  plmn?: unknown
  mcc?: unknown
  mnc?: unknown
  name?: unknown
}
export interface OperatorSource extends OperatorIdentity {
  generation?: string | null
  stamp?: number
}

const text = (value: unknown): string | null => {
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  return typeof value === 'string' && value.trim() ? value.trim() : null
}
const digits = (value: unknown): string | null => {
  const value_ = text(value)
  return value_ && /^\d{5,6}$/.test(value_) ? value_ : null
}

export function operatorPlmn(source: OperatorIdentity | null | undefined): string | null {
  if (!source) return null
  const reported = digits(source.plmn)
  if (reported) return reported
  const numericName = digits(source.name)
  if (numericName) return numericName
  const mcc = text(source.mcc), mnc = text(source.mnc)
  return mcc && mnc && /^\d{3}$/.test(mcc) && /^\d{2,3}$/.test(mnc) ? mcc + mnc : null
}

// Only the PLMN proven on this board is mapped by default. Other operators are
// named from their own same-PLMN registration sample; an unnamed PLMN keeps
// its digits instead of borrowing another operator's name.
const proven: Record<string, string> = { '46001': '中国联通' }
const names = new Map<string, string>()
let namesGeneration: string | null = null
const nameKey = (generation: string, plmn: string) => generation + '\u0000' + plmn

function remember(generation: string | null | undefined, plmn: string | null, name: string) {
  if (!generation || !plmn) return
  if (namesGeneration !== generation) { names.clear(); namesGeneration = generation }
  if (names.size >= 8 && !names.has(nameKey(generation, plmn))) names.delete(names.keys().next().value!)
  names.set(nameKey(generation, plmn), name)
}

// The freshest source that actually names a PLMN owns the current identity; a
// source without a PLMN cannot replace it. With no PLMN anywhere, the freshest
// current registration still provides its own reported name.
export function operatorServing(sources: (OperatorSource | null | undefined)[]): OperatorSource | null {
  const list = sources.filter((source): source is OperatorSource => !!source)
    .sort((a, b) => (b.stamp ?? 0) - (a.stamp ?? 0))
  return list.find(source => operatorPlmn(source) !== null) ?? list[0] ?? null
}

// A name is metadata for the serving PLMN; it never restores an old
// registration state. The caller passes the current serving identity first.
export function operatorDisplay(serving: OperatorSource | null | undefined,
  ...candidates: (OperatorSource | null | undefined)[]): string {
  // The serving source alone owns the current PLMN. A candidate may supply a
  // verified name for that PLMN, but never define or replace the identity.
  const sources = [serving, ...candidates].filter((source): source is OperatorSource => !!source)
  const anchor = serving ?? null
  const plmn = operatorPlmn(anchor)
  if (!plmn) {
    // No PLMN to anchor the name; only the serving sample's own name is safe.
    const own = text(serving?.name)
    return own && !digits(own) ? own : '—'
  }
  const generation = anchor?.generation ?? null
  // A generation change invalidates remembered names even before a new name
  // arrives; a later return to the old generation must not resurrect them.
  if (generation && namesGeneration !== generation) { names.clear(); namesGeneration = generation }
  for (const source of sources) {
    const name = text(source.name)
    if (!name || digits(name)) continue
    if (source.generation && generation && source.generation !== generation) continue
    const own = operatorPlmn(source)
    if (own && own !== plmn) continue
    // An unnamed candidate cannot be attributed to the serving PLMN.
    if (!own && source !== anchor) continue
    remember(generation, plmn, name)
    return name
  }
  if (generation) {
    const cached = names.get(nameKey(generation, plmn))
    if (cached) return cached
  }
  return proven[plmn] ?? plmn
}

// Test isolation only; production keeps the per-generation name metadata.
export function resetOperatorNames() {
  names.clear()
  namesGeneration = null
}
