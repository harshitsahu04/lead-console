/** Why each company was chosen or not: the saved ones from their signals, the ones dropped earlier from the log each search keeps. */
import { bandFor, score, SIGNALS, type Band } from './rubrics'
import type { Lead, Run } from './types'

const QUALIFIES = 70

/** A company that never got a score: the news story or its website ruled it out. */
export interface Dropped { id: string; company: string; step: 'news' | 'website'; why: string; headline?: string; domain?: string; at: string; run: number }

/** The same key as norm_name in backend/leaddesk/pipeline/feeds.py, so a company saved later isn't listed as dropped too.
 *  Headlines such as "Sequoia-backed Rox raises" leave the investor in the name, so that goes first. */
export const nameKey = (name: string) => name.toLowerCase().replace(/^.+-backed\s+/, '').replace(/\b(inc|ltd|pvt|private|limited|technologies|technology|labs|hq)\b/g, ' ').replace(/[^a-z0-9]+/g, '')

const title = (s: string) => s.replace(/series([a-f])\b/, 'series $1').replace(/(^|[\s-])([a-z])/g, (_, a: string, b: string) => a + b.toUpperCase()).replace(/\bIpo\b/, 'IPO')
/** The backend's reason, said in full. One it doesn't know is shown as it came. */
export function plainReason(raw: string): string {
  const size = /^round size \$(\d+)M is outside A to C$/.exec(raw)
  if (size) return `Raised $${Number(size[1]).toLocaleString('en-US')}M, outside the usual Series A to C range of $2M to $120M`
  const round = /^round is (.+)$/.exec(raw)
  if (round) return `Its round is ${title(round[1])}, and only Series A to C counts`
  const known: Record<string, string> = {
    'an investor or fund, not a company': 'Reads like an investor or a fund, not a software company',
    'consumer business': 'Sells to consumers, not businesses',
    'no sign of a tech or software business': 'The story doesn\'t mention software or technology',
    'no round named and no amount in the A to C range': 'The story names no round and no amount in the Series A to C range',
  }
  return known[raw] ?? raw.charAt(0).toUpperCase() + raw.slice(1)
}

type Found = Pick<Dropped, 'company' | 'step' | 'why' | 'headline' | 'domain'>
/** One line of a search's log, as written in backend/leaddesk/pipeline/feeds.py and pipeline.py. Null when it isn't about a dropped company. */
export function readLine(line: string): Found | null {
  const text = line.replace(/^\d\d:\d\d:\d\d /, '')
  let m = /^Shortlist: dropped (.+?) \((.+?)\): (.*)$/.exec(text)
  if (m) return { company: m[1], step: 'news', why: plainReason(m[2]), headline: m[3] }
  m = /^(.+?) \(([^()\s]+)\): homepage shows no business buyer, skipped$/.exec(text)
  if (m) return { company: m[1], step: 'website', why: 'Its homepage doesn\'t show that it sells to businesses', domain: m[2] }
  m = /^(.+?): couldn't confirm its website, skipped$/.exec(text)
  if (m) return { company: m[1], step: 'website', why: 'Its own website couldn\'t be confirmed' }
  m = /^(.+?): https?:\/\/(\S+) couldn't be read \((.*)\), skipped$/.exec(text)
  if (m) return { company: m[1], step: 'website', why: `Its website couldn't be read (${m[3]}), so a later search can try again`, domain: m[2] }
  m = /^(.+?): failed, skipped \(.*\)$/.exec(text)
  if (m) return { company: m[1], step: 'website', why: 'Something went wrong while it was being read, so a later search can try again' }
  return null
}

/** A company whose website one search went to: still being read, scored, or skipped with the reason. */
export interface Scraped { key: string; company: string; domain?: string; state: 'reading' | 'scored' | 'skipped'; score?: number; band?: Band; why?: string }
/** The companies one search opened websites for, in the order it got to them, each once. Stories dropped before that aren't in it. */
export function scraped(log: string[]): Scraped[] {
  const out = new Map<string, Scraped>()
  for (const line of log) {
    const text = line.replace(/^\d\d:\d\d:\d\d /, '')
    const found = readLine(line)
    let now: Omit<Scraped, 'key'> | null = null
    let m = /^(.+): opening its website$/.exec(text)
    if (m) now = { company: m[1], state: 'reading' }
    else if ((m = /^(.+) \(([^()\s]+)\): (\d+), (qualify|review|drop)$/.exec(text))) now = { company: m[1], domain: m[2], state: 'scored', score: Number(m[3]), band: m[4] as Band }
    else if (found?.step === 'website') now = { company: found.company, domain: found.domain, state: 'skipped', why: found.why }
    const key = now && nameKey(now.company)
    if (!now || !key) continue
    // The same company can be in two stories under two names. A score says more than a failed try.
    if (out.get(key)?.state === 'scored' && now.state !== 'scored') continue
    out.set(key, { ...now, key })
  }
  return [...out.values()]
}

/** Every company dropped before it got a score, newest search first, each once. */
export function dropped(runs: Pick<Run, 'id' | 'startedAt' | 'log'>[], leads: Pick<Lead, 'company'>[]): Dropped[] {
  const seen = new Set(leads.map((l) => nameKey(l.company)))
  const out: Dropped[] = []
  for (const run of [...runs].sort((a, b) => b.id - a.id)) {
    for (const line of [...(run.log ?? [])].reverse()) {
      const found = readLine(line)
      const key = found && nameKey(found.company)
      if (!found || !key || seen.has(key)) continue
      seen.add(key)
      out.push({ ...found, id: `dropped-${key}`, at: run.startedAt, run: run.id })
    }
  }
  return out
}

const list = (words: string[]) => (words.length < 2 ? words.join('') : `${words.slice(0, -1).join(', ')} and ${words.at(-1)}`)
const named = (lead: Lead, verdict: 'strong' | 'partial' | 'none') => SIGNALS.filter((s) => (lead.signals[s.id]?.verdict ?? 'none') === verdict).map((s) => s.label.toLowerCase())

/** One sentence on a scored company: what counted for it, or what held it back. */
export function whyLead(lead: Lead): string {
  if (lead.icp?.fit === false) return `Left out by the fit rules: ${lead.icp.reason}`
  const strong = named(lead, 'strong')
  const some = named(lead, 'partial')
  const missing = named(lead, 'none')
  const has = strong.length ? `Strong on ${list(strong)}` : some.length ? `Only partial evidence of ${list(some)}` : 'No evidence for any signal'
  if (bandFor(lead) === 'qualify') return has
  const short = `${QUALIFIES - score(lead)} points short`
  return missing.length && (strong.length || some.length) ? `${short}. ${has}, but nothing found on ${list(missing)}` : `${short}. ${has}`
}

export interface Check { label: string; state: 'yes' | 'no' | 'unknown'; note: string; source?: string | null }
/** The rules a scored company went through, in the order the app applies them. */
export function checks(lead: Lead): Check[] {
  const out = lead.icp?.fit === false ? lead.icp.reason : ''
  const n = score(lead)
  const size = lead.headcount ? `${lead.headcount} people` : lead.size ? (lead.size.low === lead.size.high ? `${lead.size.low} people` : `${lead.size.low} to ${lead.size.high} people`) : ''
  const sized = lead.icp?.reason.includes(' people') ? lead.icp.reason : size
  return [
    { label: 'Series A to C', state: 'yes', note: lead.stageEstimated ? `${lead.stage}, estimated from the amount raised` : lead.stage, source: lead.newsUrl },
    { label: 'Sells software to businesses', state: out === 'not B2B SaaS' ? 'no' : 'yes', note: out === 'not B2B SaaS' ? 'Its own description is aimed at consumers' : 'Its homepage shows business buyers' },
    { label: 'About 50 to 200 people', state: !size ? 'unknown' : out.includes(' people') ? 'no' : 'yes', note: size ? sized : 'Size not found, so this wasn\'t checked', source: size ? lead.size?.source : undefined },
    { label: 'Certificate', state: out === 'already certified' ? 'no' : 'yes', note: !lead.certified ? 'None seen on the pages read' : out === 'already certified' ? 'Already has SOC 2 or ISO 27001' : 'Has SOC 2 or ISO 27001, which it has to keep up' },
    { label: `Scores ${QUALIFIES} or more`, state: n >= QUALIFIES ? 'yes' : 'no', note: `${n} of 100` },
  ]
}

export const DECISION: Record<Band, string> = { qualify: 'Chosen', review: 'Borderline', drop: 'Turned down' }
