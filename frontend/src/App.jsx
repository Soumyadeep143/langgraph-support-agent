import React, { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import { api } from './api.js'
import Icon, { BrandMark } from './components/icons.jsx'
import Composer from './components/Composer.jsx'
import ColdStartNotice from './components/ColdStart.jsx'
import { Button, Sheet, SkeletonRows, Toasts } from './components/ui.jsx'
import { useAsync, useElapsed, useMediaQuery, usePolling, usePrefersReducedMotion, useSlow } from './lib/hooks.js'
import { useSession } from './lib/session.js'
import Approvals from './views/Approvals.jsx'
import Overview from './views/Overview.jsx'
import Queue from './views/Queue.jsx'
import TicketView from './views/TicketView.jsx'

const Workflow = lazy(() => import('./views/Workflow.jsx'))
const System = lazy(() => import('./views/System.jsx'))

const NAV = [
  { key: 'overview', label: 'Overview', icon: 'overview', title: 'Operations overview', subtitle: 'Queue health and what needs a decision' },
  { key: 'queue', label: 'Queue', icon: 'queue', title: 'Ticket queue', subtitle: 'Every thread in the checkpointer' },
  { key: 'approvals', label: 'Approvals', icon: 'check', title: 'Approval queue', subtitle: 'What is waiting on a person, longest wait first' },
  { key: 'workflow', label: 'Workflow', icon: 'workflow', title: 'Workflow', subtitle: 'The graph, as the service runs it' },
  { key: 'system', label: 'System', icon: 'system', title: 'System', subtitle: 'Service, tools and limits' },
]

function parseHash() {
  const raw = window.location.hash.replace(/^#\/?/, '')
  const [head, id] = raw.split('/')
  if (head === 'tickets' && id) return { name: 'ticket', threadId: decodeURIComponent(id) }
  if (NAV.some((item) => item.key === head)) return { name: head }
  return { name: 'overview' }
}

function ViewFallback() {
  return (
    <div className="page">
      <div className="card">
        <div className="card-body">
          <SkeletonRows rows={4} height={18} />
        </div>
      </div>
    </div>
  )
}

export default function App() {
  const [route, setRoute] = useState(parseHash)
  const [composerOpen, setComposerOpen] = useState(false)
  const [navOpen, setNavOpen] = useState(false)
  const [toasts, setToasts] = useState([])
  const timers = useRef([])
  const wide = useMediaQuery('(min-width: 861px)')
  const reduced = usePrefersReducedMotion()

  const notify = useCallback((message, tone = 'success') => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
    setToasts((previous) => [...previous.slice(-2), { id, message, tone }])
    timers.current.push(setTimeout(() => setToasts((previous) => previous.filter((item) => item.id !== id)), 6500))
  }, [])

  useEffect(() => () => timers.current.forEach(clearTimeout), [])

  useEffect(() => {
    const onHash = () => setRoute(parseHash())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  const navigate = useCallback((name, threadId) => {
    const next = name === 'ticket' ? `#/tickets/${encodeURIComponent(threadId)}` : `#/${name}`
    if (window.location.hash === next) setRoute(parseHash())
    else window.location.hash = next
    setNavOpen(false)
  }, [])

  const health = useAsync(() => api.health(), [])
  const deployment = useAsync(() => api.config(), [])
  const graph = useAsync(() => api.graph(), [])
  const tickets = useAsync(() => api.listTickets({ limit: 60 }), [])

  const { session } = useSession()
  // Who may change a case. A signed-in reviewer or approver can; on the public
  // demo the served operator token is an approver, so a visitor can try it. A
  // viewer sees the same controls disabled, with the reason on the control.
  // Declared after `deployment`, which it reads.
  const canEditCases =
    ['reviewer', 'approver', 'admin'].includes(session?.role) ||
    Boolean(deployment.data?.demo_open_approvals)

  usePolling(health.reload, 45000)
  usePolling(tickets.reload, 25000, { enabled: !tickets.loading })

  const refreshAll = useCallback(() => {
    health.reload()
    tickets.reload()
  }, [health, tickets])

  const onTicketCreated = useCallback(
    (turn) => {
      setComposerOpen(false)
      tickets.reload()
      notify(`Turn ${turn.turn} · ${String(turn.status || '').replace(/_/g, ' ')}`, 'success')
      navigate('ticket', turn.thread_id)
    },
    [navigate, notify, tickets],
  )

  const active = route.name === 'ticket' ? { title: 'Ticket', subtitle: route.threadId } : NAV.find((item) => item.key === route.name) || NAV[0]
  const apiState = health.error ? 'error' : health.data?.status === 'ok' ? 'ok' : 'warn'
  const waking = useSlow(health.loading && !health.data)
  const ticketsSlow = useSlow(tickets.loading && !tickets.data)
  const ticketsWait = useElapsed(tickets.loading && !tickets.data)
  const awaiting = (tickets.data?.tickets || []).filter((row) => row.status === 'awaiting_approval').length

  return (
    <>
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <div className="grid-bg" aria-hidden="true" />

      <div className="app">
        <aside className="rail" aria-label="Primary">
          <div className="rail-brand">
            <span className="brand-mark">
              <BrandMark size={18} />
            </span>
            <span className="brand-text">
              <span className="brand-name">Support console</span>
              <span className="brand-sub">LangGraph · triage agent</span>
            </span>
          </div>

          <Button variant="primary" icon="plus" onClick={() => setComposerOpen(true)} className="btn-block">
            New ticket
          </Button>

          <nav className="rail-nav" aria-label="Sections">
            <span className="rail-label">Console</span>
            {NAV.map((item) => (
              <button
                key={item.key}
                type="button"
                className="nav-item"
                onClick={() => navigate(item.key)}
                aria-current={route.name === item.key ? 'page' : undefined}
                title={item.label}
              >
                <Icon name={item.icon} size={16} />
                <span className="nav-text">{item.label}</span>
                {item.key === 'queue' && awaiting ? <span className="nav-count">{awaiting}</span> : null}
              </button>
            ))}
          </nav>

          <div className="rail-footer">
            <div className="rail-card">
              <span className="rail-card-title">Graph</span>
              <div className="rail-stat">
                <span>Nodes</span>
                <strong>{graph.data?.nodes?.length ?? '–'}</strong>
              </div>
              <div className="rail-stat">
                <span>Tools</span>
                <strong>{health.data?.tools?.length ?? '–'}</strong>
              </div>
              <div className="rail-stat">
                <span>Triage</span>
                <strong>{health.data ? (health.data.llm_enabled ? 'model' : 'stub') : '–'}</strong>
              </div>
              <div className="rail-stat">
                <span>Waiting</span>
                <strong>{tickets.data ? awaiting : '–'}</strong>
              </div>
            </div>
            <p className="tiny faint" style={{ margin: 0, padding: '0 2px' }}>
              Refunds, credits and cancellations stop at the gate until a person decides.
            </p>
          </div>
        </aside>

        <div className="main">
          <header className="topbar">
            {!wide ? (
              <button type="button" className="menu-btn" onClick={() => setNavOpen(true)} aria-label="Open navigation">
                <Icon name="menu" size={18} />
              </button>
            ) : null}
            <div className="topbar-titles">
              <span className="topbar-title">{active.title}</span>
              <span className="topbar-sub">{active.subtitle}</span>
            </div>
            <div className="topbar-actions">
              <span className="status-pill" title={health.error ? health.error.message : 'GET /health'}>
                <span className={`dot dot-${apiState === 'ok' ? 'ok' : apiState === 'error' ? 'error' : 'warn'}`} />
                <span className="tiny" style={{ display: wide ? 'inline' : 'none' }}>
                  {health.error ? 'API unreachable' : `API ${health.data?.status || 'checking'}`}
                </span>
              </span>
              {wide && health.data && !health.data.llm_enabled ? (
                <span className="badge badge-warn" title={health.data.reason || ''}>
                  <Icon name="alert" size={10} /> stub triage
                </span>
              ) : null}
              <button
                type="button"
                className="btn btn-ghost btn-icon"
                onClick={refreshAll}
                aria-label="Refresh data"
                title="Refresh"
              >
                <Icon name="refresh" size={15} />
              </button>
              {wide ? (
                <Button variant="primary" size="sm" icon="plus" onClick={() => setComposerOpen(true)}>
                  New ticket
                </Button>
              ) : null}
            </div>
          </header>

          <main className="content" id="main" tabIndex={-1}>
            <div className="content-inner">
              {waking ? <ColdStartNotice what="The API" /> : null}

              {health.error ? (
                <div className="banner banner-danger" role="alert">
                  <Icon name="alert" size={15} />
                  <div>
                    <strong>The API is not responding.</strong> {health.error.message} The console keeps showing what it
                    last read; nothing on screen is being refreshed.
                  </div>
                </div>
              ) : null}

              <AnimatePresence mode="wait" initial={false}>
                <motion.div
                  key={route.name === 'ticket' ? `ticket-${route.threadId}` : route.name}
                  initial={reduced ? false : { opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={reduced ? undefined : { opacity: 0, y: -6 }}
                  transition={{ duration: 0.22, ease: [0.2, 0.8, 0.2, 1] }}
                >
                  {route.name === 'queue' ? (
                    <Queue
                      onOpenTicket={(id) => navigate('ticket', id)}
                      onNewTicket={() => setComposerOpen(true)}
                      notify={notify}
                      operator={deployment.data?.operator_name || session?.name || null}
                      canEdit={canEditCases}
                    />
                  ) : route.name === 'approvals' ? (
                    <Approvals
                      onOpenTicket={(id) => navigate('ticket', id)}
                      onNewTicket={() => setComposerOpen(true)}
                    />
                  ) : route.name === 'ticket' ? (
                    <TicketView
                      threadId={route.threadId}
                      spec={graph.data}
                      onBack={() => navigate('queue')}
                      notify={notify}
                      onChanged={tickets.reload}
                      operator={deployment.data?.operator_name || session?.name || null}
                      demoOpen={Boolean(deployment.data?.demo_open_approvals)}
                      canEdit={canEditCases}
                    />
                  ) : route.name === 'workflow' ? (
                    <Suspense fallback={<ViewFallback />}>
                      <Workflow spec={graph.data} tickets={tickets.data} onOpenTicket={(id) => navigate('ticket', id)} />
                    </Suspense>
                  ) : route.name === 'system' ? (
                    <Suspense fallback={<ViewFallback />}>
                      <System
                        health={health.data}
                        refreshHealth={health.reload}
                        isAdmin={session?.role === 'admin'}
                        notify={notify}
                      />
                    </Suspense>
                  ) : (
                    <Overview
                      tickets={tickets.data}
                      loading={tickets.loading}
                      error={tickets.error}
                      slow={ticketsSlow}
                      waitedSeconds={ticketsWait}
                      health={health.data}
                      onOpenTicket={(id) => navigate('ticket', id)}
                      onNewTicket={() => setComposerOpen(true)}
                      onRefresh={refreshAll}
                      onSeeQueue={() => navigate('queue')}
                    />
                  )}
                </motion.div>
              </AnimatePresence>
            </div>
          </main>
        </div>

        <nav className="mobile-nav" aria-label="Sections">
          {[
            { key: 'overview', label: 'Overview', icon: 'overview' },
            { key: 'queue', label: 'Queue', icon: 'queue' },
            { key: '__new', label: 'New', icon: 'plus' },
            { key: 'workflow', label: 'Workflow', icon: 'workflow' },
            { key: 'system', label: 'System', icon: 'system' },
          ].map((item) =>
            item.key === '__new' ? (
              <button key={item.key} type="button" className="mobile-nav-item" onClick={() => setComposerOpen(true)}>
                <Icon name={item.icon} size={19} />
                {item.label}
              </button>
            ) : (
              <button
                key={item.key}
                type="button"
                className="mobile-nav-item"
                onClick={() => navigate(item.key)}
                aria-current={route.name === item.key ? 'page' : undefined}
              >
                <Icon name={item.icon} size={19} />
                {item.label}
                {item.key === 'queue' && awaiting ? <span className="mobile-nav-badge">{awaiting}</span> : null}
              </button>
            ),
          )}
        </nav>
      </div>

      <Sheet open={navOpen} onClose={() => setNavOpen(false)} title="Sections">
        <div className="nav-sheet-list">
          {NAV.map((item) => (
            <button
              key={item.key}
              type="button"
              className="nav-item"
              onClick={() => navigate(item.key)}
              aria-current={route.name === item.key ? 'page' : undefined}
            >
              <Icon name={item.icon} size={16} />
              <span>{item.label}</span>
              {item.key === 'queue' && awaiting ? <span className="nav-count">{awaiting}</span> : null}
            </button>
          ))}
        </div>
        <div className="stack" style={{ gap: 10, marginTop: 20 }}>
          <Button variant="primary" icon="plus" onClick={() => { setNavOpen(false); setComposerOpen(true) }} className="btn-block">
            New ticket
          </Button>
          <p className="tiny faint" style={{ margin: 0 }}>
            {health.data
              ? `API ${health.data.status} · v${health.data.version} · ${health.data.llm_enabled ? 'model triage' : 'stub triage'}`
              : 'Checking the API…'}
          </p>
        </div>
      </Sheet>

      <Composer open={composerOpen} onClose={() => setComposerOpen(false)} onCreated={onTicketCreated} />
      <Toasts items={toasts} onDismiss={(id) => setToasts((previous) => previous.filter((item) => item.id !== id))} />
    </>
  )
}
