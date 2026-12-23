import { CalendarCheck2, ChartNoAxesColumn, Building2, FilePen, ListFilter, MessagesSquare, Radio, RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { apiAddress, deskKey, sendableKey } from './lib/api'
import { Conversations } from './screens/Conversations'
import { Drafts } from './screens/Drafts'
import { Leads } from './screens/Leads'
import { Live } from './screens/Live'
import { Performance } from './screens/Performance'
import { Shortlist } from './screens/Shortlist'
import { Today } from './screens/Today'
import { useDesk } from './state'
import { link, useRoute, type Screen } from './ui/go'
import { Button } from './ui/kit'
import { SearchPanel } from './ui/SearchPanel'

const NAV: { id: Screen; label: string; Icon: typeof Building2 }[] = [
  { id: 'today', label: 'Today', Icon: CalendarCheck2 },
  { id: 'shortlist', label: 'Shortlisting', Icon: ListFilter },
  { id: 'leads', label: 'Leads', Icon: Building2 },
  { id: 'drafts', label: 'Drafts', Icon: FilePen },
  { id: 'conversations', label: 'Conversations', Icon: MessagesSquare },
  { id: 'performance', label: 'Performance', Icon: ChartNoAxesColumn },
  { id: 'live', label: 'Live results', Icon: Radio },
]

export function App() {
  const d = useDesk()
  const { screen, id } = useRoute()
  const drafts = d.rows.filter((r) => r.status === 'draft' || r.status === 'failed').length
  const waiting = d.outreach.items.filter((t) => t.status === 'needs_you').length
  const count: Partial<Record<Screen, number>> = { drafts, conversations: waiting }
  const label = NAV.find((n) => n.id === screen)!.label
  useEffect(() => { document.title = `${label} | Lead console` }, [label])

  if (d.phase !== 'ready') return <Gate />
  return (
    <div className="shell">
      <nav className="nav" aria-label="Main">
        <div className="brand">Lead console</div>
        <ul>
          {NAV.map(({ id: n, label: l, Icon }) => (
            <li key={n}>
              <a href={link(n)} aria-current={n === screen ? 'page' : undefined}>
                <Icon size={17} strokeWidth={1.75} aria-hidden /><span>{l}</span>
                {!!count[n] && <b aria-label={`${count[n]} waiting for you`}>{count[n]}</b>}
              </a>
            </li>
          ))}
        </ul>
        <div className="nav-foot">
          <p className={d.mailProblem ? 'st st-bad' : d.live ? 'st st-live' : 'st'}>{d.mailProblem ? 'Mailbox trouble' : d.live ? 'Listening for replies' : d.canSend ? 'Connecting to mailbox' : 'Sending not set up'}</p>
          {(d.demo || !d.outreach.testMode) && <p className="nav-mode">{d.demo ? 'Demo data. Nothing leaves this computer.' : 'Live. Emails go to real people.'}</p>}
        </div>
      </nav>
      <main className="main">
        {d.mailProblem && <p className="banner" role="alert">{d.mailProblem}</p>}
        <SearchPanel />
        {screen === 'today' && <Today />}
        {screen === 'shortlist' && <Shortlist id={id} />}
        {screen === 'leads' && <Leads id={id} />}
        {screen === 'drafts' && <Drafts id={id} />}
        {screen === 'conversations' && <Conversations id={id} />}
        {screen === 'performance' && <Performance tab={id} />}
        {screen === 'live' && <Live id={id} />}
      </main>
      <div className="toasts" role="status">{d.toasts.map((t) => <div key={t.id} className={t.bad ? 'toast toast-bad' : 'toast'}>{t.text}</div>)}</div>
    </div>
  )
}

function Gate() {
  const d = useDesk()
  const [key, setKey] = useState('')
  const [wrong, setWrong] = useState('')
  if (d.phase === 'loading') return <div className="gate"><p className="loading"><RefreshCw size={16} aria-hidden /> Loading your leads</p></div>
  if (d.phase === 'down') {
    return (
      <div className="gate"><div className="card gate-card">
        <h1>The backend can't be loaded</h1>
        <p>{d.why}</p>
        <p>Check that it is running, that <code>VITE_LEADS_API</code> is its address (now <code>{apiAddress}</code>), and that <code>ALLOWED_ORIGINS</code> includes <code>{location.origin}</code>.</p>
        <Button kind="primary" onClick={() => void d.open()}>Try again</Button>
      </div></div>
    )
  }
  return (
    <div className="gate">
      <form className="card gate-card" onSubmit={(e) => {
        e.preventDefault()
        if (!sendableKey(key)) return setWrong('Type the key by hand: it has a character that can\'t be sent, such as a curly quote.')
        deskKey.set(key)
        setWrong('')
        void d.open()
      }}>
        <h1>Enter your desk key</h1>
        <p>It is the <code>DESK_KEY</code> set on the backend. This browser remembers it.</p>
        <label className="field"><span>Desk key</span><input type="password" autoFocus value={key} onChange={(e) => setKey(e.target.value)} autoComplete="current-password" /></label>
        {(wrong || d.why) && <p className="error" role="alert">{wrong || d.why}</p>}
        <Button kind="primary" type="submit" disabled={!key.trim()}>Open console</Button>
      </form>
    </div>
  )
}
