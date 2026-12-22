import { Send, Sparkles } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { api } from '@/lib/api'
import { shareChanged } from '@/lib/diff'
import { moment } from '@/lib/format'
import { SIGNALS } from '@/lib/rubrics'
import { useDesk, type Row } from '@/state'
import { go, link } from '@/ui/go'
import { Button, Card, Dialog, Empty, Out, Segments, SignalBar, Tag } from '@/ui/kit'
import { MissingContacts } from '@/ui/Contacts'
import { Diff } from '@/ui/Diff'

export function Drafts({ id }: { id: string }) {
  const d = useDesk()
  const waiting = useMemo(() => d.rows.filter((r) => r.status === 'draft' || r.status === 'failed').sort((a, b) => b.score - a.score), [d.rows])
  const decided = useMemo(() => d.rows.filter((r) => r.review).sort((a, b) => Date.parse(b.review!.at) - Date.parse(a.review!.at)), [d.rows])
  const asked = decided.some((r) => r.lead.id === id && !waiting.includes(r)) ? 'decided' : 'waiting'
  const [tab, setTab] = useState<'waiting' | 'decided'>(asked)
  useEffect(() => { if (id) setTab(asked) }, [id, asked])
  const list = tab === 'waiting' ? waiting : decided
  const at = Math.max(0, list.findIndex((r) => r.lead.id === id))
  const row = list[at]

  return (
    <>
      <header className="page-head"><h1>Drafts</h1>
        <Segments label="Drafts" value={tab} onChange={(t) => { setTab(t); go('drafts') }} options={[{ value: 'waiting', label: 'To approve', count: waiting.length }, { value: 'decided', label: 'Decided', count: decided.length }]} />
      </header>
      {!d.canSend && <p className="banner">Sending isn't set up yet. The backend still needs {d.outreach.missing.join(', ')}. You can read and reject drafts meanwhile.</p>}
      {tab === 'waiting' && <MissingContacts />}
      {!row ? <Card><Empty title={tab === 'waiting' ? 'No drafts waiting' : 'No decisions yet'}>{tab === 'waiting' ? <>Every draft is dealt with. <a href={link('leads')}>Find new leads</a> to get more.</> : 'Approve, edit or reject a draft and it shows up here.'}</Empty></Card> : (
        <div className="desk">
          <Card className="list-card"><ul className="rows picks">
            {list.map((r) => (
              <li key={r.lead.id}><a href={link('drafts', r.lead.id)} aria-current={r === row ? 'true' : undefined}>
                <span className="row-main"><strong>{r.lead.company}</strong><span className="sub">{r.lead.contact?.title}</span></span>
                {tab === 'waiting' ? <span className="row-end">{r.status === 'failed' ? <Tag tone="bad">Not sent</Tag> : r.score}</span> : <Decision row={r} />}
              </a></li>
            ))}
          </ul></Card>
          {tab === 'waiting' ? <Editor key={`${row.lead.id}|${row.lead.draft?.body}`} row={row} next={list[at + 1]?.lead.id ?? list[at - 1]?.lead.id ?? ''} /> : <Decided row={row} />}
          <Evidence row={row} />
        </div>
      )}
    </>
  )
}

function Decision({ row }: { row: Row }) {
  const r = row.review!
  return <span className="row-end">{r.action === 'edited' ? <Tag tone="gold">Edited {r.share}%</Tag> : r.action === 'rejected' ? <Tag tone="bad">Rejected</Tag> : <Tag tone="good">As written</Tag>}</span>
}

function Editor({ row, next }: { row: Row; next: string }) {
  const d = useDesk()
  const { lead } = row
  const draft = lead.draft!
  const [subject, setSubject] = useState(draft.subject)
  const [body, setBody] = useState(draft.body)
  const [why, setWhy] = useState('')
  const [asking, setAsking] = useState<'send' | 'reject' | null>(null)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState('')
  const edited = body.trim() !== draft.body.trim() || subject.trim() !== draft.subject.trim()
  const share = shareChanged(draft.body, body)
  const to = d.outreach.testMode ? d.outreach.testInbox : lead.contact!.email

  const run = async (name: string, what: () => Promise<unknown>, done: string, leave = true) => {
    setBusy(name)
    setAsking(null)
    const ok = await d.act(what, done)
    setBusy('')
    if (ok && leave) go('drafts', next)
  }
  return (
    <Card className="editor">
      <header className="editor-head">
        <div><h2>{lead.company}</h2><p className="sub">To {lead.contact!.name}, {lead.contact!.title} at {lead.contact!.email}</p></div>
        <Button busy={busy === 'rewrite'} disabled={!d.canSend || edited || !!busy} title={edited ? 'Undo your edits first: a rewrite replaces the draft' : undefined} onClick={() => run('rewrite', () => api.rewrite(lead.id), 'Draft rewritten', false)}><Sparkles size={15} aria-hidden />{busy === 'rewrite' ? 'Rewriting' : 'Rewrite with AI'}</Button>
      </header>
      {row.status === 'failed' && <p className="error" role="alert">Last try failed: {row.talk?.needs || 'no reason given'}</p>}
      <label className="field"><span>Subject</span><input value={subject} onChange={(e) => setSubject(e.target.value)} /></label>
      <label className="field"><span>Email</span><textarea value={body} onChange={(e) => setBody(e.target.value)} rows={15} /></label>
      {edited && (
        <div className="edited">
          <p><b>{share}% of words changed.</b> <button type="button" className="text-btn" onClick={() => { setSubject(draft.subject); setBody(draft.body) }}>Undo edits</button></p>
          <label className="field"><span>What did you change, and why? The next drafts learn from it.</span><input value={why} onChange={(e) => setWhy(e.target.value)} placeholder="Optional" /></label>
        </div>
      )}
      <footer className="editor-foot">
        <Button disabled={!!busy} onClick={() => setAsking('reject')}>Reject</Button>
        <Button kind="primary" busy={busy === 'send'} disabled={!d.canSend || !subject.trim() || !body.trim() || !!busy} onClick={() => setAsking('send')}><Send size={15} aria-hidden />{busy === 'send' ? 'Sending' : 'Approve and send'}</Button>
      </footer>
      {asking === 'send' && (
        <Dialog title={`Send to ${d.outreach.testMode ? 'the test inbox' : lead.contact!.name}?`} onClose={() => setAsking(null)} actions={<>
          <Button onClick={() => setAsking(null)}>Cancel</Button>
          <Button kind="primary" onClick={() => run('send', () => api.send(lead.id, subject, body, why), `Sent: ${lead.company}`)}>Send email</Button>
        </>}>
          <dl className="facts"><dt>To</dt><dd>{to}</dd><dt>Subject</dt><dd>{subject}</dd></dl>
          <p>{d.outreach.testMode ? `Test mode is on, so ${lead.contact!.name} won't get it.` : 'This goes to a real person and can\'t be taken back.'} The agent answers replies from then on.</p>
        </Dialog>
      )}
      {asking === 'reject' && (
        <Dialog title={`Reject the draft for ${lead.company}?`} onClose={() => setAsking(null)} actions={<>
          <Button onClick={() => setAsking(null)}>Cancel</Button>
          <Button kind="danger" disabled={!reason.trim()} onClick={() => run('reject', () => api.reject(lead.id, reason), `Rejected: ${lead.company}`)}>Reject draft</Button>
        </>}>
          <label className="field"><span>What is wrong with it? The next drafts learn from it.</span><textarea rows={3} autoFocus value={reason} onChange={(e) => setReason(e.target.value)} /></label>
        </Dialog>
      )}
    </Card>
  )
}

function Decided({ row }: { row: Row }) {
  const d = useDesk()
  const r = row.review!
  return (
    <Card className="editor">
      <header className="editor-head">
        <div><h2>{row.lead.company}</h2><p className="sub">{r.action === 'rejected' ? 'Rejected' : r.action === 'edited' ? 'Edited and sent' : 'Sent as written'} on {moment(r.at)}</p></div>
        {row.status === 'rejected' && <Button onClick={() => void d.act(() => api.undoReject(r.id), 'Back in the drafts to approve').then((ok) => ok && go('drafts', r.id))}>Undo rejection</Button>}
        {row.talk && row.status !== 'rejected' && <a className="btn btn-plain" href={link('conversations', r.id)}>Open the conversation</a>}
      </header>
      {r.why && <p className="why"><b>Reason</b> {r.why}</p>}
      {!!r.changes?.length && <p className="tags">{r.changes.map((c) => <Tag key={c.label} tone="plain">{c.label}: {c.note}</Tag>)}</p>}
      <Diff before={r.before} after={r.action === 'edited' ? r.after : r.before} />
    </Card>
  )
}

function Evidence({ row }: { row: Row }) {
  const { lead } = row
  const found = SIGNALS.filter((s) => lead.signals[s.id]?.evidence)
  return (
    <Card title="What the draft rests on" className="side">
      <p className="detail-score"><b>{row.score}</b><span><a href={link('leads', lead.id)}>All lead details</a><SignalBar lead={lead} big /></span></p>
      {lead.draft && <dl className="facts"><dt>Hook</dt><dd>{lead.draft.hook}</dd></dl>}
      <ul className="evidence">{found.map((s) => <li key={s.id} className={`ev-${lead.signals[s.id].verdict}`}><span className="ev-top"><span>{s.label}</span></span><blockquote>{lead.signals[s.id].evidence} {lead.signals[s.id].source && <Out href={lead.signals[s.id].source}>Source</Out>}</blockquote></li>)}</ul>
      {!!lead.contact?.research?.length && <><h3>About {lead.contact.name}</h3><ul className="evidence">{lead.contact.research.map((f, i) => <li key={i}><span className="ev-top"><span>{f.note}</span></span><blockquote>{f.quote} <Out href={f.url}>Source</Out></blockquote></li>)}</ul></>}
    </Card>
  )
}
