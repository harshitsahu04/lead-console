import { createContext, use, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { api, listen, NeedsKey } from './lib/api'
import { leadStatus, type LeadStatus } from './lib/desk'
import { plural } from './lib/format'
import { score } from './lib/rubrics'
import type { Lead, Outreach, Review, Run, Talk } from './lib/types'

const IDLE = 15 * 60_000 // a tab nobody has looked at for this long stops listening
const RUN_LOOK = 1_500
const RUN_MISSES = 20

export interface Toast { id: number; text: string; bad?: boolean }
export interface Row { lead: Lead; score: number; status: LeadStatus; talk?: Talk; review?: Review }
export interface Search { going: boolean; log: string[]; done?: Run; error?: string }

function useDeskState() {
  const [leads, setLeads] = useState<Lead[]>([])
  const [outreach, setOutreach] = useState<Outreach>({ items: [], missing: [], testMode: true, testInbox: '', autoSend: 0 })
  const [reviews, setReviews] = useState<Review[]>([])
  const [runs, setRuns] = useState<Run[]>([])
  const [phase, setPhase] = useState<'loading' | 'ready' | 'key' | 'down'>('loading')
  const [why, setWhy] = useState('')
  const [live, setLive] = useState(false)
  const [mailProblem, setMailProblem] = useState('')
  const [toasts, setToasts] = useState<Toast[]>([])
  const [search, setSearch] = useState<Search | null>(null)
  const searching = useRef(false)
  const next = useRef(1)

  const say = useCallback((text: string, bad = false) => {
    const t = { id: next.current++, text, bad }
    setToasts((all) => [...all.slice(-2), t])
    setTimeout(() => setToasts((all) => all.filter((x) => x.id !== t.id)), bad ? 9_000 : 4_500)
  }, [])

  const refused = useCallback((e: unknown) => {
    if (!(e instanceof NeedsKey)) return false
    setWhy(e.message)
    setPhase('key')
    return true
  }, [])

  const reload = useCallback(async () => {
    // Leads first and alone: on a cold start the backend sets up its storage during that request.
    const l = await api.leads()
    const [o, r, u] = await Promise.all([api.outreach(), api.reviews(), api.runs()])
    setLeads(l); setOutreach(o); setReviews(r); setRuns(u)
    return u
  }, [])

  const follow = useCallback(async (start: () => Promise<Run | null>) => {
    if (searching.current) return
    searching.current = true
    setSearch({ going: true, log: [] })
    let over: Run | null = null
    let failed: unknown = null
    // Locally the answer comes at once and the work goes on in the background; on Vercel the request lasts as long as the run.
    // So look at the newest run meanwhile, whichever it is.
    const asked = start().then((r) => { if (r && r.status !== 'running') over = r }, (e) => { failed = e })
    let misses = 0
    let seen = false
    while (!over) {
      await new Promise((r) => setTimeout(r, RUN_LOOK))
      try {
        const r = await api.latestRun()
        misses = 0
        if (r.status === 'running') { seen = true; failed = null; setSearch({ going: true, log: r.log ?? [] }) }
        else if (failed) break
        else if (seen) over = r
        else if (await Promise.race([asked.then(() => true), new Promise<boolean>((d) => setTimeout(() => d(false), 0))])) over = await api.latestRun() // it finished between two looks
      } catch (e) {
        if (e instanceof NeedsKey || ++misses > RUN_MISSES) { failed = failed ?? e; break }
      }
    }
    searching.current = false
    if (over) {
      const done: Run = over
      const full = done.log ? done : await api.run(done.id).catch(() => done)
      setSearch({ going: false, log: full.log ?? [], done: full, error: full.status === 'failed' ? full.error ?? 'The search failed.' : undefined })
      say(full.status === 'failed' ? `Search failed: ${full.error}` : `Search finished: ${plural(full.stats.saved ?? 0, 'company', 'companies')} saved`, full.status === 'failed')
      await reload().catch(refused)
    } else if (!refused(failed)) setSearch({ going: false, log: [], error: failed instanceof Error ? failed.message : 'The search could not be followed.' })
  }, [reload, refused, say])

  const open = useCallback(async () => {
    setPhase('loading')
    try {
      const u = await reload()
      setPhase('ready')
      if (u[0]?.status === 'running') void follow(async () => null)
    } catch (e) {
      if (!refused(e)) { setWhy(e instanceof Error ? e.message : String(e)); setPhase('down') }
    }
  }, [reload, refused, follow])

  useEffect(() => { void open() }, [open])

  // Listen for replies while someone is looking; without a mailbox, just look now and then.
  const canSend = outreach.missing.length === 0
  useEffect(() => {
    if (phase !== 'ready') return
    let stop: AbortController | null = null
    let idle: ReturnType<typeof setTimeout> | undefined
    const start = () => {
      if (stop) return
      stop = new AbortController()
      if (canSend) void listen({ outreach: setOutreach, problem: setMailProblem, live: setLive }, stop.signal)
    }
    const end = () => { stop?.abort(); stop = null; setLive(false) }
    const seen = () => {
      clearTimeout(idle)
      if (document.hidden) idle = setTimeout(end, IDLE)
      else { start(); void reload().catch(refused) }
    }
    start()
    const look = canSend ? undefined : setInterval(() => { if (!document.hidden) void api.outreach().then(setOutreach, () => {}) }, 60_000)
    document.addEventListener('visibilitychange', seen)
    return () => { document.removeEventListener('visibilitychange', seen); clearTimeout(idle); clearInterval(look); end() }
  }, [phase, canSend, reload, refused])

  const rows = useMemo<Row[]>(() => {
    const talks = new Map(outreach.items.map((t) => [t.leadId, t]))
    const decided = new Map(reviews.map((r) => [r.id, r]))
    return leads.map((lead) => ({ lead, score: score(lead), talk: talks.get(lead.id), review: decided.get(lead.id), status: leadStatus(lead, talks.get(lead.id), decided.get(lead.id)) }))
  }, [leads, outreach.items, reviews])

  /** Do something on the backend, then show how things stand. Resolves to whether it worked. */
  const act = useCallback(async (what: () => Promise<unknown>, done?: string) => {
    try {
      const got = await what()
      const errors = (got as { errors?: string[] } | undefined)?.errors
      if (errors?.length) say(errors[0], true)
      else if (done) say(done)
      return true
    } catch (e) {
      if (!refused(e)) say(e instanceof Error ? e.message : String(e), true)
      return false
    } finally {
      await reload().catch(refused)
    }
  }, [reload, refused, say])

  return {
    leads, outreach, reviews, runs, rows, phase, why, live, mailProblem, toasts, search, canSend, act, say, open,
    demo: outreach.testInbox.endsWith('.example'), // a reserved ending: no real inbox has it
    startSearch: () => void follow(api.startRun),
    hideSearch: () => setSearch(null),
  }
}

type Desk = ReturnType<typeof useDeskState>
const Ctx = createContext<Desk | null>(null)
export const DeskProvider = ({ children }: { children: ReactNode }) => <Ctx value={useDeskState()}>{children}</Ctx>
export function useDesk(): Desk {
  const d = use(Ctx)
  if (!d) throw new Error('useDesk needs a DeskProvider')
  return d
}
