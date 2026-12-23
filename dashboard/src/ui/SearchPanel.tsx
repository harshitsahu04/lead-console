import { Search, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from '@/lib/api'
import { plural } from '@/lib/format'
import { DECISION, nameKey, scraped } from '@/lib/shortlist'
import { useDesk } from '@/state'
import { link } from './go'
import { Button, Dialog } from './kit'

/** Starts a search for new companies, after saying what it uses up. */
export function FindLeads({ kind = 'plain' }: { kind?: 'primary' | 'plain' }) {
  const d = useDesk()
  const [asking, setAsking] = useState(false)
  return (
    <>
      <Button kind={kind} busy={d.search?.going} onClick={() => setAsking(true)}><Search size={15} aria-hidden />{d.search?.going ? 'Searching' : 'Find new leads'}</Button>
      {asking && (
        <Dialog title="Find new leads" onClose={() => setAsking(false)} actions={<>
          <Button onClick={() => setAsking(false)}>Cancel</Button>
          <Button kind="primary" onClick={() => { setAsking(false); d.startSearch() }}>Start search</Button>
        </>}>
          <p>This reads the funding news, scores new Series A to C software companies, finds a contact and writes drafts. It can take a few minutes.</p>
          <p>{d.demo ? 'In the demo it adds two prepared companies.' : 'It uses Tavily, Apollo and Hunter credits. No email is sent.'}</p>
        </Dialog>
      )}
    </>
  )
}

export function SearchPanel() {
  const d = useDesk()
  const [sending, setSending] = useState(false)
  const end = useRef<HTMLLIElement>(null)
  const s = d.search
  const lines = s?.log.length ?? 0
  useEffect(() => { end.current?.scrollIntoView({ block: 'nearest' }) }, [lines])
  if (!s) return null
  const companies = scraped(s.log).reverse() // newest first, so a running search shows its latest without scrolling
  const best = Math.min(d.outreach.autoSend, d.rows.filter((r) => r.status === 'draft').length)
  return (
    <section className="search" aria-label="Search for new leads">
      <header>
        <h2>{s.going ? 'Searching for new leads' : s.error ? 'Search failed' : 'Search finished'}</h2>
        <span className="note">{s.error ?? (s.done ? `${plural(s.done.stats.saved ?? 0, 'company', 'companies')} saved, ${s.done.stats.fit ?? 0} ready to email` : '')}</span>
        {s.done?.status === 'done' && d.canSend && d.outreach.testMode && best > 0 && (
          <Button busy={sending} onClick={async () => { setSending(true); await d.act(async () => { const r = await api.sendBest(s.done!.id); d.say(`${plural(r.sent, 'draft')} sent to the test inbox`); return r }); setSending(false) }}>Send best {best} to test inbox</Button>
        )}
        {!s.going && <button type="button" className="icon-btn" onClick={d.hideSearch} aria-label="Hide search"><X size={16} /></button>}
      </header>
      {!!companies.length && (
        <div className="scraped">
          <h3>{plural(companies.length, 'company', 'companies')} checked in this search</h3>
          <ul>
            {companies.map((c) => {
              const lead = c.state === 'scored' && d.leads.find((l) => nameKey(l.company) === c.key)
              return (
                <li key={c.key}>
                  <span>{lead ? <a href={link('shortlist', lead.id)}>{c.company}</a> : <strong>{c.company}</strong>}{c.domain && <span className="note">{c.domain}</span>}</span>
                  <span className={c.band === 'qualify' ? 'chosen' : 'note'}>{c.state === 'scored' ? `${c.score}, ${DECISION[c.band!].toLowerCase()}` : c.state === 'skipped' ? `Skipped. ${c.why}.` : s.going ? 'Checking its website' : 'Not finished'}</span>
                </li>
              )
            })}
          </ul>
        </div>
      )}
      {!!lines && <ol>{s.log.map((l, i) => <li key={i} ref={i === lines - 1 ? end : undefined}>{l}</li>)}</ol>}
    </section>
  )
}
