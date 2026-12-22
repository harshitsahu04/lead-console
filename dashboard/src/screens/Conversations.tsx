import { RefreshCw, Video } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '@/lib/api'
import { hasReplied, LEAD_STATUS, meetings, reading, realReplies } from '@/lib/desk'
import { ago, moment, plural, safeLink, time, when } from '@/lib/format'
import type { Talk } from '@/lib/types'
import { useDesk } from '@/state'
import { link } from '@/ui/go'
import { Button, Card, Dialog, Empty, Segments, Tag } from '@/ui/kit'

type Filter = 'all' | 'needs_you' | 'waiting' | 'booked' | 'closed'
const last = (t: Talk) => t.messages[t.messages.length - 1]?.at ?? t.approvedAt

export function Conversations({ id }: { id: string }) {
  const d = useDesk()
  const items = d.outreach.items
  const [filter, setFilter] = useState<Filter>('all')
  const [view, setView] = useState<'talks' | 'meetings'>('talks')
  const [checking, setChecking] = useState(false)
  useEffect(() => { if (id) { setView('talks'); setFilter('all') } }, [id])
  const sorted = useMemo(() => [...items].sort((a, b) => +(b.status === 'needs_you') - +(a.status === 'needs_you') || Date.parse(last(b)) - Date.parse(last(a))), [items])
  const match = (t: Talk, f: Filter) => f === 'all' || t.status === f || (f === 'waiting' && (t.status === 'sending' || t.status === 'failed'))
  const list = sorted.filter((t) => match(t, filter))
  const talk = list.find((t) => t.leadId === id) ?? list[0]
  const n = (f: Filter) => items.filter((t) => match(t, f)).length

  return (
    <>
      <header className="page-head"><h1>Conversations</h1>
        <Segments label="View" value={view} onChange={setView} options={[{ value: 'talks', label: 'Emails' }, { value: 'meetings', label: 'Meetings', count: meetings(items).ahead.length }]} />
        <Button busy={checking} disabled={!d.canSend} onClick={async () => { setChecking(true); await d.act(async () => { const r = await api.checkReplies(); if (!r.errors.length) d.say(r.changed ? `${plural(r.changed, 'conversation')} changed` : 'No new replies'); return r }); setChecking(false) }}><RefreshCw size={15} aria-hidden />Check replies</Button>
      </header>
      {view === 'meetings' ? <Meetings items={items} /> : !items.length ? <Card><Empty title="No conversations yet">Approve a draft to start one. <a href={link('drafts')}>Go to drafts</a></Empty></Card> : (
        <>
          <div className="tools"><Segments label="Status" value={filter} onChange={setFilter} options={[{ value: 'all', label: 'All', count: n('all') }, { value: 'needs_you', label: 'Needs you', count: n('needs_you') }, { value: 'waiting', label: 'Open', count: n('waiting') }, { value: 'booked', label: 'Booked', count: n('booked') }, { value: 'closed', label: 'Closed', count: n('closed') }]} /></div>
          {!talk ? <Card><Empty title="None with this status" /></Card> : (
            <div className="desk">
              <Card className="list-card"><ul className="rows picks">
                {list.map((t) => (
                  <li key={t.leadId}><a href={link('conversations', t.leadId)} aria-current={t === talk ? 'true' : undefined}>
                    <span className="row-main"><strong>{t.company}</strong><span className="sub">{t.contact}</span></span>
                    <span className="row-end">{t.status === 'needs_you' ? <Tag tone="alert">Needs you</Tag> : ago(last(t))}</span>
                  </a></li>
                ))}
              </ul></Card>
              <Thread key={talk.leadId} talk={talk} />
              <Reading talk={talk} />
            </div>
          )}
        </>
      )}
    </>
  )
}

function Thread({ talk }: { talk: Talk }) {
  const d = useDesk()
  const [text, setText] = useState('')
  const [busy, setBusy] = useState('')
  const [closing, setClosing] = useState(false)
  const end = useRef<HTMLDivElement>(null)
  const n = talk.messages.length
  useEffect(() => { end.current?.parentElement?.scrollTo({ top: end.current.offsetTop }) }, [n])
  const run = async (name: string, what: () => Promise<unknown>, done: string) => {
    setBusy(name); setClosing(false)
    if (await d.act(what, done)) setText('')
    setBusy('')
  }
  return (
    <Card className={talk.status === 'needs_you' ? 'thread thread-open' : 'thread'}>
      <header className="editor-head">
        <div><h2>{talk.subject}</h2><p className="sub">{talk.contact}, {talk.title} at {talk.company}</p></div>
        <Tag tone={LEAD_STATUS[talk.status].tone}>{LEAD_STATUS[talk.status].label}</Tag>
      </header>
      <div className="messages">
        {talk.messages.map((m, i) => (m.from === 'step'
          ? <p key={i} className="step">{m.text}<time dateTime={m.at}>{moment(m.at)}</time></p>
          : <article key={i} className={`msg msg-${m.from}`}><header><b>{m.from === 'us' ? 'Us' : talk.contact}</b>{m.by && m.by !== talk.to && <span>from {m.by}</span>}<time dateTime={m.at}>{moment(m.at)}</time></header><p>{m.text}</p></article>))}
        <div ref={end} />
      </div>
      {talk.status === 'needs_you' && (
        <footer className="answer">
          <p className="needs"><b>Handed to you.</b> {talk.needs}</p>
          <label className="field"><span>Your answer</span><textarea rows={4} value={text} onChange={(e) => setText(e.target.value)} placeholder={`Hi ${talk.contact.split(' ')[0]},`} /></label>
          <div className="answer-foot">
            <Button disabled={!!busy} onClick={() => setClosing(true)}>Close conversation</Button>
            <Button disabled={!!busy} busy={busy === 'resume'} onClick={() => run('resume', () => api.resolve(talk.leadId, 'resume'), 'Handed back to the agent')}>Hand back to agent</Button>
            <Button kind="primary" disabled={!text.trim() || !!busy || !d.canSend} busy={busy === 'send'} onClick={() => run('send', () => api.answer(talk.leadId, text), 'Answer sent')}>{busy === 'send' ? 'Sending' : `Send to ${talk.test ? 'test inbox' : talk.contact.split(' ')[0]}`}</Button>
          </div>
        </footer>
      )}
      {closing && <Dialog title={`Close the conversation with ${talk.company}?`} onClose={() => setClosing(false)} actions={<><Button onClick={() => setClosing(false)}>Cancel</Button><Button kind="danger" onClick={() => run('close', () => api.resolve(talk.leadId, 'close'), 'Conversation closed')}>Close conversation</Button></>}><p>The agent stops reading replies from {talk.contact}. No email is sent.</p></Dialog>}
    </Card>
  )
}

function Reading({ talk }: { talk: Talk }) {
  const r = reading(talk)
  const s = talk.state
  const steps = talk.messages.filter((m) => m.from === 'step')
  return (
    <Card title="Response analysis" className="side">
      <p className="stance"><Tag tone={r.tone}>{r.stance}</Tag><span>{r.next}</span></p>
      <dl className="facts">
        <dt>Sent</dt><dd>{moment(talk.approvedAt)}</dd>
        <dt>Goes to</dt><dd>{talk.to}{talk.test ? ' (test inbox)' : ''}</dd>
        <dt>Delivery</dt><dd>{talk.delivery ? `Failed: ${talk.delivery}` : hasReplied(talk) ? 'Arrived, they answered' : 'No failure reported'}</dd>
        <dt>Replies</dt><dd>{realReplies(talk)}</dd>
        <dt>Calendar</dt><dd>{s.calendar_checked ? 'Checked for the last reply' : 'Not checked yet'}</dd>
        <dt>Times offered</dt><dd>{s.times_proposed.length ? s.times_proposed.map((t) => <span key={t} className="line">{when(t)}, {time(t)}</span>) : 'None'}</dd>
        <dt>CRM outcome</dt><dd>{s.crm_logged ? 'Recorded' : 'Not yet'}</dd>
      </dl>
      {talk.meeting && <div className="booked"><b>{talk.meeting.label}</b><span className="sub">{plural(Math.round((Date.parse(talk.meeting.end) - Date.parse(talk.meeting.start)) / 60_000), "minute")}</span>{safeLink(talk.meeting.meet) && <a className="btn btn-plain" href={safeLink(talk.meeting.meet)} target="_blank" rel="noopener noreferrer"><Video size={15} aria-hidden />Join the call</a>}</div>}
      {!!steps.length && <><h3>What the agent did</h3><ol className="log">{steps.map((m, i) => <li key={i} className="log-quiet"><span>{m.text}</span><time dateTime={m.at}>{ago(m.at)}</time></li>)}</ol></>}
      <p><a href={link('leads', talk.leadId)}>All lead details</a></p>
    </Card>
  )
}

function Meetings({ items }: { items: Talk[] }) {
  const { ahead, past } = meetings(items)
  const table = (list: Talk[]) => (
    <div className="scroll"><table className="table"><thead><tr><th>When</th><th>Company</th><th>With</th><th>Call</th></tr></thead><tbody>
      {list.map((t) => <tr key={t.leadId}><td className="nowrap"><b>{when(t.meeting!.start)}</b>, {time(t.meeting!.start)}</td><td><a href={link('conversations', t.leadId)}>{t.company}</a></td><td>{t.contact}<span className="sub">{t.title}</span></td><td>{safeLink(t.meeting!.meet) ? <a href={safeLink(t.meeting!.meet)} target="_blank" rel="noopener noreferrer">Join</a> : 'In your calendar'}</td></tr>)}
    </tbody></table></div>
  )
  return (
    <div className="stack">
      <Card title="Coming up">{ahead.length ? table(ahead) : <Empty title="No meetings ahead">The agent books them when a prospect picks a time.</Empty>}</Card>
      {!!past.length && <Card title="Past">{table(past)}</Card>}
    </div>
  )
}
