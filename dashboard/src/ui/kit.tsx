import { X } from 'lucide-react'
import { useEffect, useRef, type ButtonHTMLAttributes, type ReactNode } from 'react'
import type { Tone } from '@/lib/desk'
import { safeLink } from '@/lib/format'
import { points, SIGNALS } from '@/lib/rubrics'
import type { Lead } from '@/lib/types'

export function Button({ kind = 'plain', busy, children, className = '', ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { kind?: 'primary' | 'plain' | 'danger' | 'bare'; busy?: boolean }) {
  return <button type="button" {...rest} disabled={rest.disabled || busy} aria-busy={busy || undefined} className={`btn btn-${kind} ${className}`}>{children}</button>
}
export const Tag = ({ tone, children }: { tone: Tone; children: ReactNode }) => <span className={`tag tag-${tone}`}>{children}</span>

export const Card = ({ title, note, action, children, className = '' }: { title?: string; note?: ReactNode; action?: ReactNode; children: ReactNode; className?: string }) => (
  <section className={`card ${className}`}>
    {title && <header className="card-head"><h2>{title}</h2>{note && <span className="note">{note}</span>}{action && <div className="card-action">{action}</div>}</header>}
    {children}
  </section>
)
export const Empty = ({ title, children }: { title: string; children?: ReactNode }) => <div className="empty"><strong>{title}</strong>{children && <p>{children}</p>}</div>

export function Out({ href, children }: { href?: string | null; children: ReactNode }) {
  const url = safeLink(href)
  return url ? <a href={url} target="_blank" rel="noopener noreferrer">{children}</a> : <>{children}</>
}

/** The six signals in one strip: each as wide as its weight, filled as far as the evidence goes. */
export function SignalBar({ lead, big = false }: { lead: Lead; big?: boolean }) {
  const said = SIGNALS.map((s) => `${s.label} ${points(s.weight, lead.signals[s.id]?.verdict ?? 'none')} of ${s.weight}`).join(', ')
  return (
    <span className={`signals ${big ? 'signals-big' : ''}`} role="img" aria-label={said} title={said}>
      {SIGNALS.map((s) => <span key={s.id} style={{ flexGrow: s.weight }} className={`sig sig-${lead.signals[s.id]?.verdict ?? 'none'}`} />)}
    </span>
  )
}

export function Segments<T extends string>({ value, onChange, options, label }: { value: T; onChange: (v: T) => void; options: { value: T; label: string; count?: number }[]; label: string }) {
  return (
    <div className="segments" role="group" aria-label={label}>
      {options.map((o) => <button key={o.value} type="button" aria-pressed={o.value === value} onClick={() => onChange(o.value)}>{o.label}{o.count !== undefined && <span className="count">{o.count}</span>}</button>)}
    </div>
  )
}

export function Dialog({ title, onClose, children, actions }: { title: string; onClose: () => void; children: ReactNode; actions: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const el = ref.current
    if (el && !el.open) el.showModal()
    return () => el?.close()
  }, [])
  return (
    <dialog ref={ref} className="dialog" aria-label={title} onCancel={(e) => { e.preventDefault(); onClose() }} onClick={(e) => { if (e.target === ref.current) onClose() }}>
      <div className="dialog-in">
        <header><h2>{title}</h2><button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><X size={16} /></button></header>
        <div className="dialog-body">{children}</div>
        <footer>{actions}</footer>
      </div>
    </dialog>
  )
}
