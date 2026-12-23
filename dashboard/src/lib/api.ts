import type { Draft, Lead, Outreach, Review, Run } from './types'

const API = ((import.meta.env.VITE_LEADS_API as string | undefined) || 'http://localhost:8000').replace(/\/$/, '')
export const apiAddress = API

/** The desk key guards the backend. It stays in this browser. */
const KEY = 'lead-console.key'
export const deskKey = {
  get() { try { return localStorage.getItem(KEY) ?? '' } catch { return '' } },
  set(k: string) { try { localStorage.setItem(KEY, k.trim()) } catch { /* private window: asked again next time */ } },
  clear() { try { localStorage.removeItem(KEY) } catch { /* nothing kept */ } },
}
/** A header can't carry characters such as curly quotes. */
export const sendableKey = (k: string) => /^[\x20-\x7e\xa0-\xff]+$/.test(k.trim())

export class NeedsKey extends Error {}
export class Unreachable extends Error {}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const key = deskKey.get()
  const headers: Record<string, string> = { ...(key ? { 'x-desk-key': key } : {}), ...(init.body ? { 'content-type': 'application/json' } : {}) }
  let res: Response
  try {
    res = await fetch(`${API}${path}`, { ...init, headers })
  } catch (e) {
    if (init.signal?.aborted) throw e
    throw new Unreachable(`No answer from the backend at ${API}.`)
  }
  if (res.status === 401) throw new NeedsKey(key ? 'That key was refused.' : '')
  if (!res.ok) {
    const detail = await res.json().then((b) => b?.detail, () => null)
    throw new Error(typeof detail === 'string' ? detail : `The backend answered ${res.status}.`)
  }
  return (await res.json()) as T
}
const post = <T,>(path: string, body: unknown = {}) => call<T>(path, { method: 'POST', body: JSON.stringify(body) })
const id = encodeURIComponent

export const api = {
  leads: () => call<Lead[]>('/leads'),
  outreach: () => call<Outreach>('/outreach'),
  reviews: () => call<Review[]>('/reviews'),
  runs: () => call<Run[]>('/runs'),
  latestRun: () => call<Run>('/runs/latest'),
  run: (n: number) => call<Run>(`/runs/${n}`),
  startRun: () => post<Run>('/runs'),
  sendBest: (run: number) => post<{ target: number; sent: number; errors: string[] }>(`/runs/${run}/dispatch`),
  send: (lead: string, subject: string, body: string, why: string) => post<{ status: string }>(`/leads/${id(lead)}/send`, { subject, body, why }),
  rewrite: (lead: string) => post<Draft>(`/leads/${id(lead)}/draft`),
  /** One named person's address at the lead's company. Uses a Hunter credit when it finds one, and saves nothing. */
  findEmail: (lead: string, name: string) => post<{ email: string; title: string; note: string }>(`/leads/${id(lead)}/email`, { name }),
  /** Look for a saved lead's contact again, or save the one given; then it's drafted. */
  contact: (lead: string, person?: { name: string; title: string; email: string; foundBy?: 'You' | 'Hunter'; note?: string }) => call<Lead>(`/leads/${id(lead)}/contact`, { method: 'POST', ...(person ? { body: JSON.stringify(person) } : {}) }),
  reject: (lead: string, why: string) => post<Review>(`/leads/${id(lead)}/reject`, { why }),
  undoReject: (lead: string) => call<{ ok: boolean }>(`/leads/${id(lead)}/review`, { method: 'DELETE' }),
  checkReplies: () => post<{ checked: number; changed: number; errors: string[] }>('/outreach/check'),
  answer: (lead: string, text: string) => post<{ status: string }>(`/outreach/${id(lead)}/reply`, { text }),
  resolve: (lead: string, action: 'resume' | 'close') => post<{ status: string }>(`/outreach/${id(lead)}/resolve`, { action }),
}

const pause = (ms: number, signal: AbortSignal) => new Promise<void>((done) => {
  const t = setTimeout(done, ms)
  signal.addEventListener('abort', () => { clearTimeout(t); done() }, { once: true })
})

/** Splits a stream of server-sent events into [event, data] pairs; what's incomplete comes back as `rest`. */
export function readEvents(text: string): { events: [string, string][]; rest: string } {
  const parts = text.split('\n\n')
  const rest = parts.pop() ?? ''
  const events: [string, string][] = []
  for (const p of parts) {
    const lines = p.split('\n')
    const kind = lines.find((l) => l.startsWith('event: '))?.slice(7)
    const data = lines.find((l) => l.startsWith('data: '))?.slice(6)
    if (kind && data !== undefined) events.push([kind, data])
  }
  return { events, rest }
}

/**
 * Conversations as they change. While this is connected the backend also answers new replies within seconds.
 * The backend ends each stream after a few minutes, so this connects again until `signal` is aborted.
 */
export async function listen(on: { outreach: (o: Outreach) => void; problem: (why: string) => void; live: (yes: boolean) => void }, signal: AbortSignal): Promise<void> {
  let misses = 0
  while (!signal.aborted) {
    let heard = false
    try {
      const key = deskKey.get()
      const res = await fetch(`${API}/outreach/stream`, { headers: key ? { 'x-desk-key': key } : {}, signal })
      if (!res.ok || !res.body) throw new Error('no stream')
      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      for (let text = ''; ;) {
        const { done, value } = await reader.read()
        if (done) break
        const read = readEvents(text + decoder.decode(value, { stream: true }))
        text = read.rest
        for (const [kind, data] of read.events) {
          if (kind === 'outreach') { heard = true; on.live(true); on.outreach(JSON.parse(data) as Outreach) }
          if (kind === 'problem') on.problem(JSON.parse(data) as string)
        }
      }
    } catch { /* connect again below */ }
    if (signal.aborted) return
    misses = heard ? 0 : misses + 1
    if (misses) on.live(false)
    await pause(misses ? Math.min(30_000, 3_000 * misses) : 300, signal)
  }
}
