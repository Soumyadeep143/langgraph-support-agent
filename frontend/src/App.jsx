import React, { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './api.js'
import Icon from './components/icons.jsx'
import { Badge, StatusPill, Toasts } from './components/ui.jsx'
import Workspace from './views/Workspace.jsx'
import History from './views/History.jsx'
import System from './views/System.jsx'

const NAV = [
  { key: 'workspace', label: 'Workspace', icon: 'ticket', title: 'Workspace', subtitle: 'Send a ticket and follow the graph' },
  { key: 'history', label: 'History', icon: 'clock', title: 'History', subtitle: 'Threads this browser has opened' },
  { key: 'system', label: 'System', icon: 'system', title: 'System', subtitle: 'Service, model mode and tools' },
]

function readRoute() {
  const hash = window.location.hash.replace(/^#\/?/, '')
  return NAV.some((item) => item.key === hash) ? hash : 'workspace'
}

export default function App() {
  const [view, setView] = useState(readRoute)
  const [health, setHealth] = useState(null)
  const [healthError, setHealthError] = useState(null)
  const [toasts, setToasts] = useState([])
  const [activeThread, setActiveThread] = useState(null)
  const [refreshKey, setRefreshKey] = useState(0)
  const timers = useRef([])

  const notify = useCallback((message, tone = 'success') => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`
    setToasts((previous) => [...previous.slice(-2), { id, message, tone }])
    timers.current.push(setTimeout(() => setToasts((previous) => previous.filter((item) => item.id !== id)), 6000))
  }, [])

  useEffect(() => () => { timers.current.forEach(clearTimeout) }, [])

  useEffect(() => {
    const onHash = () => setView(readRoute())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  const navigate = useCallback((key) => {
    window.location.hash = `#/${key}`
    setView(key)
  }, [])

  const loadHealth = useCallback(async () => {
    try {
      setHealth(await api.health())
      setHealthError(null)
    } catch (err) {
      setHealth(null)
      setHealthError(err)
    }
  }, [])

  useEffect(() => {
    loadHealth()
    const timer = setInterval(loadHealth, 45000)
    return () => clearInterval(timer)
  }, [loadHealth])

  const recordTicket = useCallback((turn) => {
    if (!turn?.thread_id) return
    try {
      const raw = window.localStorage.getItem('support.threads')
      const stored = raw ? JSON.parse(raw) : []
      const rest = stored.filter((entry) => entry.thread_id !== turn.thread_id)
      const entry = {
        thread_id: turn.thread_id,
        last: (turn.response || '').slice(0, 200),
        updated_at: new Date().toISOString(),
      }
      window.localStorage.setItem('support.threads', JSON.stringify([entry, ...rest].slice(0, 25)))
      setRefreshKey((value) => value + 1)
    } catch {
      /* storage full or blocked: the console still works, the list just will not persist */
    }
  }, [])

  const openThread = (threadId) => {
    setActiveThread(threadId)
    navigate('workspace')
  }

  const active = NAV.find((item) => item.key === view) || NAV[0]
  const apiState = healthError ? 'error' : health?.status === 'ok' ? 'ok' : 'warn'

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">SA</span>
          <span className="brand-text">
            <span className="brand-name">Support triage</span>
            <span className="brand-sub">LangGraph agent</span>
          </span>
        </div>

        <nav className="nav" aria-label="Main">
          <span className="nav-label">Console</span>
          {NAV.map((item) => (
            <button
              key={item.key}
              type="button"
              className={`nav-item ${view === item.key ? 'active' : ''}`}
              onClick={() => navigate(item.key)}
              aria-current={view === item.key ? 'page' : undefined}
            >
              <span className="nav-icon"><Icon name={item.icon} size={16} /></span>
              <span className="nav-text">{item.label}</span>
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="sidebar-card">
            <span className="sidebar-card-title">Graph</span>
            <div className="sidebar-row"><span>Nodes</span><strong>10</strong></div>
            <div className="sidebar-row"><span>Tools</span><strong>{health?.tools?.length ?? '–'}</strong></div>
            <div className="sidebar-row">
              <span>Triage</span>
              {health ? (health.llm_enabled
                ? <span className="pill-live"><Icon name="zap" size={10} /> model</span>
                : <span className="pill-stub"><Icon name="alert" size={10} /> stub</span>) : <Badge>–</Badge>}
            </div>
            <div className="sidebar-row"><span>Checkpointer</span><strong className="tiny">{health?.checkpointer || '–'}</strong></div>
          </div>
          <div className="sidebar-card">
            <span className="sidebar-card-title">Approval gate</span>
            <div className="tiny faint">
              Every refund, credit or cancellation pauses the graph. Nothing moves until a human approves it here.
            </div>
          </div>
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <div className="topbar-titles">
            <h1 className="topbar-title">{active.title}</h1>
            <span className="topbar-sub">{active.subtitle}</span>
          </div>
          <div className="topbar-actions">
            <StatusPill state={apiState}>
              <span className={`dot dot-${apiState === 'ok' ? 'ok' : apiState === 'error' ? 'error' : 'warn'}`} />
              API {healthError ? 'unreachable' : health?.status || 'checking'}
            </StatusPill>
            {health ? (
              health.llm_enabled
                ? <span className="pill-live"><Icon name="zap" size={11} /> {health.provider}:{health.model}</span>
                : <span className="pill-stub" title={health.reason || ''}><Icon name="alert" size={11} /> deterministic stub</span>
            ) : null}
            <button type="button" className="btn btn-ghost btn-sm" onClick={loadHealth} aria-label="Refresh health">
              <Icon name="refresh" size={14} />
            </button>
          </div>
        </header>

        <div className="content">
          {healthError ? (
            <div className="banner banner-danger">
              <Icon name="alert" size={15} />
              <div><strong>The API is not responding.</strong> {healthError.message} The console cannot run a ticket until it is back.</div>
            </div>
          ) : null}

          {view === 'history' ? (
            <History onOpen={openThread} refreshKey={refreshKey} notify={notify} />
          ) : view === 'system' ? (
            <System health={health} refreshHealth={loadHealth} />
          ) : (
            <Workspace
              health={health}
              activeThread={activeThread}
              setActiveThread={setActiveThread}
              notify={notify}
              onTicketChange={recordTicket}
            />
          )}
        </div>
      </main>

      <Toasts items={toasts} onDismiss={(id) => setToasts((previous) => previous.filter((item) => item.id !== id))} />
    </div>
  )
}
