import { ArrowDown, ArrowUp, X } from 'lucide-react'
import { useMemo, useState } from 'react'
import { LEAD_STATUS } from '@/lib/desk'
import { fullDay, plural } from '@/lib/format'
import { BAND, bandFor, points, SIGNALS, type Band } from '@/lib/rubrics'
import { useDesk, type Row } from '@/state'
import { go, link } from '@/ui/go'
import { Card, Empty, Out, Segments, SignalBar, Tag } from '@/ui/kit'
import { AddContact, FindContact, MissingContacts } from '@/ui/Contacts'
import { FindLeads } from '@/ui/SearchPanel'

type Sort = 'score' | 'fundedOn' | 'company'
export function Leads({ id }: { id: string }) {
  const { rows } = useDesk()
  const [band, setBand] = useState<Band | 'all'>('all')
  const [stage, setStage] = useState('')
  const [text, setText] = useState('')
  const [sort, setSort] = useState<{ by: Sort; down: boolean }>({ by: 'score', down: true })

  const stages = useMemo(() => [...new Set(rows.map((r) => r.lead.stage))].sort(), [rows])
  const q = text.trim().toLowerCase()
  const base = rows.filter((r) => (!stage || r.lead.stage === stage) && (!q || [r.lead.company, r.lead.sector, r.lead.domain, r.lead.contact?.name, r.lead.contact?.title].some((x) => x?.toLowerCase().includes(q))))
  const shown = base.filter((r) => band === 'all' || bandFor(r.lead) === band).sort((a, b) => {
    const c = sort.by === 'score' ? a.score - b.score : sort.by === 'company' ? a.lead.company.localeCompare(b.lead.company) : a.lead.fundedOn.localeCompare(b.lead.fundedOn)
    return (sort.down ? -c : c) || a.lead.company.localeCompare(b.lead.company)
  })
  const open = rows.find((r) => r.lead.id === id)
  const n = (b: Band) => base.filter((r) => bandFor(r.lead) === b).length
  const head = (by: Sort, label: string) => (
    <th aria-sort={sort.by === by ? (sort.down ? 'descending' : 'ascending') : undefined}>
      <button type="button" onClick={() => setSort({ by, down: sort.by === by ? !sort.down : by !== 'company' })}>{label}{sort.by === by && (sort.down ? <ArrowDown size={12} aria-hidden /> : <ArrowUp size={12} aria-hidden />)}</button>
    </th>
  )

  return (
    <>
      <header className="page-head"><h1>Leads</h1><FindLeads kind="primary" /></header>
      <MissingContacts />
      <div className="tools">
        <Segments label="Fit" value={band} onChange={setBand} options={[{ value: 'all', label: 'All', count: base.length }, { value: 'qualify', label: BAND.qualify, count: n('qualify') }, { value: 'review', label: BAND.review, count: n('review') }, { value: 'drop', label: BAND.drop, count: n('drop') }]} />
        <select value={stage} onChange={(e) => setStage(e.target.value)} aria-label="Funding stage"><option value="">All stages</option>{stages.map((s) => <option key={s}>{s}</option>)}</select>
        <input type="search" value={text} onChange={(e) => setText(e.target.value)} placeholder="Company, sector or person" aria-label="Search leads" />
      </div>
      <div className={open ? 'split split-open' : 'split'}>
        <Card className="table-card">
          {shown.length ? (
            <div className="scroll"><table className="table leads-table">
              <thead><tr>{head('company', 'Company')}{head('score', 'Score')}<th>Contact</th>{head('fundedOn', 'Funded')}<th>Status</th></tr></thead>
              <tbody>
                {shown.map((r) => (
                  <tr key={r.lead.id} className={r.lead.id === id ? 'on' : ''} onClick={() => go('leads', r.lead.id)}>
                    <td><a href={link('leads', r.lead.id)} onClick={(e) => e.stopPropagation()}><strong>{r.lead.company}</strong></a><span className="sub">{r.lead.sector}</span></td>
                    <td><span className="row-score"><b>{r.score}</b><SignalBar lead={r.lead} /></span></td>
                    <td>{r.lead.contact ? <>{r.lead.contact.name}<span className="sub">{r.lead.contact.title}</span></> : <span className="quiet">None</span>}</td>
                    <td className="nowrap">{fullDay(r.lead.fundedOn)}<span className="sub">{r.lead.stage}{r.lead.stageEstimated ? ' (estimated)' : ''}</span></td>
                    <td><Tag tone={LEAD_STATUS[r.status].tone}>{LEAD_STATUS[r.status].label}</Tag></td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          ) : rows.length ? <Empty title="No leads match these filters">Clear the search or pick another fit.</Empty> : <Empty title="No leads yet">Find new leads to fill this list.</Empty>}
        </Card>
        {open && <Detail row={open} />}
      </div>
    </>
  )
}

const WORD = { strong: 'Strong', partial: 'Partial', none: 'Not found' }
function Detail({ row }: { row: Row }) {
  const { lead, score, status, talk } = row
  const c = lead.contact
  return (
    <aside className="card detail" aria-label={lead.company}>
      <header className="detail-head">
        <div><h2>{lead.company}</h2><p className="sub"><Out href={`https://${lead.domain}`}>{lead.domain}</Out></p></div>
        <button type="button" className="icon-btn" onClick={() => go('leads')} aria-label="Close details"><X size={16} /></button>
      </header>
      <p>{lead.oneLiner}</p>
      <div className="detail-score"><b>{score}</b><span>{BAND[bandFor(lead)]}<SignalBar lead={lead} big /></span></div>
      {(status === 'draft' || status === 'failed' || status === 'rejected') && <a className="btn btn-primary" href={link('drafts', lead.id)}>{status === 'rejected' ? 'See the rejected draft' : 'Review the draft'}</a>}
      {talk && status !== 'failed' && status !== 'rejected' && <a className="btn btn-plain" href={link('conversations', lead.id)}>Open the conversation</a>}

      {!c?.email && !talk && <div className="pair"><FindContact lead={lead} /><AddContact lead={lead} /></div>}

      <h3>Why this score</h3>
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

      <h3>Contact</h3>
      {c ? (
        <dl className="facts">
          <dt>Name</dt><dd>{c.name}</dd>
          <dt>Title</dt><dd>{c.title}</dd>
          <dt>Email</dt><dd>{c.email || 'Not revealed: only looked up for qualified leads'}</dd>
          {c.foundBy && <><dt>Found by</dt><dd>{c.foundBy}</dd></>}
          {c.career?.headline && <><dt>Headline</dt><dd>{c.career.headline}</dd></>}
          {c.career?.previously && <><dt>Previously</dt><dd>{c.career.previously}</dd></>}
          {c.note && <><dt>Note</dt><dd>{c.note}</dd></>}
        </dl>
      ) : <p className="quiet">{lead.contactNote ?? 'No contact found.'}</p>}
      {!!c?.research?.length && <ul className="evidence">{c.research.map((f, i) => <li key={i}><span className="ev-top"><span>{f.note}</span>{f.date && <span className="note">{fullDay(f.date)}</span>}</span><blockquote>{f.quote} <Out href={f.url}>Source</Out></blockquote></li>)}</ul>}

      <h3>Company</h3>
      <dl className="facts">
        <dt>Round</dt><dd>{lead.stage}{lead.stageEstimated ? ' (estimated)' : ''}, {fullDay(lead.fundedOn)}</dd>
        <dt>News</dt><dd><Out href={lead.newsUrl}>{lead.fundingSource}</Out></dd>
        <dt>People</dt><dd>{lead.headcount ?? (lead.size ? <><Out href={lead.size.source}>{lead.size.low === lead.size.high ? lead.size.low : `${lead.size.low} to ${lead.size.high}`}</Out></> : 'Unknown')}</dd>
        {lead.icp && <><dt>ICP</dt><dd>{lead.icp.fit ? 'Fits' : 'Left out'}: {lead.icp.reason}</dd></>}
        <dt>Certified</dt><dd>{lead.certified ? 'Yes, SOC 2 or ISO 27001 named' : 'No certificate seen'}</dd>
        <dt>Pages read</dt><dd>{plural(lead.fetches.length, 'page')}: {lead.fetches.map((f) => f.path).join(', ')}</dd>
      </dl>
    </aside>
  )
}
