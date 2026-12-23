import { useState } from 'react'
import { costOf, dollars, PAGES, PRICED_ON, spend } from '@/lib/cost'
import { byWeek, countedTalks, ENOUGH, groups, hasReplied, isInterested, isUndelivered, learning, realReplies, results, type GroupBy } from '@/lib/desk'
import { day, moment, percent, plural } from '@/lib/format'
import type { Run } from '@/lib/types'
import { useDesk } from '@/state'
import { go, link } from '@/ui/go'
import { Card, Empty, Out, Segments, Tag } from '@/ui/kit'
import { Diff } from '@/ui/Diff'
import { Evals } from './Evals'

const TABS = ['results', 'emails', 'searches', 'learning', 'evals'] as const
type Tab = (typeof TABS)[number]
export function Performance({ tab: asked }: { tab: string }) {
  const tab: Tab = TABS.find((t) => t === asked) ?? 'results'
  return (
    <>
      <header className="page-head"><h1>Performance</h1>
        <Segments label="Section" value={tab} onChange={(t) => go('performance', t)} options={[{ value: 'results', label: 'Results' }, { value: 'emails', label: 'Email tracking' }, { value: 'searches', label: 'Searches' }, { value: 'learning', label: 'Learning' }, { value: 'evals', label: 'Evals' }]} />
      </header>
      {tab === 'results' ? <Results /> : tab === 'emails' ? <Emails /> : tab === 'searches' ? <Searches /> : tab === 'evals' ? <Evals /> : <Learning />}
    </>
  )
}

const TestNote = ({ test }: { test: boolean }) => (test ? <p className="hint">These are test emails. Once a real one is sent, only real ones count.</p> : null)

function Results() {
  const d = useDesk()
  const [by, setBy] = useState<GroupBy>('hook')
  const { talks, test } = countedTalks(d.outreach.items)
  if (!talks.length) return <Card><Empty title="No emails sent yet">Approve a draft and its results show up here.</Empty></Card>
  const r = results(talks)
  const list = groups(talks, d.leads, by)
  const thin = list.filter((g) => g.sent >= ENOUGH).length < 2
  const tiles = [
    { label: 'Emails sent', value: r.sent, note: `${plural(r.sent - r.delivered, 'failure')} to deliver` },
    { label: 'Reply rate', value: percent(r.replied, r.delivered), note: `${r.replied} of ${r.delivered} delivered` },
    { label: 'Interested', value: percent(r.interested, r.delivered), note: `${r.interested} of ${r.delivered} delivered` },
    { label: 'Meetings booked', value: r.booked, note: `${percent(r.booked, r.delivered)} of delivered` },
  ]
  return (
    <div className="stack">
      <TestNote test={test} />
      <section className="card tiles" aria-label="Totals">{tiles.map((t) => <div key={t.label}><span className="tile-l">{t.label}</span><b>{t.value}</b><span className="sub">{t.note}</span></div>)}</section>
      <div className="two">
        <Weekly data={byWeek(talks)} />
        <Card title="Reply rate by" action={<select value={by} onChange={(e) => setBy(e.target.value as GroupBy)} aria-label="Group emails by"><option value="hook">Hook</option><option value="role">Contact's role</option><option value="stage">Funding stage</option><option value="sector">Sector</option></select>}>
          <ul className="meters">
            {list.map((g) => (
              <li key={g.name} title={`${g.name}: ${g.replied} of ${g.sent} replied, ${plural(g.booked, 'meeting')}`}>
                <span>{g.name}</span><span className="track" aria-hidden><span style={{ width: percent(g.replied, g.sent) }} /></span><b>{g.replied} of {g.sent}</b>
              </li>
            ))}
          </ul>
          {thin && <p className="hint">Too few emails to pick a winner. Compare groups once two of them have {ENOUGH} or more.</p>}
        </Card>
      </div>
    </div>
  )
}

function Weekly({ data }: { data: { week: number; sent: number; replied: number }[] }) {
  const [table, setTable] = useState(false)
  const [on, setOn] = useState<number | null>(null)
  const top = Math.max(4, ...data.map((w) => w.sent))
  const step = Math.ceil(top / 4)
  const max = step * 4
  const W = 560, H = 210, L = 28, B = 24, T = 10
  const y = (n: number) => T + (H - T - B) * (1 - n / max)
  const band = (W - L) / data.length
  const cap = (x: number, w: number, from: number, to: number, gap = 0) => { const r = Math.min(4, y(from) - y(to) - gap); return `M${x},${y(from) - gap}V${y(to) + r}q0,${-r} ${r},${-r}h${w - 2 * r}q${r},0 ${r},${r}V${y(from) - gap}z` }
  const at = on === null ? null : data[on]
  return (
    <Card title="Emails by week" action={<button type="button" className="text-btn" onClick={() => setTable(!table)}>{table ? 'Show chart' : 'Show table'}</button>}>
      {table ? (
        <table className="table"><thead><tr><th>Week of</th><th className="num">Sent</th><th className="num">Replied</th></tr></thead><tbody>{data.map((w) => <tr key={w.week}><td>{day(w.week)}</td><td className="num">{w.sent}</td><td className="num">{w.replied}</td></tr>)}</tbody></table>
      ) : (
        <div className="chart">
          <p className="legend"><span><i className="k-gold" />Replied</span><span><i className="k-sand" />No reply</span></p>
          <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Emails per week, by the week they were sent: ${data.map((w) => `${day(w.week)}: ${w.sent} sent, ${w.replied} replied`).join('; ')}`} onMouseLeave={() => setOn(null)}>
            {[0, 1, 2, 3, 4].map((i) => <g key={i}><line x1={L} x2={W} y1={y(i * step)} y2={y(i * step)} className="grid" /><text x={L - 8} y={y(i * step) + 4} textAnchor="end">{i * step}</text></g>)}
            {data.map((w, i) => {
              const x = L + band * i + band / 2 - 12
              const quiet = w.sent - w.replied
              return (
                <g key={w.week} opacity={on === null || on === i ? 1 : 0.45}>
                  {w.replied > 0 && <path className="m-gold" d={quiet ? `M${x},${y(0)}V${y(w.replied)}h24V${y(0)}z` : cap(x, 24, 0, w.replied)} />}
                  {quiet > 0 && <path className="m-sand" d={cap(x, 24, w.replied, w.sent, w.replied ? 2 : 0)} />}
                  <text x={x + 12} y={H - 6} textAnchor="middle">{day(w.week)}</text>
                  <rect x={L + band * i} y={0} width={band} height={H} fill="transparent" onMouseEnter={() => setOn(i)} />
                </g>
              )
            })}
          </svg>
          {at && <div className="tip" style={{ left: `${((L + band * (on! + 0.5)) / W) * 100}%` }}><b>Week of {day(at.week)}</b><span>{at.sent} sent</span><span>{at.replied} replied</span></div>}
        </div>
      )}
      <p className="hint">Replies count in the week the email went out.</p>
    </Card>
  )
}

function Emails() {
  const d = useDesk()
  const { talks, test } = countedTalks(d.outreach.items)
  const list = [...talks].sort((a, b) => Date.parse(b.approvedAt) - Date.parse(a.approvedAt))
  return (
    <div className="stack">
      <TestNote test={test} />
      <Card title="Every email" note={list.length} className="table-card">
        {list.length ? (
          <div className="scroll"><table className="table"><thead><tr><th>Company</th><th>Subject</th><th>Sent</th><th>Delivery</th><th className="num">Replies</th><th>Outcome</th></tr></thead><tbody>
            {list.map((t) => (
              <tr key={t.leadId} onClick={() => go('conversations', t.leadId)}>
                <td><a href={link('conversations', t.leadId)} onClick={(e) => e.stopPropagation()}><strong>{t.company}</strong></a><span className="sub">{t.contact}</span></td>
                <td className="subject">{t.subject}{t.run ? <span className="sub">Sent by search {t.run}</span> : null}</td>
                <td className="nowrap">{moment(t.approvedAt)}</td>
                <td>{isUndelivered(t) ? <Tag tone="bad">{t.delivery![0].toUpperCase() + t.delivery!.slice(1)}</Tag> : 'No failure reported'}</td>
                <td className="num">{realReplies(t)}</td>
                <td>{isUndelivered(t) ? <Tag tone="bad">Never arrived</Tag> : t.meeting ? <Tag tone="good">Meeting booked</Tag> : t.state.reply_status === 'not_interested' ? <Tag tone="quiet">Not interested</Tag> : isInterested(t) ? <Tag tone="gold">Interested</Tag> : hasReplied(t) ? <Tag tone="plain">Replied</Tag> : t.status === 'closed' ? <Tag tone="quiet">No reply, closed</Tag> : <Tag tone="plain">No reply yet</Tag>}</td>
              </tr>
            ))}
          </tbody></table></div>
        ) : <Empty title="No emails sent yet" />}
      </Card>
      <p className="hint">Opens and clicks aren't tracked: the backend doesn't put tracking pixels or links in emails.</p>
    </div>
  )
}

const about = (estimated: boolean) => (estimated ? 'about ' : '')
function RunCost({ run }: { run: Run }) {
  const c = costOf(run)
  if (!c) return <span className="quiet">{run.status === 'running' ? 'Counting' : 'Not recorded'}</span>
  return <>{about(c.estimated)}{dollars(c.total)}<span className="sub">{c.tavily} Tavily, {c.hunter} Hunter</span></>
}

/** What the searches cost at list prices, and which service it goes to. */
function Costs() {
  const { runs } = useDesk()
  const all = spend(runs)
  if (!all.runs) return null
  const latest = runs.find((r) => costOf(r))!
  const last = costOf(latest)!
  const a = about(all.estimated)
  const tiles = [
    { label: 'Last search', value: dollars(last.total), note: `${last.estimated ? 'Estimated, ' : ''}${moment(latest.startedAt)}` },
    { label: 'All searches', value: dollars(all.total), note: `${plural(all.runs, 'search', 'searches')}${all.estimated ? ', including estimates' : ''}` },
    { label: 'Per company saved', value: all.saved ? dollars(all.total / all.saved) : 'None yet', note: `${all.saved} saved` },
    { label: 'Per company ready to email', value: all.ready ? dollars(all.total / all.ready) : 'None yet', note: `${all.ready} ready when the search ended` },
  ]
  const services = [
    { name: 'Tavily', what: 'News, websites, company sizes, research', used: `${a}${plural(all.tavily, 'credit')}`, price: '$0.008 a credit', href: PAGES.tavily, usd: all.usd.tavily },
    { name: 'Hunter', what: 'Contacts and their emails', used: plural(all.hunter, 'credit'), price: '$0.05 a credit', href: PAGES.hunter, usd: all.usd.hunter },
    { name: 'Groq', what: 'Research on the person, and the draft', used: all.tokens ? `${all.tokens.toLocaleString('en-US')} tokens` : 'Not recorded yet', price: 'From $0.09 to $0.71 a million tokens', href: PAGES.groq, usd: all.tokens ? all.usd.groq : null },
  ]
  return (
    <Card title="API cost" note={`At pay-as-you-go prices, ${PRICED_ON}`}>
      <div className="tiles cost-tiles">{tiles.map((t) => <div key={t.label}><span className="tile-l">{t.label}</span><b>{t.value}</b><span className="sub">{t.note}</span></div>)}</div>
      <div className="scroll"><table className="table"><thead><tr><th>Service</th><th>Used</th><th>Price</th><th className="num">Cost</th></tr></thead><tbody>
        {services.map((s) => <tr key={s.name}><td><strong>{s.name}</strong><span className="sub">{s.what}</span></td><td>{s.used}</td><td><Out href={s.href}>{s.price}</Out></td><td className="num">{s.usd === null ? <span className="quiet">Not recorded</span> : dollars(s.usd)}</td></tr>)}
      </tbody></table></div>
      <p className="hint cost-hint">This is what the use is worth, not your bill: credits in a free plan cost nothing. {all.estimated && 'Searches marked "about" ran before Tavily credits and Groq tokens were counted, so their Tavily use is worked out from their steps and Groq is left out. '}{!!all.unpriced.length && `Not priced: ${all.unpriced.join(', ')}. `}Replies, rewrites and contact lookups you start yourself aren't included.</p>
    </Card>
  )
}

function Searches() {
  const { runs } = useDesk()
  if (!runs.length) return <Card><Empty title="No searches yet">Start one from Leads.</Empty></Card>
  const sources = new Map<string, { stories: number; shortlisted: number; qualified: number }>()
  for (const r of runs) for (const [k, n] of Object.entries(r.stats)) {
    const m = /^news\/(.+)\/(stories|shortlisted|qualified)$/.exec(k)
    if (!m) continue
    const s = sources.get(m[1]) ?? { stories: 0, shortlisted: 0, qualified: 0 }
    s[m[2] as 'stories'] += n
    sources.set(m[1], s)
  }
  const took = (a: string, b: string | null) => { if (!b) return 'Running'; const s = Math.round((Date.parse(b) - Date.parse(a)) / 1000); return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s` }
  return (
    <div className="stack">
      <Costs />
      <Card title="Searches" note={runs.length} className="table-card"><div className="scroll"><table className="table"><thead><tr><th>Started</th><th>Took</th><th className="num">Stories read</th><th className="num">Shortlisted</th><th className="num">Saved</th><th className="num">Ready to email</th><th className="num">API cost</th><th>Result</th></tr></thead><tbody>
        {runs.map((r) => <tr key={r.id}><td className="nowrap">{moment(r.startedAt)}</td><td className="nowrap">{took(r.startedAt, r.finishedAt)}</td><td className="num">{r.stats.stories ?? 0}</td><td className="num">{r.stats.shortlisted ?? 0}</td><td className="num">{r.stats.saved ?? 0}</td><td className="num">{r.stats.fit ?? 0}</td><td className="num nowrap"><RunCost run={r} /></td><td>{r.status === 'failed' ? <><Tag tone="bad">Failed</Tag><span className="sub">{r.error}</span></> : r.status === 'running' ? <Tag tone="gold">Running</Tag> : <Tag tone="good">Done</Tag>}</td></tr>)}
      </tbody></table></div></Card>
      {!!sources.size && <Card title="Where the leads come from" className="table-card"><div className="scroll"><table className="table"><thead><tr><th>Source</th><th className="num">Stories</th><th className="num">Shortlisted</th><th className="num">Qualified</th></tr></thead><tbody>
        {[...sources].sort((a, b) => b[1].qualified - a[1].qualified || b[1].stories - a[1].stories).map(([name, s]) => <tr key={name}><td>{name}</td><td className="num">{s.stories}</td><td className="num">{s.shortlisted}</td><td className="num">{s.qualified}</td></tr>)}
      </tbody></table></div></Card>}
    </div>
  )
}

const LABEL: Record<string, string> = { hook: 'Opening', angle: 'Reason for writing', cta: 'The ask', proof: 'Evidence', tone: 'Tone', length: 'Length', accuracy: 'Accuracy' }
function Learning() {
  const { reviews } = useDesk()
  if (!reviews.length) return <Card><Empty title="Nothing to learn from yet">Each draft you approve, edit or reject teaches the next ones.</Empty></Card>
  const l = learning(reviews)
  const fixes = reviews.filter((r) => r.action !== 'approved')
  const most = Math.max(1, ...l.labels.map(([, n]) => n))
  return (
    <div className="stack">
      <section className="card tiles" aria-label="Decisions on drafts">
        <div><span className="tile-l">Average changed</span><b>{l.share}%</b><span className="sub">0 is sent as written, 100 is rejected</span></div>
        <div><span className="tile-l">Sent as written</span><b>{l.approved}</b><span className="sub">of {l.n} decisions</span></div>
        <div><span className="tile-l">Edited first</span><b>{l.edited}</b><span className="sub">of {l.n} decisions</span></div>
        <div><span className="tile-l">Rejected</span><b>{l.rejected}</b><span className="sub">of {l.n} decisions</span></div>
      </section>
      <div className="two">
        <Card title="Your corrections" note={fixes.length}>
          {fixes.length ? <ul className="fixes">{fixes.map((r) => <li key={r.id}><details><summary><span><strong>{r.company}</strong><span className="sub">{r.why || 'No reason given'}</span></span><Tag tone={r.action === 'rejected' ? 'bad' : 'gold'}>{r.action === 'rejected' ? 'Rejected' : `Edited ${r.share}%`}</Tag></summary><Diff before={r.before} after={r.action === 'rejected' ? r.before : r.after} /></details></li>)}</ul> : <Empty title="No corrections yet">Every draft went out as written.</Empty>}
        </Card>
        <Card title="What you change most">
          {l.labels.length ? <ul className="meters">{l.labels.map(([k, n]) => <li key={k}><span>{LABEL[k] ?? k}</span><span className="track" aria-hidden><span style={{ width: `${(n / most) * 100}%` }} /></span><b>{n}</b></li>)}</ul> : <Empty title="No labelled changes yet" />}
          <p className="hint">The five corrections most like a new lead go to the model before it writes.</p>
        </Card>
      </div>
    </div>
  )
}
