import { Video } from 'lucide-react'
import { activity, journey, meetings } from '@/lib/desk'
import { ago, plural, safeLink, time, when } from '@/lib/format'
import { useDesk } from '@/state'
import { link } from '@/ui/go'
import { Card, Empty, SignalBar, Tag } from '@/ui/kit'
import { MissingContacts } from '@/ui/Contacts'
import { FindLeads } from '@/ui/SearchPanel'

export function Today() {
  const d = useDesk()
  const stuck = d.outreach.items.filter((t) => t.status === 'needs_you')
  const drafts = d.rows.filter((r) => r.status === 'draft' || r.status === 'failed').sort((a, b) => b.score - a.score)
  const { ahead } = meetings(d.outreach.items)
  const steps = journey(d.leads, d.outreach.items)
  const most = Math.max(1, steps[0].n)
  const events = activity(d.outreach, d.reviews, d.runs).slice(0, 14)
  const n = stuck.length + drafts.length

  return (
    <>
      <header className="page-head">
        <h1>{n ? `${plural(n, 'thing')} ${n === 1 ? 'needs' : 'need'} you today` : 'Nothing needs you right now'}</h1>
        <FindLeads />
      </header>

      <MissingContacts />

      <section className="card journey" aria-label="How far your leads got">
        <ol>
          {steps.map((s) => (
            <li key={s.label}>
              <span className="journey-n">{s.n}</span>
              <span className="journey-l">{s.label}</span>
              <span className="track" aria-hidden><span style={{ width: `${(s.n / most) * 100}%` }} /></span>
            </li>
          ))}
        </ol>
      </section>

      <div className="today">
        <div className="stack">
          <Card title="Conversations waiting for you" note={stuck.length || undefined}>
            {stuck.length ? (
              <ul className="rows">
                {stuck.map((t) => (
                  <li key={t.leadId}><a href={link('conversations', t.leadId)}>
                    <span className="row-main"><strong>{t.company}</strong><span className="sub">{t.contact}, {t.title}</span></span>
                    <span className="row-why">{t.needs}</span>
                    <span className="row-end">{ago(t.messages[t.messages.length - 1]?.at ?? t.approvedAt)}</span>
                  </a></li>
                ))}
              </ul>
            ) : <Empty title="No conversations waiting">The agent hands one over when it needs a person, such as for a contract question or a bounced email.</Empty>}
          </Card>
          <Card title="Drafts to approve" note={drafts.length || undefined}>
            {drafts.length ? (
              <ul className="rows">
                {drafts.map((r) => (
                  <li key={r.lead.id}><a href={link('drafts', r.lead.id)}>
                    <span className="row-main"><strong>{r.lead.company}</strong><span className="sub">{r.lead.contact?.name}, {r.lead.contact?.title}</span></span>
                    <span className="row-why">{r.status === 'failed' ? <Tag tone="bad">Not sent last time</Tag> : r.lead.draft?.subject}</span>
                    <span className="row-score"><b>{r.score}</b><SignalBar lead={r.lead} /></span>
                  </a></li>
                ))}
              </ul>
            ) : <Empty title="No drafts waiting">Find new leads to get more.</Empty>}
          </Card>
        </div>

        <div className="stack">
          <Card title="Next meetings">
            {ahead.length ? (
              <ul className="meets">
                {ahead.slice(0, 5).map((t) => (
                  <li key={t.leadId}>
                    <span className="meet-when"><b>{time(t.meeting!.start)}</b><span>{when(t.meeting!.start)}</span></span>
                    <a className="meet-who" href={link('conversations', t.leadId)}><strong>{t.company}</strong><span className="sub">{t.contact}, {t.title}</span></a>
                    {safeLink(t.meeting!.meet) && <a className="icon-btn" href={safeLink(t.meeting!.meet)} target="_blank" rel="noopener noreferrer" aria-label={`Join the call with ${t.company}`} title="Join the call"><Video size={16} /></a>}
                  </li>
                ))}
              </ul>
            ) : <Empty title="No meetings booked">The agent books them when a prospect picks a time.</Empty>}
          </Card>
          <Card title="Activity">
            {events.length ? (
              <ol className="log">
                {events.map((e, i) => (
                  <li key={i} className={`log-${e.tone}`}>
                    <span>{e.leadId ? <a href={link(d.outreach.items.some((t) => t.leadId === e.leadId) ? 'conversations' : 'leads', e.leadId)}>{e.who}</a> : <b>{e.who}</b>} <span>{e.what}</span></span>
                    <time dateTime={e.at}>{ago(e.at)}</time>
                  </li>
                ))}
              </ol>
            ) : <Empty title="Nothing has happened yet" />}
          </Card>
        </div>
      </div>
    </>
  )
}
