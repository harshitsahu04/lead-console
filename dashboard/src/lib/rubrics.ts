import type { Lead, SignalId, Verdict } from './types'

/** The scoring weights, the same as backend/leaddesk/rubrics.py. The backend sends verdicts; the score is worked out here. */
export const SIGNALS: { id: SignalId; label: string; weight: number }[] = [
  { id: 'enterprise', label: 'Enterprise buyers', weight: 25 },
  { id: 'compliance', label: 'Compliance under way', weight: 25 },
  { id: 'growth', label: 'Growth', weight: 15 },
  { id: 'certGap', label: 'Certification need', weight: 15 },
  { id: 'sensitive', label: 'Sensitive data', weight: 10 },
  { id: 'cloud', label: 'Cloud stack', weight: 10 },
]
const SHARE: Record<Verdict, number> = { strong: 1, partial: 0.5, none: 0 }
export const points = (weight: number, verdict: Verdict) => Math.floor(weight * SHARE[verdict] + 0.5)
export const score = (lead: Lead) => SIGNALS.reduce((sum, s) => sum + points(s.weight, lead.signals[s.id]?.verdict ?? 'none'), 0)

export type Band = 'qualify' | 'review' | 'drop'
export const bandOf = (n: number): Band => (n >= 70 ? 'qualify' : n >= 40 ? 'review' : 'drop')
/** A company the ICP rules leave out is no fit whatever its score. */
export const bandFor = (lead: Lead): Band => (lead.icp?.fit === false ? 'drop' : bandOf(score(lead)))
export const BAND: Record<Band, string> = { qualify: 'Qualified', review: 'Borderline', drop: 'Not a fit' }
