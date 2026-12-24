import type { WifiDetails, WifiMode } from './useWifi'

export interface WifiDraft {
  details: WifiDetails
  mode: WifiMode
  members?: string[]
  selectedInterface: string
  accessInterface?: string
  baseline: string
}
// Page navigation keeps edits in memory only, including an unsubmitted password.
// Nothing is written to browser storage or to the device until Apply is pressed.
const drafts = new Map<string, WifiDraft>()
export function readWifiDraft(page: string) { return drafts.get(page) }
export function saveWifiDraft(page: string, draft: WifiDraft) { drafts.set(page, JSON.parse(JSON.stringify(draft))) }
export function clearWifiDraft(page: string) { drafts.delete(page) }
export function hasWifiDrafts() { return drafts.size > 0 }

export function clearAllWifiDrafts() { drafts.clear() }
