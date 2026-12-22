import { Pencil, Send } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { api } from '@/lib/api'
import { actionLog, answerTimes, around, countedTalks, draftShares, inviteState, mean, meetings, replies, stance, STANCES, type Reply } from '@/lib/desk'
import { plural, stamp, took } from '@/lib/format'
import { bandFor, SIGNALS } from '@/lib/rubrics'
import type { Lead, Reading, Talk } from '@/lib/types'
import { useDesk, type Row } from '@/state'
import { go, link } from '@/ui/go'
import { Button, Dialog, Empty, Out, Tag } from '@/ui/kit'

const SHOWN = 6 // companies in the table; the rest are on Leads
const LIMIT = 0.5 // from here on a person should look at the reply

function Part({ no, title, note, id, className, children }: { no: number; title: string; note?: ReactNode; id?: string; className: string; children: ReactNode }) {
  return (
    <section className={`card ${className}`} id={id} aria-label={title}>
      <header className="card-head"><span className="no" aria-hidden>{no}</span><h2>{title}</h2>{note !== undefined && <span className="note card-action">{note}</span>}</header>
      {children}
    </section>
  )
}

/** Everything the agent does, on one page, as it happens. */
export function Live({ id }: { id: string }) {
  const d = useDesk()
  const [asked, setAsked] = useState('') // a reply picked in the chart
  const { talks, test } = countedTalks(d.outreach.items)
  const fit = d.rows.filter((r) => bandFor(r.lead) === 'qualify' && r.lead.contact?.email).sort((a, b) => b.score - a.score)
  const drafts = d.rows.filter((r) => r.status === 'draft' || r.status === 'failed').sort((a, b) => b.score - a.score)
  const list = [...talks].sort((a, b) => Date.parse(b.messages.at(-1)?.at ?? b.approvedAt) - Date.parse(a.messages.at(-1)?.at ?? a.approvedAt))
  const all = replies(talks)
  const talk = list.find((t) => t.leadId === id) ?? list[0]
  const reply = all.find((r) => r.m.id && r.m.id === asked && r.talk === talk) ?? all.filter((r) => r.talk === talk).at(-1)
  const box = useRef<HTMLUListElement>(null)
  const open = talk?.leadId
  useEffect(() => {
    const el = box.current?.querySelector<HTMLElement>('[aria-current]')
    const b = box.current
    if (el && b && (el.offsetTop < b.scrollTop || el.offsetTop + el.offsetHeight > b.scrollTop + b.clientHeight)) b.scrollTop = el.offsetTop - 60
  }, [open])
  const goTo = (part: string) => document.getElementById(part)?.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
  const pick = (lead: string, message = '') => { setAsked(message); go('live', lead) }
  const stages = [
    { part: 'live-fit', label: 'ICP-fit companies', now: `${fit.length} found` },
    { part: 'live-send', label: 'Review and send', now: `${drafts.length} waiting` },
    { part: 'live-talks', label: 'Live conversations and results', now: plural(all.length, 'reply', 'replies') },
  ]
  return (
    <>
      <header className="live-head">
        <div><h1>Live results</h1><p className="sub">{d.outreach.sender ? `Sending as ${d.outreach.sender}. ` : ''}{d.outreach.testMode ? 'Every email goes to the test inbox.' : 'Emails go to the real contacts.'}</p></div>
        <span className={d.live ? 'on-air on-air-yes' : 'on-air'} role="status">{d.live ? 'Live, updates without refresh' : 'Connecting'}</span>
      </header>
      <ol className="stages">{stages.map((s, i) => <li key={s.part}><button type="button" onClick={() => goTo(s.part)}><span className="no" aria-hidden>{i + 1}</span>{s.label}<small>{s.now}</small></button></li>)}</ol>
      <div className="live">
        <Companies rows={fit} test={d.outreach.testMode} />
        <Part no={2} title="Review and send" id="live-send" className="span-4" note={drafts.length > 1 ? `${drafts.length} drafts` : undefined}><Sending drafts={drafts} /></Part>
        <Counters talks={talks} all={all} test={test} />
        <Part no={4} title="Conversations" id="live-talks" className="span-3 of-talk">
          {talk ? <ul className="rows picks" ref={box}>{list.map((t) => {
            const last = all.filter((r) => r.talk === t).at(-1)
            return <li key={t.leadId}><a href={link('live', t.leadId)} onClick={() => setAsked('')} aria-current={t === talk ? 'true' : undefined}>
              <span><strong>{t.company}</strong><span className="sub">{t.contact}, {plural(t.messages.filter((m) => m.from !== 'step').length, 'email')}</span></span>
              {last?.m.reading?.label ? <Tag tone={stance(last.m.reading.label).tone}>{stance(last.m.reading.label).label}</Tag> : <span className="sub">{last ? 'Not read yet' : 'No reply yet'}</span>}
            </a></li>
          })}</ul> : <Empty title="No emails sent yet">Approve a draft above to start one.</Empty>}
          <p className="foot">New replies appear on their own.</p>
        </Part>
        <Part no={4} title={talk ? `Full email chain with ${talk.company}` : 'Full email chain'} className="span-5 of-talk">
          {talk ? <Chain key={talk.leadId} talk={talk} marked={reply} /> : <Empty title="Nothing to show yet" />}
        </Part>
        <Part no={5} title={asked && reply?.m.id === asked ? `Agent's reading of reply ${all.indexOf(reply) + 1}` : "Agent's reading of the last reply"} className="span-4 of-talk">
          <Understood reading={reply?.m.reading} replied={!!reply} />
        </Part>
        <Part no={6} title="Action log" className="span-5 of-end"><Log talks={talks} /></Part>
        <Part no={7} title="Meetings" className="span-3 of-end"><Booked items={talks} /></Part>
        <Part no={8} title="Disagreement score" className="span-4 of-end"><Disagreement shares={draftShares(d.reviews)} all={all} onPick={(r) => { pick(r.talk.leadId, r.m.id); goTo('live-talks') }} /></Part>
      </div>
    </>
  )
}

/** Stage, sector and size, then the strongest evidence, each with the page it came from. */
function Why({ lead }: { lead: Lead }) {
  const strong = SIGNALS.filter((s) => lead.signals[s.id]?.verdict === 'strong' && lead.signals[s.id].source).slice(0, 2)
  return (
    <>
      {lead.stage} {lead.sector.replace(/^[A-Z](?=[a-z])/, (c) => c.toLowerCase())}{lead.headcount ? `, ${lead.headcount} staff` : lead.size ? `, ${lead.size.low === lead.size.high ? lead.size.low : `${lead.size.low} to ${lead.size.high}`} staff` : ''}{lead.certified ? ', certified and has to keep it up' : ''}.
      <span className="line table-links">{strong.map((s) => <span key={s.id} title={lead.signals[s.id].evidence}><Out href={lead.signals[s.id].source}>{s.label}</Out></span>)}<Out href={lead.newsUrl}>Funding news</Out></span>
    </>
  )
}

function Companies({ rows, test }: { rows: Row[]; test: boolean }) {
  return (
    <Part no={1} title="ICP-fit companies" id="live-fit" className="span-8" note={rows.length < 3 ? `${rows.length} of at least 3` : `${rows.length}, at least 3 needed`}>
      {rows.length ? (
        <div className="scroll"><table className="table fit"><thead><tr><th>Company</th><th>Why it fits, with sources</th><th>Contact</th><th>Designation</th><th>Email</th></tr></thead><tbody>
          {rows.slice(0, SHOWN).map(({ lead }) => (
            <tr key={lead.id}>
              <td><a href={link('leads', lead.id)}><strong>{lead.company}</strong></a></td>
              <td><Why lead={lead} /></td>
              <td>{lead.contact!.name}</td>
              <td>{lead.contact!.title}</td>
              <td className="mail">{lead.contact!.email}{test && <span className="line"><Tag tone="gold">Demo only</Tag></span>}</td>
            </tr>
          ))}
        </tbody></table></div>
      ) : <Empty title="No company fits yet">Search for new leads from Today.</Empty>}
      {rows.length > SHOWN && <p className="foot"><a href={link('leads')}>All {rows.length} on Leads</a></p>}
    </Part>
  )
}

function Sending({ drafts }: { drafts: Row[] }) {
  const [chosen, setChosen] = useState('')
  const row = drafts.find((r) => r.lead.id === chosen) ?? drafts[0]
  if (!row) return <Empty title="No draft is waiting">Drafts appear here after a search finds companies that fit.</Empty>
  return (
    <div className="pad">
      {drafts.length > 1 && <label className="field pick"><span>Draft for</span><select value={row.lead.id} onChange={(e) => setChosen(e.target.value)}>{drafts.map((r) => <option key={r.lead.id} value={r.lead.id}>{r.lead.company}</option>)}</select></label>}
      <Letter key={`${row.lead.id} ${row.lead.draft!.body}`} row={row} />
    </div>
  )
}

function Letter({ row }: { row: Row }) {
  const d = useDesk()
  const { lead } = row
  const draft = lead.draft!
  const [subject, setSubject] = useState(draft.subject)
  const [body, setBody] = useState(draft.body)
  const [editing, setEditing] = useState(false)
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const test = d.outreach.testMode
  const send = async () => { setAsking(false); setBusy(true); await d.act(() => api.send(lead.id, subject, body, ''), `Sent: ${lead.company}`); setBusy(false) }
  return (
    <>
      {row.status === 'failed' && <p className="error" role="alert">Last try failed: {row.talk?.needs || 'no reason given'}</p>}
      {editing ? (
        <>
          <label className="field"><span>Subject</span><input value={subject} onChange={(e) => setSubject(e.target.value)} /></label>
          <label className="field"><span>Email</span><textarea rows={10} value={body} onChange={(e) => setBody(e.target.value)} /></label>
        </>
      ) : (
        <>
          <dl className="facts"><dt>To</dt><dd>{test ? 'The test inbox, always' : `${lead.contact!.name}, ${lead.contact!.email}`}</dd><dt>Subject</dt><dd><b>{subject}</b></dd></dl>
          <p className="send-letter" tabIndex={0} role="region" aria-label="Email text">{body}</p>
        </>
      )}
      <div className="pair">
        <Button disabled={busy} onClick={() => setEditing(!editing)}><Pencil size={14} aria-hidden />{editing ? 'Done editing' : 'Edit'}</Button>
        <Button kind="primary" busy={busy} disabled={!d.canSend || !subject.trim() || !body.trim()} onClick={() => setAsking(true)}><Send size={14} aria-hidden />{busy ? 'Sending' : 'Approve and send'}</Button>
      </div>
      <p className="hint">{d.canSend ? 'Nothing is sent until a person approves it.' : 'Sending is not set up yet.'}</p>
      {asking && (
        <Dialog title={`Send to ${test ? 'the test inbox' : lead.contact!.name}?`} onClose={() => setAsking(false)} actions={<><Button onClick={() => setAsking(false)}>Cancel</Button><Button kind="primary" onClick={() => void send()}>Send email</Button></>}>
          <p>{test ? `Test mode is on, so ${lead.contact!.name} won't get it.` : "This goes to a real person and can't be taken back."} The agent answers replies from then on.</p>
        </Dialog>
      )}
    </>
  )
}

function Counters({ talks, all, test }: { talks: Talk[]; all: Reply[]; test: boolean }) {
  const sent = talks.reduce((n, t) => n + t.messages.filter((m) => m.from === 'us').length, 0)
  const times = answerTimes(talks)
  const speed = mean(times)
  const { ahead, past } = meetings(talks)
  const tiles = [
    { label: 'Emails sent', value: sent, note: `to ${plural(talks.length, 'company', 'companies')}` },
    { label: 'Replies received', value: all.length, note: `from ${plural(new Set(all.map((r) => r.talk)).size, 'company', 'companies')}` },
    { label: 'Meetings booked', value: ahead.length + past.length, note: `${ahead.length} still ahead` },
    { label: 'Average agent reply time', value: speed === null ? 'None yet' : took(speed), note: `over ${plural(times.length, 'answer')}` },
  ]
  return (
    <Part no={3} title="Counters" className="span-12" note={test ? 'Test emails' : undefined}>
      <div className="tiles">{tiles.map((t) => <div key={t.label}><b>{t.value}</b><span className="tile-l">{t.label}</span><span className="sub">{t.note}</span></div>)}</div>
    </Part>
  )
}

function Chain({ talk, marked }: { talk: Talk; marked?: Reply }) {
  const box = useRef<HTMLOListElement>(null)
  const mails = talk.messages.filter((m) => m.from !== 'step')
  // Only the box scrolls, never the page: a new reply mustn't move what someone is reading elsewhere.
  useEffect(() => {
    const el = box.current?.querySelector<HTMLElement>('[data-marked]')
    if (el) box.current!.scrollTop = el.offsetTop - 60
  }, [marked?.m.id, mails.length])
  return (
    <ol className="chain" ref={box} tabIndex={0} aria-label={`Emails with ${talk.company}`}>
      {mails.map((m, i) => {
        const on = m === marked?.m
        const cut = on ? around(m.text, m.reading?.words) : null
        return (
          <li key={m.id ?? i} className={`from-${m.from}`} data-marked={on || undefined}>
            <header><b>{m.from === 'us' ? 'Agent to prospect' : 'Prospect to agent'}</b><time dateTime={m.at}>{stamp(m.at)}</time></header>
            <p>{cut ? <>{cut[0]}<mark>{cut[1]}</mark>{cut[2]}</> : m.text}</p>
          </li>
        )
      })}
    </ol>
  )
}

function Understood({ reading: r, replied }: { reading?: Reading; replied: boolean }) {
  if (!r?.label) return <Empty title={replied ? 'Not read yet' : 'No reply yet'}>{replied ? 'The label appears shortly after the agent has dealt with the reply.' : 'When they answer, the agent labels the reply here.'}</Empty>
  return (
    <div className="pad">
      <p className="verdict">{stance(r.label).label}</p>
      <p>{r.reason}</p>
      {r.words && <div className="field"><span>Exact words that decided it</span><blockquote className="words">“{r.words}”</blockquote></div>}
      <Scale r={r} />
      <ul className="who">
        <li><i /><span>The agent: {stance(r.label).label.toLowerCase()}</span></li>
        <li><i className="i-second" /><span>{r.second ? `Second model: ${stance(r.second.label).label.toLowerCase()}. ${r.second.reason}` : "The second model didn't answer, so there is no score."}</span></li>
      </ul>
    </div>
  )
}

/** The labels as a line from yes to no. How far apart the two marks sit is the disagreement score. */
function Scale({ r }: { r: Reading }) {
  const at = (s: string) => 42 + STANCES.findIndex((x) => x.id === s) * 92
  const a = at(r.label!)
  const b = r.second && at(r.second.label)
  return (
    <div className="scale">
      <svg viewBox="0 0 360 52" role="img" aria-label={`Agent: ${stance(r.label!).label}.${r.second ? ` Second model: ${stance(r.second.label).label}. Disagreement ${r.score}.` : ''}`}>
        <line className="scale-line" x1={42} x2={318} y1={14} y2={14} />
        {b !== undefined && b !== a && <line className="scale-gap" x1={a} x2={b} y1={14} y2={14} />}
        {STANCES.map((s) => <g key={s.id}><circle className="scale-stop" cx={at(s.id)} cy={14} r={4.5} /><text x={at(s.id)} y={43} textAnchor="middle" className={s.id === r.label ? 'is-on' : ''}>{s.label}</text></g>)}
        <circle className="dot-agent" cx={a} cy={14} r={6.5} />
        {b !== undefined && <circle className="dot-second" cx={b} cy={14} r={10.5} />}
      </svg>
    </div>
  )
}

function Log({ talks }: { talks: Talk[] }) {
  const lines = actionLog(talks).slice(0, 60)
  if (!lines.length) return <Empty title="Nothing has happened yet" />
  return <ol className="live-log" tabIndex={0} aria-label="Actions, newest first">{lines.map((l, i) => <li key={`${l.at} ${i}`}><time dateTime={l.at}>{stamp(l.at)}</time><span>{l.strong && <b>{l.strong}</b>}{l.text}</span></li>)}</ol>
}

function Booked({ items }: { items: Talk[] }) {
  const { ahead, past } = meetings(items)
  const list = [...ahead, ...past]
  if (!list.length) return <Empty title="No meeting booked yet">The agent books one when someone picks a time.</Empty>
  return (
    <ul className="rows picks">{list.map((t) => { const s = inviteState(t); return (
      <li key={t.leadId}><a href={link('live', t.leadId)}><span><strong>{t.company}</strong><span className="sub">{t.contact}</span><span className="line">{t.meeting!.label}</span></span><Tag tone={s.tone}>Invite {s.label.toLowerCase()}</Tag></a></li>
    ) })}</ul>
  )
}

const W = 420, H = 178, LEFT = 30, RIGHT = 12, TOP = 12, FOOT = 26
function Disagreement({ all, shares, onPick }: { all: Reply[]; shares: number[]; onPick: (r: Reply) => void }) {
  const [on, setOn] = useState<number | null>(null)
  const scored = all.map((r, i) => ({ r, no: i + 1, score: r.m.reading?.score })).filter((p): p is { r: Reply; no: number; score: number } => p.score !== undefined)
  // Session 5 asks for both: how far a person moved from the draft, and how far a second model reads a reply from the agent.
  const edits = <p className="score-edits"><b>{shares.length ? mean(shares)!.toFixed(2) : 'None yet'}</b><span className="note">{shares.length ? `of the words changed between draft and sent email, over ${plural(shares.length, 'approved email')}` : 'Draft against your version: approve an email to see it'}</span></p>
  if (!scored.length) return <>{edits}<Empty title="No reply scored yet">Each reply is also read by a second model, which never sees the agent's label. The score shows how far apart they are.</Empty></>
  const shown = scored.slice(-14)
  const x = (i: number) => (shown.length === 1 ? (LEFT + W - RIGHT) / 2 : LEFT + 14 + (i * (W - LEFT - RIGHT - 28)) / (shown.length - 1))
  const y = (v: number) => TOP + (1 - v) * (H - TOP - FOOT)
  const high = scored.filter((p) => p.score >= LIMIT)
  const at = on === null ? null : shown[on]
  return (
    <>
      <p className="score-head"><b>{mean(scored.map((p) => p.score))!.toFixed(2)}</b><span className="note">between two models, average across {plural(scored.length, 'reply', 'replies')}</span></p>
      <div className="chart">
        <svg viewBox={`0 0 ${W} ${H}`} role="group" aria-label="Disagreement score per reply" onMouseLeave={() => setOn(null)}>
          {[0, 1].map((v) => <g key={v}><line className="grid" x1={LEFT} x2={W - RIGHT} y1={y(v)} y2={y(v)} /><text x={LEFT - 8} y={y(v) + 4} textAnchor="end">{v}</text></g>)}
          <line className="score-limit" x1={LEFT} x2={W - RIGHT} y1={y(LIMIT)} y2={y(LIMIT)} /><text x={LEFT - 8} y={y(LIMIT) + 4} textAnchor="end">{LIMIT}</text>
          <polyline className="score-line" points={shown.map((p, i) => `${x(i)},${y(p.score)}`).join(' ')} />
          {shown.map((p, i) => (
            <g key={p.no}>
              <circle className={p.score >= LIMIT ? 'score-dot score-dot-high' : 'score-dot'} cx={x(i)} cy={y(p.score)} r={p.score >= LIMIT ? 7 : 5.5} />
              <text x={x(i)} y={H - 7} textAnchor="middle">{p.no}</text>
              <circle className="score-hit" cx={x(i)} cy={y(p.score)} r={14} role="button" tabIndex={0} aria-label={`Reply ${p.no}, ${p.r.talk.company}: ${p.score}`}
                onMouseEnter={() => setOn(i)} onFocus={() => setOn(i)} onBlur={() => setOn(null)} onClick={() => onPick(p.r)} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onPick(p.r) } }} />
            </g>
          ))}
        </svg>
        {at && <div className="tip" style={{ left: `${Math.min(73, Math.max(27, (x(on!) / W) * 100))}%` }}><b>Reply {at.no}, {at.r.talk.company}: {at.score}</b><span>Agent: {stance(at.r.m.reading!.label!).label.toLowerCase()}</span><span>Second model: {stance(at.r.m.reading!.second!.label).label.toLowerCase()}</span></div>}
      </div>
      <p className="foot">How far a second model's own reading of each reply is from the agent's. 0 is the same label, 1 the opposite. {high.length ? `Review ${high.length === 1 ? 'reply' : 'replies'} ${high.map((p) => p.no).join(', ')}, above the dashed line.` : 'None is above the dashed review line.'}</p>
      {edits}
    </>
  )
}
