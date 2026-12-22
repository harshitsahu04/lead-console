import { useMemo } from 'react'
import { pieces } from '@/lib/diff'

export function Diff({ before, after }: { before: string; after: string }) {
  const parts = useMemo(() => pieces(before, after), [before, after])
  return <div className="letter">{parts.map((p, i) => (p.kind === 'gone' ? <del key={i}>{p.text}</del> : p.kind === 'new' ? <ins key={i}>{p.text}</ins> : <span key={i}>{p.text}</span>))}</div>
}
