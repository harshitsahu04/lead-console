/** Share of words changed, 0 to 100. The same rule as share_changed in backend/leaddesk/drafts/reviews.py. */
const words = (t: string) => t.toLowerCase().match(/[\p{L}\p{N}]+(?:'[\p{L}\p{N}]+)*'?|'[\p{L}\p{N}]+/gu) ?? []

export function shareChanged(before: string, after: string): number {
  const a = words(before)
  const b = words(after)
  if (!a.length && !b.length) return 0
  const row = new Array<number>(b.length + 1).fill(0)
  for (const x of a) {
    let prev = 0
    for (let j = 1; j <= b.length; j++) {
      const old = row[j]
      row[j] = x === b[j - 1] ? prev + 1 : Math.max(row[j], row[j - 1])
      prev = old
    }
  }
  return Math.floor((1 - row[b.length] / Math.max(a.length, b.length)) * 100 + 0.5)
}

export interface Piece { kind: 'same' | 'gone' | 'new'; text: string }
/** What was taken out and put in, word by word, for showing an edit. */
export function pieces(before: string, after: string): Piece[] {
  const a = before.split(/(\s+)/)
  const b = after.split(/(\s+)/)
  const t = Array.from({ length: a.length + 1 }, () => new Uint16Array(b.length + 1))
  for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--) t[i][j] = a[i] === b[j] ? t[i + 1][j + 1] + 1 : Math.max(t[i + 1][j], t[i][j + 1])
  const out: Piece[] = []
  const add = (kind: Piece['kind'], text: string) => {
    const last = out[out.length - 1]
    if (last?.kind === kind) last.text += text
    else out.push({ kind, text })
  }
  let i = 0
  let j = 0
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) { add('same', a[i++]); j++ }
    else if (i < a.length && (j >= b.length || t[i + 1][j] >= t[i][j + 1])) add('gone', a[i++])
    else add('new', b[j++])
  }
  return tidy(out)
}

/** A rewritten passage shares a word here and there with the old one. Show it as one old and one new passage, not word by word. */
function tidy(parts: Piece[]): Piece[] {
  const out: Piece[] = []
  let gone = ''
  let fresh = ''
  const flush = () => {
    if (gone) out.push({ kind: 'gone', text: gone })
    if (fresh) out.push({ kind: 'new', text: fresh })
    gone = fresh = ''
  }
  parts.forEach((p, i) => {
    if (p.kind === 'gone') gone += p.text
    else if (p.kind === 'new') fresh += p.text
    else if ((gone || fresh) && i < parts.length - 1 && !p.text.includes('\n') && words(p.text).length <= 2) { gone += p.text; fresh += p.text }
    else { flush(); out.push(p) }
  })
  flush()
  return out
}
