/** Everything the screens show that the backend doesn't send as such, worked out from its records. */
import { bandFor } from './rubrics'
import type { Lead, Message, Outreach, Review, Run, Stance, Talk } from './types'

export type LeadStatus = 'needs_you' | 'draft' | 'failed' | 'sending' | 'waiting' | 'booked' | 'met' | 'closed' | 'rejected' | 'no_contact' | 'borderline' | 'drop'
export const LEAD_STATUS: Record<LeadStatus, { label: string; tone: Tone }> = {
  needs_you: { label: 'Needs you', tone: 'alert' },
  draft: { label: 'Draft to approve', tone: 'gold' },
  failed: { label: 'Not sent', tone: 'bad' },
  sending: { label: 'Sending', tone: 'plain' },
  waiting: { label: 'In conversation', tone: 'plain' },
  booked: { label: 'Meeting booked', tone: 'good' },
  met: { label: 'Meeting passed', tone: 'good' },
  closed: { label: 'Closed', tone: 'quiet' },
  rejected: { label: 'Draft rejected', tone: 'quiet' },
  no_contact: { label: 'Find a contact', tone: 'plain' },
  borderline: { label: 'Borderline', tone: 'quiet' },
  drop: { label: 'Not a fit', tone: 'quiet' },
}
export type Tone = 'alert' | 'gold' | 'bad' | 'good' | 'plain' | 'quiet'

export function leadStatus(lead: Lead, talk: Talk | undefined, review: Review | undefined, now = Date.now()): LeadStatus {
  if (talk && talk.status !== 'failed') return talk.status === 'booked' && talk.meeting && Date.parse(talk.meeting.end) < now ? 'met' : talk.status
  if (review?.action === 'rejected') return 'rejected'
  if (talk?.status === 'failed') return 'failed'
  const band = bandFor(lead)
  if (lead.icp?.fit !== false && lead.draft && lead.contact?.email) return 'draft'
  return band === 'drop' ? 'drop' : band === 'review' ? 'borderline' : 'no_contact'
}

const AUTO = /^Automatic reply/
/** What a person wrote back, without out-of-office mails: the backend notes each of those right after it. */
export const realReplies = (t: Talk) => t.messages.filter((m) => m.from === 'them').length - t.messages.filter((m) => m.from === 'step' && AUTO.test(m.text)).length
export const hasReplied = (t: Talk) => realReplies(t) > 0
export const isInterested = (t: Talk) => t.state.reply_status === 'interested' || !!t.meeting
export const isUndelivered = (t: Talk) => !!t.delivery
export const wasSent = (t: Talk) => t.status !== 'failed' && t.status !== 'sending'

/** Results count real emails once there are any; until then the test ones, and the screen says so. */
export function countedTalks(items: Talk[]): { talks: Talk[]; test: boolean } {
  const sent = items.filter(wasSent)
  const real = sent.filter((t) => !t.test)
  return real.length ? { talks: real, test: false } : { talks: sent, test: sent.length > 0 }
}

export function results(talks: Talk[]) {
  const n = (f: (t: Talk) => boolean) => talks.filter(f).length
  return { sent: talks.length, delivered: n((t) => !isUndelivered(t)), replied: n(hasReplied), interested: n(isInterested), booked: n((t) => !!t.meeting) }
}

export function meetings(items: Talk[], now = Date.now()) {
  const all = items.filter((t) => t.meeting).sort((a, b) => Date.parse(a.meeting!.start) - Date.parse(b.meeting!.start))
  return { ahead: all.filter((t) => Date.parse(t.meeting!.end) >= now), past: all.filter((t) => Date.parse(t.meeting!.end) < now).reverse() }
}

/** How far every lead got. Each step counts the leads that reached it, whatever happened to them later. */
export function journey(leads: Lead[], items: Talk[]) {
  const talks = new Map(items.filter(wasSent).map((t) => [t.leadId, t]))
  const mailed = leads.filter((l) => talks.has(l.id)).map((l) => talks.get(l.id)!)
  return [
    { label: 'Found', n: leads.length },
    { label: 'Qualified', n: leads.filter((l) => bandFor(l) === 'qualify').length },
    { label: 'Emailed', n: mailed.length },
    { label: 'Replied', n: mailed.filter(hasReplied).length },
    { label: 'Interested', n: mailed.filter(isInterested).length },
    { label: 'Meeting booked', n: mailed.filter((t) => t.meeting).length },
  ]
}

export interface Event { at: string; who: string; what: string; leadId?: string; tone: Tone }
export function activity(o: Outreach, reviews: Review[], runs: Run[]): Event[] {
  const out: Event[] = []
  for (const t of o.items) {
    let first = true
    for (const m of t.messages) {
      const base = { at: m.at, who: t.company, leadId: t.leadId }
      if (m.from === 'us') {
        out.push({ ...base, what: first ? `Email sent${t.run ? ' by the run' : ''}` : 'Follow-up sent', tone: 'plain' })
        first = false
      } else if (m.from === 'them') out.push({ ...base, what: `${t.contact} wrote back`, tone: 'gold' })
      else out.push({ ...base, what: m.text, tone: /^Booked/.test(m.text) ? 'good' : 'quiet' })
    }
  }
  for (const r of reviews) if (r.action === 'rejected') out.push({ at: r.at, who: r.company, what: 'Draft rejected', leadId: r.id, tone: 'quiet' })
  for (const r of runs) if (r.finishedAt) out.push({ at: r.finishedAt, who: `Search ${r.id}`, what: r.status === 'failed' ? `Failed: ${r.error ?? 'no reason given'}` : `Saved ${r.stats.saved ?? 0} companies, ${r.stats.fit ?? 0} ready to email`, tone: r.status === 'failed' ? 'bad' : 'quiet' })
  // Reversed first, so that events of the same second are newest first too.
  return out.reverse().sort((a, b) => Date.parse(b.at) - Date.parse(a.at))
}

const DAY = 86_400_000
/** Monday of the week a moment falls in, in the reader's own time zone. */
export function weekStart(at: number): number {
  const d = new Date(at)
  d.setHours(0, 0, 0, 0)
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7))
  return d.getTime()
}
/** The last `n` weeks, oldest first, empty ones included. */
export function weeks(n: number, now = Date.now()): number[] {
  return Array.from({ length: n }, (_, i) => weekStart(weekStart(now) - (n - 1 - i) * 7 * DAY + DAY / 2))
}
export const byWeek = (talks: Talk[], n = 8, now = Date.now()) => weeks(n, now).map((w) => {
  const these = talks.filter((t) => weekStart(Date.parse(t.approvedAt)) === w)
  return { week: w, sent: these.length, replied: these.filter(hasReplied).length }
})

export const ENOUGH = 10 // emails per group before two groups are worth comparing
export type GroupBy = 'hook' | 'role' | 'stage' | 'sector'
export function groups(talks: Talk[], leads: Lead[], by: GroupBy) {
  const lead = new Map(leads.map((l) => [l.id, l]))
  const out = new Map<string, { name: string; sent: number; replied: number; booked: number }>()
  for (const t of talks) {
    const l = lead.get(t.leadId)
    const name = (by === 'role' ? t.title : by === 'hook' ? l?.draft?.hook : l?.[by]) || 'Unknown'
    const g = out.get(name) ?? { name, sent: 0, replied: 0, booked: 0 }
    g.sent++
    g.replied += +hasReplied(t)
    g.booked += +!!t.meeting
    out.set(name, g)
  }
  return [...out.values()].sort((a, b) => b.sent - a.sent || b.replied - a.replied || a.name.localeCompare(b.name))
}

/** What the agent makes of a conversation, from the state the backend saved. */
export function reading(t: Talk): { stance: string; tone: Tone; next: string } {
  const stance = isUndelivered(t) ? 'Never arrived' : t.state.reply_status === 'interested' || t.meeting ? 'Interested' : t.state.reply_status === 'not_interested' ? 'Not interested' : hasReplied(t) ? 'Replied, intent not clear' : 'No reply yet'
  const tone: Tone = stance === 'Interested' ? 'good' : stance === 'Never arrived' ? 'bad' : 'quiet'
  const next = t.status === 'needs_you' ? 'Waiting for you'
    : t.status === 'booked' ? (t.meeting && Date.parse(t.meeting.end) < Date.now() ? 'Meeting has passed' : 'Meeting is on the calendar')
    : t.status === 'closed' ? 'Closed, nothing more to do'
    : t.status === 'failed' ? 'Send again from Drafts'
    : t.state.meeting_status === 'pending_confirmation' ? 'Waiting for them to pick a time' : 'Waiting for their reply'
  return { stance, tone, next }
}

export function learning(reviews: Review[]) {
  const n = reviews.length
  const count = (a: Review['action']) => reviews.filter((r) => r.action === a).length
  const labels = new Map<string, number>()
  for (const r of reviews) for (const c of r.changes ?? []) labels.set(c.label, (labels.get(c.label) ?? 0) + 1)
  return { n, approved: count('approved'), edited: count('edited'), rejected: count('rejected'), share: n ? Math.round(reviews.reduce((s, r) => s + r.share, 0) / n) : 0, labels: [...labels].sort((a, b) => b[1] - a[1]) }
}

/** The part of a lead's contact note that says a provider refused or didn't answer; '' when it simply knew nobody. */
export const contactTrouble = (l: Lead) => /(?:Apollo|Hunter) (?:answered|didn't answer).*?\.(?= [A-Z]|$)/.exec(l.contactNote ?? '')?.[0] ?? ''

/** How much of each draft a person changed before it went out: 0 untouched, 1 all different. */
export const draftShares = (reviews: Review[]) => reviews.filter((r) => r.action !== 'rejected').map((r) => r.share / 100)

// --- the Live results page ---

/** In order: the disagreement score is a distance along this line. */
export const STANCES: { id: Stance; label: string; tone: Tone }[] = [
  { id: 'interested', label: 'Interested', tone: 'good' },
  { id: 'needs_more_info', label: 'Needs more info', tone: 'gold' },
  { id: 'hesitant', label: 'Hesitant', tone: 'plain' },
  { id: 'not_interested', label: 'Not interested', tone: 'bad' },
]
export const stance = (id: Stance) => STANCES.find((s) => s.id === id)!

const isAuto = (after?: Message) => after?.from === 'step' && AUTO.test(after.text)
export interface Reply { talk: Talk; m: Message }
/** What people wrote back, oldest first, without automatic replies. */
export const replies = (talks: Talk[]): Reply[] =>
  talks.flatMap((talk) => talk.messages.filter((m, i) => m.from === 'them' && !isAuto(talk.messages[i + 1])).map((m) => ({ talk, m }))).sort((a, b) => Date.parse(a.m.at) - Date.parse(b.m.at))

const TOO_LONG = 60 * 60_000
/** Milliseconds from each reply to the agent's answer. A person's answer doesn't count: that follows a hand-over, or takes over an hour. */
export function answerTimes(talks: Talk[]): number[] {
  const out: number[] = []
  for (const t of talks) {
    let since = 0
    for (const m of t.messages) {
      if (m.from === 'them') since = Date.parse(m.at)
      else if (m.from === 'step') { if (AUTO.test(m.text) || /^(Handed|You )/.test(m.text)) since = 0 }
      else if (since) { const took = Date.parse(m.at) - since; if (took >= 0 && took < TOO_LONG) out.push(took); since = 0 }
    }
  }
  return out
}
export const mean = (all: number[]) => (all.length ? all.reduce((a, b) => a + b, 0) / all.length : null)

export interface LogLine { at: string; talk: Talk; strong?: string; text: string; tone: Tone }
/** What the agent did, newest first, including when it chose to stay silent. */
export function actionLog(talks: Talk[]): LogLine[] {
  const out: LogLine[] = []
  for (const talk of talks) {
    const to = talk.company
    let first = true
    talk.messages.forEach((m, i) => {
      const add = (at: string, text: string, tone: Tone = 'quiet', strong?: string) => out.push({ at, talk, text, tone, strong })
      if (m.from === 'us') {
        add(m.at, first ? `Sent the first email to ${to}` : `Replied to ${to}`, 'plain')
        first = false
      } else if (m.from === 'them') {
        if (isAuto(talk.messages[i + 1])) return
        add(m.at, `${talk.contact} at ${to} replied`, 'gold')
        if (m.reading?.label) add(m.reading.at, `Read the reply from ${to}: ${stance(m.reading.label).label.toLowerCase()}`)
      } else if (/^Not interested:/.test(m.text)) add(m.at, ` to ${to}: a clear no`, 'bad', 'Deliberately did not reply')
      else if (/^No answer needed:/.test(m.text)) add(m.at, ` to ${to}: ${m.text.slice(18).trim()}`, 'quiet', 'Deliberately did not reply')
      else add(m.at, `${m.text} (${to})`, /^Booked/.test(m.text) ? 'good' : 'quiet')
    })
  }
  return out.reverse().sort((a, b) => Date.parse(b.at) - Date.parse(a.at))
}

export function inviteState(t: Talk): { label: string; tone: Tone } {
  const said = t.messages.filter((m) => m.from === 'step').map((m) => m.text)
  if (said.some((s) => s.startsWith('They declined'))) return { label: 'Declined', tone: 'bad' }
  if (said.some((s) => s.startsWith('They accepted'))) return { label: 'Accepted', tone: 'good' }
  return { label: 'Sent', tone: 'good' }
}

/** The text cut around the quote, so it can be marked; null when it isn't there. Line breaks, case and curly quotes may differ. */
export function around(text: string, quote?: string): [string, string, string] | null {
  if (!quote) return null
  const words = quote.trim().split(/\s+/).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/'/g, "['\u2018\u2019]").replace(/"/g, '["\u201c\u201d]'))
  const hit = new RegExp(words.join('\\s+'), 'i').exec(text)
  return hit ? [text.slice(0, hit.index), hit[0], text.slice(hit.index + hit[0].length)] : null
}
