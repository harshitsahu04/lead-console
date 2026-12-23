import { expect, test } from 'vitest'
import { costOf, dollars, spend } from './cost'

const M = 'groq/openai/gpt-oss-120b'
test('a search that counted its use is priced from it', () => {
  const c = costOf({ stats: { 'tavily/credits': 40, hunterSearches: 4, [`${M}/in`]: 1_000_000, [`${M}/cached`]: 400_000, [`${M}/out`]: 100_000 } })!
  expect(c.usd.tavily).toBeCloseTo(0.32)
  expect(c.usd.hunter).toBeCloseTo(0.2)
  expect(c.usd.groq).toBeCloseTo(0.6 * 0.33 + 0.4 * 0.17 + 0.1 * 0.71)
  expect([c.tokens, c.estimated, c.unpriced]).toEqual([1_100_000, false, []])
})

// The numbers of real searches 1 and 5: size lookups came in between.
test('an earlier search is estimated from its steps', () => {
  expect(costOf({ stats: { 'times/news': 1, 'times/site': 18, 'times/contact': 10 } })).toMatchObject({ tavily: 24, estimated: true })
  expect(costOf({ stats: { 'times/news': 3, 'times/site': 16, 'times/contact': 6, 'times/research': 1, notIcp: 0, hunterSearches: 5 } })).toMatchObject({ tavily: 42, hunter: 5, estimated: true })
})

test('what has no known price is named, and a search with no record has no cost', () => {
  expect(costOf({ stats: { 'tavily/credits': 1, 'groq/new-model/in': 5, apolloReveals: 1 } })!.unpriced).toEqual(['new-model', 'Apollo'])
  expect(costOf({ stats: { stories: 0 } })).toBeNull()
  expect(costOf({ stats: { 'tavily/credits': 0 } })!.total).toBe(0)
})

test('totals leave out searches with no record', () => {
  const all = spend([{ stats: { 'tavily/credits': 10, saved: 4, fit: 1 } }, { stats: { saved: 9 } }])
  expect([all.runs, all.saved, all.ready, all.total.toFixed(2)]).toEqual([1, 4, 1, '0.08'])
})

test('a small amount is never shown as nothing', () => {
  expect([0, 0.004, 0.336].map(dollars)).toEqual(['$0.00', 'under $0.01', '$0.34'])
})
