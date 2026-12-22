import '@fontsource-variable/hanken-grotesk'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import { DeskProvider } from './state'
import './styles.css'

createRoot(document.getElementById('root')!).render(<StrictMode><DeskProvider><App /></DeskProvider></StrictMode>)
