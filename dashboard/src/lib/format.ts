const date = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' })
const dated = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
const clock = new Intl.DateTimeFormat('en-GB', { hour: 'numeric', minute: '2-digit', hour12: true })
const weekday = new Intl.DateTimeFormat('en-GB', { weekday: 'short' })

export const day = (at: string | number) => date.format(new Date(at))
export const fullDay = (at: string | number) => dated.format(new Date(at))
export const time = (at: string | number) => clock.format(new Date(at))
export const dayName = (at: string | number) => weekday.format(new Date(at))
const exact = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
/** To the second today, else the date and time. */
export const stamp = (at: string, now = Date.now()) => (new Date(at).toDateString() === new Date(now).toDateString() ? exact.format(new Date(at)) : moment(at))
export const took = (ms: number) => { const s = Math.round(ms / 1000); return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min${s % 60 ? ` ${s % 60} s` : ''}` }
export const moment = (at: string | number) => `${day(at)}, ${time(at)}`

export function ago(at: string, now = Date.now()): string {
  const min = Math.round((now - Date.parse(at)) / 60_000)
  if (min < 1) return 'now'
  if (min < 60) return `${min} min`
  if (min < 24 * 60) return `${Math.round(min / 60)} h`
  if (min < 7 * 24 * 60) return `${Math.round(min / 1440)} d`
  return day(at)
}
/** "today", "tomorrow" or the date. */
export function when(at: string, now = Date.now()): string {
  const days = Math.round((new Date(at).setHours(0, 0, 0, 0) - new Date(now).setHours(0, 0, 0, 0)) / 86_400_000)
  return days === 0 ? 'Today' : days === 1 ? 'Tomorrow' : `${dayName(at)} ${day(at)}`
}
export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`
export const percent = (n: number, of: number) => (of ? `${Math.round((n / of) * 100)}%` : '0%')
/** Addresses come from other people's pages, so only web ones become links. */
export const safeLink = (url?: string | null) => (url && /^https?:\/\//i.test(url) ? url : undefined)
