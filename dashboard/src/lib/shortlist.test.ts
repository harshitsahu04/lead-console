import { expect, test } from 'vitest'
import { SIGNALS } from './rubrics'
import { checks, dropped, plainReason, readLine, scraped, whyLead } from './shortlist'
import type { Lead, Run, SignalId, Verdict } from './types'

const lead = (company: string, v: Verdict[], more: Partial<Lead> = {}): Lead => ({
  id: company, company, domain: 'a.example', sector: 'x', stage: 'Series A', fundedOn: '2026-12-01', fundingSource: 'x', headcount: null, oneLiner: '', certified: false, fetches: [], contact: null,
  signals: Object.fromEntries(SIGNALS.map((s, i) => [s.id, { verdict: v[i] }])) as Record<SignalId, { verdict: Verdict }>, icp: { fit: true, reason: 'size not found, so not checked' }, ...more,
})
const run = (id: number, log: string[]): Run => ({ id, status: 'done', startedAt: `2026-12-2${id}T10:00:00Z`, finishedAt: null, error: null, stats: {}, log })

// Lines as real searches wrote them.
test('reads the companies a search dropped, and nothing else', () => {
  expect(readLine('08:42:53 Shortlist: dropped Rogo (round is series e): Rogo raises USD 400 mln Series E as ARR tops USD 100 mln')).toEqual({ company: 'Rogo', step: 'news', why: 'Its round is Series E, and only Series A to C counts', headline: 'Rogo raises USD 400 mln Series E as ARR tops USD 100 mln' })
  expect(readLine('08:42:55 DALPHA (dalphaai.com): homepage shows no business buyer, skipped')).toMatchObject({ company: 'DALPHA', step: 'website', domain: 'dalphaai.com' })
  expect(readLine("08:43:12 Everful: couldn't confirm its website, skipped")).toMatchObject({ company: 'Everful', step: 'website' })
  expect(readLine("08:42:59 Reonic: https://reonic.com couldn't be read (answered 404), skipped")).toMatchObject({ company: 'Reonic', domain: 'reonic.com', why: expect.stringContaining('answered 404') })
  for (const other of ['08:42:59 Every: https://every.io/security skipped (answered 404)', '08:43:03 Every (every.io): 52, review', '08:42:53 Shortlist: 4 new Series A to C companies', '08:43:44 Run finished']) expect(readLine(other)).toBeNull()
})

test('reasons are said in full, and an unknown one is kept', () => {
  expect(plainReason('round size $4000M is outside A to C')).toBe('Raised $4,000M, outside the usual Series A to C range of $2M to $120M')
  expect(plainReason('round is ipo')).toContain('IPO')
  expect(plainReason('round is pre-seriesa')).toContain('Pre-Series A,')
  expect(plainReason('something new')).toBe('Something new')
})

test('each dropped company is listed once, by its newest search, and not when it was saved after all', () => {
  const old = run(1, ['10:00:00 Shortlist: dropped Acme Labs (round is seed): a', '10:00:00 Shortlist: dropped Saved (round is seed): b', "10:00:00 Sequoia-backed Saved: couldn't confirm its website, skipped"])
  const now = run(2, ['10:00:00 Shortlist: dropped Acme (round is series d): c'])
  expect(dropped([old, now], [{ company: 'saved' }]).map((d) => [d.company, d.run])).toEqual([['Acme', 2]])
})

test('the sentence says what counted, what was missing, or which rule left it out', () => {
  expect(whyLead(lead('a', ['strong', 'strong', 'strong', 'strong', 'none', 'none']))).toBe('Strong on enterprise buyers, compliance under way, growth and certification need')
  expect(whyLead(lead('a', ['strong', 'none', 'strong', 'none', 'strong', 'strong']))).toBe('10 points short. Strong on enterprise buyers, growth, sensitive data and cloud stack, but nothing found on compliance under way and certification need')
  expect(whyLead(lead('a', Array(6).fill('none')))).toBe('70 points short. No evidence for any signal')
  expect(whyLead(lead('a', Array(6).fill('strong'), { icp: { fit: false, reason: 'not B2B SaaS' } }))).toBe('Left out by the fit rules: not B2B SaaS')
})

test('an unknown size is shown as not checked, never as passed', () => {
  const state = (l: Lead) => Object.fromEntries(checks(l).map((c) => [c.label, c.state]))
  const all: Verdict[] = Array(6).fill('strong')
  expect(state(lead('a', all))['About 50 to 200 people']).toBe('unknown')
  expect(state(lead('a', all, { headcount: 600, icp: { fit: false, reason: '600 people, far outside 50 to 200' } }))['About 50 to 200 people']).toBe('no')
  expect(state(lead('a', all, { certified: true, icp: { fit: false, reason: 'already certified' } })).Certificate).toBe('no')
  expect(state(lead('a', all, { certified: true })).Certificate).toBe('yes')
})

test('one search lists the companies it opened, each once, with how it ended', () => {
  const got = scraped([
    '20:04:41 Shortlist: dropped Knit Health (round is seed): x', '20:04:41 Rox: opening its website', '20:04:41 Zus Health: opening its website', '20:04:42 Slow: opening its website',
    '20:04:43 Zus Health: https://zushealth.com/security skipped (answered 404)', '20:04:44 Zus Health (zushealth.com): 39, drop', '20:05:05 Rox (rox.com): 71, qualify',
    "20:05:06 Sequoia-backed Rox: couldn't confirm its website, skipped", '20:05:06 Broken: failed, skipped (ValueError: x (y))', '20:05:07 Run finished',
  ])
  expect(got.map((c) => [c.company, c.state, c.score])).toEqual([['Rox', 'scored', 71], ['Zus Health', 'scored', 39], ['Slow', 'reading', undefined], ['Broken', 'skipped', undefined]])
})
