import { useSyncExternalStore } from 'react'

export type Screen = 'today' | 'shortlist' | 'leads' | 'drafts' | 'conversations' | 'performance' | 'live'
const SCREENS: Screen[] = ['today', 'shortlist', 'leads', 'drafts', 'conversations', 'performance', 'live']

export const link = (screen: Screen, id = '') => `#/${screen}${id ? `/${encodeURIComponent(id)}` : ''}`
export const go = (screen: Screen, id = '') => { location.hash = link(screen, id) }

const watch = (f: () => void) => { addEventListener('hashchange', f); return () => removeEventListener('hashchange', f) }
export function useRoute(): { screen: Screen; id: string } {
  const [, screen = '', id = ''] = useSyncExternalStore(watch, () => location.hash).split('/')
  let name = ''
  try { name = decodeURIComponent(id) } catch { /* a mistyped address */ }
  return { screen: SCREENS.find((s) => s === screen) ?? 'today', id: name }
}
