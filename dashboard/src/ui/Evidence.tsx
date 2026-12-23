import { points, SIGNALS } from '@/lib/rubrics'
import type { Lead } from '@/lib/types'
import { Out } from './kit'

const WORD = { strong: 'Strong', partial: 'Partial', none: 'Not found' }
/** The six signals behind a score, each with its points, the words that earned them and the page they're on. */
export const Evidence = ({ lead }: { lead: Lead }) => (
  <ul className="evidence">
    {SIGNALS.map((s) => {
      const e = lead.signals[s.id]
      const v = e?.verdict ?? 'none'
      return (
        <li key={s.id} className={`ev-${v}`}>
          <span className="ev-top"><span>{s.label}</span><span className="note">{WORD[v]}, {points(s.weight, v)} of {s.weight}</span></span>
          {e?.evidence && <blockquote>{e.evidence} {e.source && <Out href={e.source}>Source</Out>}</blockquote>}
        </li>
      )
    })}
  </ul>
)
