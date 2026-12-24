import assert from 'node:assert/strict'
import test from 'node:test'
import { describe, parseChanges, sameChanges } from '../src/uciChanges.ts'

test('preserves section removals, order, renames and differing edits to the same option', () => {
  const wrap = (entries: unknown[]) => parseChanges({changes: {network: entries}})
  const changes = wrap([['remove','old'],['order','wan',3],['rename','old','new'],['set','wan','apn','a']])
  assert.equal(changes.length, 4)
  assert.equal(sameChanges(changes, wrap([['set','wan','apn','a']])), false)
  assert.equal(sameChanges(wrap([['set','wan','apn','a']]), wrap([['set','wan','apn','b']])), false)
})

test('masks credential, phone number and unknown configuration values in the review', () => {
  const data = parseChanges({changes: {network: [['set','wan','password','private'],['set','wan','apn','internet']],
    rg500l: [['set','quota','alert_number','private']], wireless: [['set','default_radio0','key','private']]}})
  assert.equal(describe(data)[1].value, 'internet')
  assert.equal(JSON.stringify(describe(data)).includes('private'), false)
})

test('unreadable drafts never look like an empty session', () => {
  for (const value of [null, {}, {changes: []}, {changes: {network: 'garbage'}}, {changes: {network: [['bogus','wan']]}}])
    assert.throws(() => parseChanges(value))
  assert.deepEqual(parseChanges({changes: {}}), [])
})
