import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { expect, test } from 'vitest'
import { readEvents } from './api'
import { byWeek, contactTrouble, countedTalks, groups, hasReplied, journey, leadStatus, meetings, results, weeks } from './desk'
import { pieces, shareChanged } from './diff'
import { safeLink } from './format'
import { bandOf, points, score, SIGNALS } from './rubrics'
import type { Lead, Review, SignalId, Talk, Verdict } from './types'

const lead = (id: string, v: Verdict[], more: Partial<Lead> = {}): Lead => ({
  id, company: id, domain: `${id}.example`, sector: 'x', stage: 'Series A', fundedOn: '2026-12-01', fundingSource: 'x', headcount: null, oneLiner: '', certified: false, fetches: [],
  contact: { name: 'A B', title: 'CTO', email: 'a@b.example', rung: 3 }, draft: { subject: 's', body: 'b', hook: 'h' },
  signals: Object.fromEntries(SIGNALS.map((s, i) => [s.id, { verdict: v[i] }])) as Record<SignalId, { verdict: Verdict }>, ...more,
})
const ALL: Verdict[] = Array(6).fill('strong')
const talk = (leadId: string, more: Partial<Talk> = {}): Talk => ({
  leadId, company: leadId, contact: 'A B', title: 'CTO', to: 't@x.example', test: true, subject: 's', approvedAt: '2026-12-16T10:00:00Z', status: 'waiting', needs: '', meeting: null,
  state: { reply_status: 'no_reply', calendar_checked: false, times_proposed: [], reply_round: 0, meeting_status: 'unscheduled', crm_logged: false }, messages: [{ from: 'us', text: 'hi', at: '2026-12-16T10:00:00Z' }], ...more,
})
const them = { from: 'them' as const, text: 'yes', at: '2026-12-17T10:00:00Z' }

test('score rounds each half up, as the backend does', () => {
  expect(points(25, 'partial')).toBe(13)
  expect(score(lead('a', ALL))).toBe(100)
  expect(score(lead('a', ['partial', 'strong', 'partial', 'none', 'none', 'none']))).toBe(46)
  expect([39, 40, 69, 70].map(bandOf)).toEqual(['drop', 'review', 'review', 'qualify'])
})

// The backend's own functions, asked the same questions. Skipped where Python isn't there.
const PY = ['../backend/.venv/bin/python', process.env.BACKEND_PYTHON ?? ''].find((p) => p && existsSync(p))
test.skipIf(!PY)('score and share of words changed match the Python code', () => {
  const V: Verdict[] = ['strong', 'partial', 'none']
  const mixes = Array.from({ length: 729 }, (_, n) => SIGNALS.map((_, i) => V[Math.floor(n / 3 ** i) % 3]))
  const texts = [['Hi Kavya, a b c', 'Hi Kavya, a c d'], ['', ''], ['one', ''], ["we don't know", 'We do not know!'], ['Résumé für São Paulo', 'resume for São Paulo'], ['a_b c', 'a b c'], ['same same', 'same']]
  const code = 'import sys,json\nfrom leaddesk import rubrics as r\nfrom leaddesk.drafts.reviews import share_changed as s\nd=json.load(sys.stdin)\nprint(json.dumps([[r.score({k:{"verdict":v} for k,v in zip(d["ids"],m)}) for m in d["mixes"]],[s(*t) for t in d["texts"]]]))'
  const [scores, shares] = JSON.parse(execFileSync(PY!, ['-c', code], { cwd: '../backend', input: JSON.stringify({ ids: SIGNALS.map((s) => s.id), mixes, texts }) }).toString())
  expect(mixes.map((m) => score(lead('x', m)))).toEqual(scores)
  expect(texts.map(([a, b]) => shareChanged(a, b))).toEqual(shares)
})

test('a comparison keeps both texts whole', () => {
  const a = 'Hi A,\n\nWe saw your site and the role.\n\nBye'
  const b = 'Hi A,\n\nYour open role and the audit made me write.\n\nBye'
  const p = pieces(a, b)
  expect(p.filter((x) => x.kind !== 'new').map((x) => x.text).join('')).toBe(a)
  expect(p.filter((x) => x.kind !== 'gone').map((x) => x.text).join('')).toBe(b)
  expect(p.length).toBeLessThanOrEqual(5)
})

test('where a lead stands', () => {
  const l = lead('a', ALL)
  const no = { action: 'rejected' } as Review
  expect(leadStatus(l, undefined, undefined)).toBe('draft')
  expect(leadStatus(l, talk('a', { status: 'failed' }), undefined)).toBe('failed')
  expect(leadStatus(l, undefined, no)).toBe('rejected')
  expect(leadStatus(l, talk('a', { status: 'needs_you' }), undefined)).toBe('needs_you')
  expect(leadStatus(lead('a', ALL, { contact: null, draft: undefined }), undefined, undefined)).toBe('no_contact')
  const meeting = { start: '2026-12-20T10:00:00Z', end: '2026-12-20T10:15:00Z', label: '' }
  expect(leadStatus(l, talk('a', { status: 'booked', meeting }), undefined, Date.parse('2026-12-21T00:00:00Z'))).toBe('met')
})

test('an out-of-office mail is not a reply', () => {
  const auto = talk('a', { messages: [...talk('a').messages, them, { from: 'step', text: 'Automatic reply, ignored', at: them.at }] })
  expect(hasReplied(auto)).toBe(false)
  expect(hasReplied({ ...auto, messages: [...auto.messages, them] })).toBe(true)
})

test('results leave out failed sends, and test emails once there are real ones', () => {
  const items = [talk('a'), talk('b', { status: 'failed' }), talk('c', { messages: [...talk('c').messages, them] }), talk('d', { delivery: 'bounced', status: 'needs_you' })]
  expect(countedTalks(items)).toMatchObject({ test: true, talks: [{ leadId: 'a' }, { leadId: 'c' }, { leadId: 'd' }] })
  expect(results(countedTalks(items).talks)).toEqual({ sent: 3, delivered: 2, replied: 1, interested: 0, booked: 0 })
  expect(countedTalks([...items, talk('e', { test: false })])).toMatchObject({ test: false, talks: [{ leadId: 'e' }] })
  expect(groups(items, [lead('a', ALL)], 'hook').map((g) => g.name)).toContain('Unknown')
})

test('each step of the journey is part of the one before', () => {
  const steps = journey([lead('a', ALL), lead('b', ALL), lead('c', Array(6).fill('none'))], [talk('a', { messages: [...talk('a').messages, them] })])
  expect(steps.map((s) => s.n)).toEqual([3, 2, 1, 1, 0, 0])
})

test('weeks start on Monday and never skip or repeat', () => {
  const now = Date.parse('2026-12-20T12:00:00')
  const w = weeks(8, now)
  expect(new Set(w).size).toBe(8)
  expect(w.every((x) => new Date(x).getDay() === 1 && new Date(x).getHours() === 0)).toBe(true)
  expect(byWeek([talk('a')], 8, now)[7].sent).toBe(1)
})

test('meetings split at their end', () => {
  const at = (s: string) => ({ start: s, end: s, label: '' })
  const m = meetings([talk('late', { meeting: at('2026-12-25T10:00:00Z') }), talk('old', { meeting: at('2026-12-01T10:00:00Z') }), talk('soon', { meeting: at('2026-12-23T10:00:00Z') })], Date.parse('2026-12-22T00:00:00Z'))
  expect([m.ahead.map((t) => t.leadId), m.past.map((t) => t.leadId)]).toEqual([['soon', 'late'], ['old']])
})

test('stream events that arrive in pieces', () => {
  const first = readEvents('event: outreach\ndata: {"a":1}\n\n: still here\n\nevent: prob')
  expect(first).toEqual({ events: [['outreach', '{"a":1}']], rest: 'event: prob' })
  expect(readEvents(`${first.rest}lem\ndata: "x"\n\n`).events).toEqual([['problem', '"x"']])
})

test('only web addresses become links', () => {
  expect(safeLink('https://a.example')).toBe('https://a.example')
  expect(safeLink('javascript:alert(1)')).toBeUndefined()
})

test('a refused provider is told apart from finding nobody', () => {
  const note = (contactNote: string) => contactTrouble(lead('a', ALL, { contactNote }))
  expect(note('Apollo answered 403. Contact not looked up.')).toBe('Apollo answered 403.')
  expect(note('Apollo answered 403 (this key may not search people: it needs a master key and an Apollo plan with API access). Contact not looked up.')).toMatch(/^Apollo answered 403 .*access\)\.$/)
  expect(note('No one on the ladder in Hunter: human triage.')).toBe('')
})
