import { Check as Tick, CircleHelp, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { api } from '@/lib/api'
import type { Tone } from '@/lib/desk'
import { fullDay, moment, plural } from '@/lib/format'
import { bandFor, type Band } from '@/lib/rubrics'
import { checks, DECISION, dropped, nameKey, scraped, whyLead, type Check, type Dropped } from '@/lib/shortlist'
import type { Run } from '@/lib/types'
import { useDesk, type Row } from '@/state'
import { go, link } from '@/ui/go'
import { Card, Empty, Out, Segments, SignalBar, Tag } from '@/ui/kit'
import { Evidence } from '@/ui/Evidence'
import { FindLeads } from '@/ui/SearchPanel'

const TONE: Record<Band, Tone> = { qualify: 'good', review: 'gold', drop: 'plain' }
const LOOK_BACK = 20 // searches whose logs are read
const logs = new Map<number, string[]>() // a finished search's log doesn't change

/** The finished searches with their logs, which the list of searches leaves out. */
function useLogs(runs: Run[]) {
  const [, redraw] = useState(0)
  const [failed, setFailed] = useState(false)
  const wanted = runs.filter((r) => r.status !== 'running').slice(0, LOOK_BACK)
  const missing = wanted.filter((r) => !logs.has(r.id)).map((r) => r.id).join()
  useEffect(() => {
    if (!missing) return
    let gone = false
    void Promise.allSettled(missing.split(',').map(async (n) => { logs.set(+n, (await api.run(+n)).log ?? []) })).then((all) => {
      if (gone) return
      setFailed(all.some((x) => x.status === 'rejected'))
      redraw((n) => n + 1)
    })
    return () => { gone = true }
  }, [missing])
  return { read: wanted.filter((r) => logs.has(r.id)).map((r) => ({ ...r, log: logs.get(r.id) })), loading: !!missing && !failed, failed: !!missing && failed }
}

type Item = { id: string; company: string; band: Band; why: string; sub: string; row?: Row; drop?: Dropped }
const STEP = { news: 'Dropped at the news story', website: 'Dropped at its website' }

/** Every company the searches looked at, and why each was chosen or not. */
export function Shortlist({ id }: { id: string }) {
  const { rows, runs, leads } = useDesk()
  const { read, loading, failed } = useLogs(runs)
  const [band, setBand] = useState<Band | 'all'>('all')
  const [text, setText] = useState('')
  const [search, setSearch] = useState(0) // 0 is all of them
  const early = useMemo(() => dropped(read, leads), [read, leads])
  const one = read.find((r) => r.id === search)
  const all: Item[] = [
    ...[...rows].sort((a, b) => ORDER[bandFor(a.lead)] - ORDER[bandFor(b.lead)] || b.score - a.score || a.lead.company.localeCompare(b.lead.company))
      .map((row) => ({ id: row.lead.id, company: row.lead.company, band: bandFor(row.lead), why: whyLead(row.lead), sub: `${row.lead.stage}, ${row.lead.sector}`, row })),
    ...early.map((drop) => ({ id: drop.id, company: drop.company, band: 'drop' as const, why: drop.why, sub: STEP[drop.step], drop })),
  ]
  // One search: only the companies whose websites it opened, with how each ended in that search.
  const items: Item[] = one ? scraped(one.log ?? []).map((c) => {
    const saved = c.state === 'scored' && all.find((i) => i.row && nameKey(i.company) === c.key)
    if (saved) return saved
    const why = c.why ?? (c.state === 'scored' ? `Scored ${c.score}, but it isn't in the list of leads now` : 'The search ended before it was finished')
    return { id: `dropped-${c.key}`, company: c.company, band: c.band ?? 'drop', why, sub: STEP.website, drop: { id: `dropped-${c.key}`, company: c.company, step: 'website', why, domain: c.domain, at: one.startedAt, run: one.id } }
  }) : all
  const q = text.trim().toLowerCase()
  const base = items.filter((i) => !q || [i.company, i.why, i.sub].some((x) => x.toLowerCase().includes(q)))
  const shown = base.filter((i) => band === 'all' || i.band === band)
  const n = (b: Band) => base.filter((i) => i.band === b).length
  const open = items.find((i) => i.id === id)
  const sum = (k: string) => runs.reduce((all, r) => all + (r.stats[k] ?? 0), 0).toLocaleString('en-US')
  const tiles = [
    { label: 'Funding stories read', value: sum('stories'), note: `In ${plural(runs.length, 'search', 'searches')}, repeats included` },
    { label: 'Websites checked', value: sum('shortlisted'), note: 'Series A to C, from the story' },
    { label: 'Companies scored', value: rows.length, note: 'Sell software to businesses' },
    { label: 'Chosen', value: rows.filter((r) => bandFor(r.lead) === 'qualify').length, note: 'Score 70 or more and fit the rules' },
  ]
  return (
    <>
      <header className="page-head"><h1>Shortlisting</h1><FindLeads /></header>
      <section className="card tiles" aria-label="From story to chosen">{tiles.map((t) => <div key={t.label}><span className="tile-l">{t.label}</span><b>{t.value}</b><span className="sub">{t.note}</span></div>)}</section>
      <div className="tools">
        <Segments label="Decision" value={band} onChange={setBand} options={[{ value: 'all', label: 'All', count: base.length }, ...(['qualify', 'review', 'drop'] as const).map((b) => ({ value: b, label: DECISION[b], count: n(b) }))]} />
        <select value={one ? search : 0} onChange={(e) => { setSearch(Number(e.target.value)); if (id) go('shortlist') }} aria-label="Search the companies came from">
          <option value={0}>All searches</option>
          {read.map((r) => <option key={r.id} value={r.id}>{moment(r.startedAt)}: {plural(scraped(r.log ?? []).length, 'company', 'companies')} checked</option>)}
        </select>
        <input type="search" value={text} onChange={(e) => setText(e.target.value)} placeholder="Company or reason" aria-label="Search companies and reasons" />
        {loading && <span className="note" role="status">Loading the companies dropped early</span>}
        {failed && <span className="error" role="alert">Some dropped companies couldn't be loaded. Reload to try again.</span>}
      </div>
      <div className={open ? 'split split-open' : 'split'}>
        <Card className="table-card">
          {shown.length ? (
            <div className="scroll"><table className="table short-table">
              <thead><tr><th>Company</th><th>Decision</th><th>Why</th><th>Score</th></tr></thead>
              <tbody>
                {shown.map((i) => (
                  <tr key={i.id} className={i.id === id ? 'on' : ''} onClick={() => go('shortlist', i.id)}>
                    <td><a href={link('shortlist', i.id)} onClick={(e) => e.stopPropagation()}><strong>{i.company}</strong></a><span className="sub">{i.sub}</span></td>
                    <td className="nowrap"><Tag tone={TONE[i.band]}>{DECISION[i.band]}</Tag></td>
                    <td className="why-cell">{i.why}.</td>
                    <td>{i.row ? <span className="row-score"><b>{i.row.score}</b><SignalBar lead={i.row.lead} /></span> : <span className="quiet nowrap">Not scored</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          ) : items.length ? <Empty title="No companies match">Clear the search or pick another decision.</Empty> : <Empty title="No companies yet">Find new leads to fill this list.</Empty>}
        </Card>
        {open && <Reasons item={open} />}
      </div>
    </>
  )
}
const ORDER: Record<Band, number> = { qualify: 0, review: 1, drop: 2 }

const MARK = { yes: <Tick size={15} className="yes" aria-label="Passed" />, no: <X size={15} className="no-mark" aria-label="Failed" />, unknown: <CircleHelp size={15} className="unknown" aria-label="Not checked" /> }
const Checks = ({ of }: { of: Check[] }) => (
  <ul className="checks">{of.map((c) => <li key={c.label}>{MARK[c.state]}<span><strong>{c.label}</strong><span className="sub">{c.source ? <Out href={c.source}>{c.note}</Out> : c.note}</span></span></li>)}</ul>
)

const ASK: Record<Band, string> = { qualify: 'Why it was chosen', review: 'Why it\'s borderline', drop: 'Why it was turned down' }
function Reasons({ item: { company, band, why, row, drop } }: { item: Item }) {
  const domain = row?.lead.domain ?? drop?.domain
  return (
    <aside className="card detail" aria-label={company}>
      <header className="detail-head">
        <div><h2>{company}</h2>{domain && <p className="sub"><Out href={`https://${domain}`}>{domain}</Out></p>}</div>
        <button type="button" className="icon-btn" onClick={() => go('shortlist')} aria-label="Close details"><X size={16} /></button>
      </header>
      {row && <div className="detail-score"><b>{row.score}</b><span>{DECISION[band]}<SignalBar lead={row.lead} big /></span></div>}
      <h3>{ASK[band]}</h3>
      <p>{why}.</p>
      {row && <><Checks of={checks(row.lead)} /><h3>Where the {row.score} points come from</h3><Evidence lead={row.lead} /><a className="btn btn-plain" href={link('leads', row.lead.id)}>Open the lead</a></>}
      {drop && (
        <dl className="facts">
          <dt>Stage</dt><dd>{drop.step === 'news' ? 'News story, before its website was opened' : 'Website, before it was scored'}</dd>
          {drop.headline && <><dt>Headline</dt><dd>{drop.headline}</dd></>}
          <dt>Search</dt><dd>{fullDay(drop.at)}</dd>
        </dl>
      )}
    </aside>
  )
}
