import { Search, UserPlus, UserSearch } from 'lucide-react'
import { useState } from 'react'
import { api } from '@/lib/api'
import { contactTrouble } from '@/lib/desk'
import { plural } from '@/lib/format'
import type { Lead } from '@/lib/types'
import { useDesk } from '@/state'
import { go } from './go'
import { Button, Dialog } from './kit'

const outcome = (l: Lead) => (l.draft && l.contact?.email ? `Draft ready: ${l.company}` : '')
/** What went wrong, for the message at the bottom. */
const failure = (l: Lead) => l.contactNote || `No email address found at ${l.company}.`

export function FindContact({ lead }: { lead: Lead }) {
  const d = useDesk()
  const [busy, setBusy] = useState(false)
  return <Button busy={busy} onClick={async () => { setBusy(true); await d.act(async () => { const l = await api.contact(lead.id); d.say(outcome(l) || failure(l), !outcome(l)) }); setBusy(false) }}><UserSearch size={15} aria-hidden />{busy ? 'Looking' : 'Find contact'}</Button>
}

export function AddContact({ lead }: { lead: Lead }) {
  const d = useDesk()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [p, setP] = useState({ name: lead.contact?.name ?? '', title: lead.contact?.title ?? '', email: '' })
  const [looking, setLooking] = useState(false)
  const [found, setFound] = useState<{ email: string; note: string } | null>(null)
  const [problem, setProblem] = useState('')
  const theirs = !!found && found.email === p.email.trim()
  const find = async () => {
    setLooking(true); setProblem(''); setFound(null)
    try {
      const f = await api.findEmail(lead.id, p.name)
      setFound(f)
      setP((was) => ({ ...was, email: f.email, title: was.title.trim() ? was.title : f.title }))
    } catch (e) { setProblem(e instanceof Error ? e.message : String(e)) }
    setLooking(false)
  }
  const ready = p.name.trim() && p.title.trim() && /^\S+@\S+\.\S+$/.test(p.email.trim())
  const save = async () => {
    setBusy(true)
    const ok = await d.act(() => api.contact(lead.id, theirs ? { ...p, foundBy: 'Hunter', note: found.note } : p), `Draft ready: ${lead.company}`)
    setBusy(false)
    if (ok) { setOpen(false); go('drafts', lead.id) }
  }
  return (
    <>
      <Button onClick={() => setOpen(true)}><UserPlus size={15} aria-hidden />Add by hand</Button>
      {open && (
        <Dialog title={`Who to email at ${lead.company}`} onClose={() => setOpen(false)} actions={<><Button onClick={() => setOpen(false)}>Cancel</Button><Button kind="primary" disabled={!ready} busy={busy} onClick={save}>{busy ? 'Writing the draft' : 'Save and draft'}</Button></>}>
          <label className="field"><span>Full name</span><input autoFocus value={p.name} onChange={(e) => setP({ ...p, name: e.target.value })} /></label>
          <label className="field"><span>Job title</span><input value={p.title} onChange={(e) => setP({ ...p, title: e.target.value })} placeholder="CTO" /></label>
          <label className="field"><span>Work email</span><input type="email" value={p.email} onChange={(e) => setP({ ...p, email: e.target.value })} placeholder={`name@${lead.domain}`} /></label>
          <div className="finder">
            <Button busy={looking} disabled={!/\S\s+\S/.test(p.name.trim())} onClick={() => void find()}><Search size={15} aria-hidden />{looking ? 'Asking Hunter' : 'Find email with Hunter'}</Button>
            <p className={problem ? 'error' : 'hint'} role="status">{problem || (theirs ? found.note || 'Found, and Hunter confirmed it works.' : 'Needs a first and last name. Uses 1 Hunter credit if it finds one.')}</p>
          </div>
        </Dialog>
      )}
    </>
  )
}

/** Qualified companies that never got a contact, why, and a way to try them all again. */
export function MissingContacts() {
  const d = useDesk()
  const [done, setDone] = useState<number | null>(null)
  const stuck = d.rows.filter((r) => r.status === 'no_contact').sort((a, b) => b.score - a.score)
  if (!stuck.length) return null
  const why = stuck.map((r) => contactTrouble(r.lead)).find(Boolean)
  const all = async () => {
    let drafts = 0
    let stop = ''
    await d.act(async () => {
      for (const [i, r] of stuck.entries()) {
        setDone(i)
        const l = await api.contact(r.lead.id)
        if (outcome(l)) drafts++
        else if (!l.contact && (stop = contactTrouble(l))) break // the provider refused, and would refuse the rest too
      }
    })
    setDone(null)
    d.say(stop || `${plural(drafts, 'draft')} ready from ${plural(stuck.length, 'company', 'companies')}`, !!stop)
  }
  return (
    <section className="banner banner-row" aria-label="Leads without a contact">
      <div><b>{plural(stuck.length, 'qualified company has', 'qualified companies have')} nobody to email, so no draft was written.</b>{why && <> {why}</>}</div>
      <Button busy={done !== null} onClick={all}><UserSearch size={15} aria-hidden />{done === null ? 'Find contacts' : `Looking, ${done + 1} of ${stuck.length}`}</Button>
    </section>
  )
}
