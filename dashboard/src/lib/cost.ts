/** What a search used, at each service's pay-as-you-go price. The prices are from their own pages on 23 Dec 2026, in US dollars. */
import type { Run } from './types'

export const PRICED_ON = '23 Dec 2026'
export const PAGES = { tavily: 'https://docs.tavily.com/documentation/api-credits', hunter: 'https://hunter.io/pricing', groq: 'https://console.groq.com/docs/model/openai/gpt-oss-120b' }
const TAVILY = 0.008 // a credit
const HUNTER = 0.05 // a credit: 1,000 for $50
/** Per million tokens: read, read from the cache, written. */
const GROQ: Record<string, [number, number, number]> = { 'openai/gpt-oss-120b': [0.33, 0.17, 0.71], 'openai/gpt-oss-20b': [0.17, 0.09, 0.36] }
const NEWS_SEARCHES = 6 // Tavily searches for each look at the news

export interface Cost { tavily: number; hunter: number; tokens: number; usd: { tavily: number; hunter: number; groq: number }; total: number; estimated: boolean; unpriced: string[] }

/** Searches from before 23 Dec 2026 didn't count Tavily credits, so those are worked out from the steps they did count. */
function tavilyBefore(s: Record<string, number>): number | null {
  if (!s['times/site']) return null
  const sizes = 'notIcp' in s ? (s['times/contact'] ?? 0) : 0 // company sizes are looked up since the same change that counts `notIcp`
  return NEWS_SEARCHES * (s['times/news'] ?? 0) + s['times/site'] + sizes + 2 * (s['times/research'] ?? 0)
}

/** Null when the search didn't record enough to say. */
export function costOf(run: Pick<Run, 'stats'>): Cost | null {
  const s = run.stats
  const counted = 'tavily/credits' in s
  const tavily = counted ? s['tavily/credits'] : tavilyBefore(s)
  const models = [...new Set(Object.keys(s).map((k) => /^groq\/(.+)\/(?:in|cached|out)$/.exec(k)?.[1]).filter((m) => m !== undefined))]
  if (tavily === null && !models.length && !s.hunterSearches) return null
  let groq = 0
  let tokens = 0
  const unpriced: string[] = []
  for (const m of models) {
    const [read, cached, wrote] = [s[`groq/${m}/in`] ?? 0, s[`groq/${m}/cached`] ?? 0, s[`groq/${m}/out`] ?? 0]
    tokens += read + wrote
    const price = GROQ[m]
    if (price) groq += ((read - cached) * price[0] + cached * price[1] + wrote * price[2]) / 1e6
    else unpriced.push(m)
  }
  if (s.apolloReveals) unpriced.push('Apollo')
  const usd = { tavily: (tavily ?? 0) * TAVILY, hunter: (s.hunterSearches ?? 0) * HUNTER, groq }
  return { tavily: tavily ?? 0, hunter: s.hunterSearches ?? 0, tokens, usd, total: usd.tavily + usd.hunter + usd.groq, estimated: !counted, unpriced }
}

export interface Spend { runs: number; total: number; tavily: number; hunter: number; tokens: number; usd: Cost['usd']; saved: number; ready: number; estimated: boolean; unpriced: string[] }
/** All searches whose cost is known, added up. */
export function spend(runs: Pick<Run, 'stats'>[]): Spend {
  const all: Spend = { runs: 0, total: 0, tavily: 0, hunter: 0, tokens: 0, usd: { tavily: 0, hunter: 0, groq: 0 }, saved: 0, ready: 0, estimated: false, unpriced: [] }
  for (const r of runs) {
    const c = costOf(r)
    if (!c) continue
    all.runs++
    all.total += c.total; all.tavily += c.tavily; all.hunter += c.hunter; all.tokens += c.tokens
    all.usd.tavily += c.usd.tavily; all.usd.hunter += c.usd.hunter; all.usd.groq += c.usd.groq
    all.saved += r.stats.saved ?? 0; all.ready += r.stats.fit ?? 0
    all.estimated ||= c.estimated
    all.unpriced = [...new Set([...all.unpriced, ...c.unpriced])]
  }
  return all
}

/** Cents matter here, so a small amount is never shown as nothing. */
export const dollars = (n: number) => (n > 0 && n < 0.01 ? 'under $0.01' : `$${n.toFixed(2)}`)
