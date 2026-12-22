import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource-variable/geist'
import '@fontsource-variable/geist-mono'
import '@fontsource-variable/eb-garamond'
import '@fontsource-variable/eb-garamond/wght-italic.css'
import './index.css'
import App from './App.tsx'
import { installSessionTokenFetch } from './lib/sessionToken'

installSessionTokenFetch()

// Pages load on demand. If the UI was rebuilt while this window was open their old files are gone:
// reload once to pick up the new ones.
window.addEventListener('vite:preloadError', (e) => {
  const last = Number(sessionStorage.getItem('alfred_reloaded_at') || 0)
  if (Date.now() - last < 15000) return
  sessionStorage.setItem('alfred_reloaded_at', String(Date.now()))
  e.preventDefault()
  window.location.reload()
})

if (new URLSearchParams(window.location.search).get('mode') === 'island' || window.location.pathname.includes('/island')) {
  document.documentElement.classList.add('island-mode')
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
