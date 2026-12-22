/** The shapes the backend answers with. Kept in step with backend/leaddesk by hand. */
export type SignalId = 'enterprise' | 'compliance' | 'growth' | 'certGap' | 'sensitive' | 'cloud'
export type Verdict = 'strong' | 'partial' | 'none'

export interface Finding { kind: string; note: string; quote: string; url: string; date?: string }
export interface Contact {
  name: string
  title: string
  email: string // '' until it's revealed
  rung: number
  note?: string
  foundBy?: string
  career?: { headline?: string; roleSince?: string; previously?: string }
  research?: Finding[]
}
export interface Draft { subject: string; body: string; hook: string }
export interface Lead {
  id: string
  runId?: number
  company: string
  domain: string
  sector: string
  stage: string
  stageEstimated?: boolean
  fundedOn: string
  fundingSource: string
  newsUrl?: string | null
  headcount: number | null
  oneLiner: string
  certified: boolean
  /** The ICP rules' answer, worked out by the backend each time. Missing from an older backend. */
  icp?: { fit: boolean; reason: string }
  size?: { low: number; high: number; quote: string; source: string } | null
  signals: Record<SignalId, { verdict: Verdict; evidence?: string; source?: string }>
  contact: Contact | null
  contactNote?: string | null
  fetches: { path: string; found: string[] }[]
  draft?: Draft | null
}

/** Where a reply stands, in order from wanting to meet to a clear no. The same order as backend/leaddesk/agent/reading.py. */
export type Stance = 'interested' | 'needs_more_info' | 'hesitant' | 'not_interested'
interface Read { label: Stance; reason: string; words: string }
/** Two models' labels for one reply. Without a label it was tried and didn't work yet; without a score the second model didn't answer. */
export interface Reading extends Partial<Read> { at: string; tries: number; second?: Read; score?: number }
export interface Message { from: 'us' | 'them' | 'step'; text: string; at: string; id?: string; by?: string; reading?: Reading }
export type TalkStatus = 'sending' | 'failed' | 'waiting' | 'needs_you' | 'booked' | 'closed'
export interface Talk {
  leadId: string
  company: string
  contact: string
  title: string
  to: string
  test: boolean
  subject: string
  approvedAt: string
  status: TalkStatus
  needs: string
  state: { reply_status: 'no_reply' | 'interested' | 'not_interested'; calendar_checked: boolean; times_proposed: string[]; reply_round: number; meeting_status: 'unscheduled' | 'pending_confirmation' | 'confirmed'; crm_logged: boolean }
  messages: Message[]
  delivery?: string
  run?: number
  meeting: { start: string; end: string; label: string; meet?: string } | null
}
export interface Outreach { items: Talk[]; missing: string[]; testMode: boolean; testInbox: string; autoSend: number; sender?: string }

export interface Review {
  id: string
  company: string
  contact: string // the contact's title
  rung: number
  stage: string
  sector: string
  trigger: string
  action: 'approved' | 'edited' | 'rejected'
  before: string
  after: string
  why: string
  share: number // 0 untouched, 100 rejected
  at: string
  changes?: { label: string; note: string }[]
}
export interface Run {
  id: number
  status: 'running' | 'done' | 'failed'
  startedAt: string
  finishedAt: string | null
  error: string | null
  stats: Record<string, number>
  log?: string[]
}
