import React, { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import Icon from '../components/icons.jsx'
import TurnResult from '../components/TurnResult.jsx'
import { Badge, Banner, Card, CardHeader, EmptyState, ErrorState, Skeleton, Spinner } from '../components/ui.jsx'
import { label, truncate } from '../lib/format.js'

const EXAMPLES = [
  'I want a refund for ORD-1007, the lamp arrived damaged.',
  'Where is my order ORD-1001?',
  'Please cancel ORD-1004, I ordered the wrong size.',
  'How long do refunds take to reach my card?',
]

export default function Workspace({ health, activeThread, setActiveThread, notify, onTicketChange }) {
  const [message, setMessage] = useState('')
  const [email, setEmail] = useState('')
  const [threadId, setThreadId] = useState(activeThread || '')
  const [result, setResult] = useState(null)
  const [history, setHistory] = useState([])
  const [pending, setPending] = useState(false)
  const [deciding, setDeciding] = useState(false)
  const [error, setError] = useState(null)
  const [decisionError, setDecisionError] = useState(null)
  const [loadingThread, setLoadingThread] = useState(false)
  const [threadError, setThreadError] = useState(null)
  const composerRef = useRef(null)

  useEffect(() => {
    setThreadId(activeThread || '')
  }, [activeThread])

  const loadThread = useCallback(async (id) => {
    if (!id) {
      setHistory([])
      return
    }
    setLoadingThread(true)
    setThreadError(null)
    try {
      const summary = await api.ticket(id)
      setHistory(summary.history || [])
      if (summary.pending_action && (!result || result.thread_id !== id)) {
        setResult((previous) => ({
          ...(previous || {}),
          thread_id: id,
          turn: summary.turn,
          status: summary.status || 'awaiting_approval',
          intent: summary.intent,
          pending_action: summary.pending_action,
          approval: summary.approval,
          escalation: summary.escalation,
          response: '',
          trace: previous?.thread_id === id ? previous.trace : [],
          tool_calls: previous?.thread_id === id ? previous.tool_calls : [],
          tools_called: previous?.thread_id === id ? previous.tools_called : [],
          confidence: previous?.thread_id === id ? previous.confidence : 0,
          triage_source: previous?.thread_id === id ? previous.triage_source : '',
          urgency: previous?.thread_id === id ? previous.urgency : 'normal',
        }))
      }
    } catch (err) {
      setThreadError(err)
      setHistory([])
    } finally {
      setLoadingThread(false)
    }
  }, [result])

  useEffect(() => { loadThread(threadId) }, [threadId, loadThread])

  const submit = async (event) => {
    event?.preventDefault()
    const text = message.trim()
    if (!text || pending) return
    setPending(true)
    setError(null)
    setDecisionError(null)
    try {
      const turn = await api.submitTicket({
        message: text,
        thread_id: threadId || null,
        customer_email: email.trim() || null,
      })
      setResult(turn)
      setThreadId(turn.thread_id)
      setActiveThread(turn.thread_id)
      setMessage('')
      onTicketChange?.(turn)
      await loadThread(turn.thread_id)
      notify(`Turn ${turn.turn} · ${label(turn.status)}`, 'success')
    } catch (err) {
      setError(err)
      notify(err.message, 'error')
    } finally {
      setPending(false)
      composerRef.current?.focus()
    }
  }

  const decide = async (decision, approver, note) => {
    if (!result?.thread_id) return
    setDeciding(true)
    setDecisionError(null)
    try {
      const resumed = await api.decide(result.thread_id, { decision, approver, note })
      setResult(resumed)
      onTicketChange?.(resumed)
      await loadThread(result.thread_id)
      notify(decision === 'approved' ? 'Approved and executed.' : 'Rejected. Nothing was executed.', 'success')
    } catch (err) {
      setDecisionError(err)
      notify(err.message, 'error')
    } finally {
      setDeciding(false)
    }
  }

  const startNewThread = () => {
    setThreadId('')
    setActiveThread(null)
    setResult(null)
    setHistory([])
    setError(null)
    setDecisionError(null)
    setThreadError(null)
  }

  return (
    <div className="stack" style={{ gap: 16 }}>
      {health && !health.llm_enabled ? (
        <Banner tone="warn" icon="alert">
          <strong>Deterministic stub mode.</strong> No provider key is configured ({health.reason || 'no key set'}), so
          triage runs on the rule-based path in <span className="mono">triage.py</span>. Intent, urgency and confidence
          below are real outputs of that path, not a language model's. The graph, tools, memory and approval gate are
          the same ones a model-backed run uses.
        </Banner>
      ) : null}

      <Card>
        <CardHeader
          title="New ticket"
          subtitle={threadId ? `Continuing thread ${threadId}` : 'A new thread starts on submit'}
          icon="ticket"
          actions={
            <>
              {threadId ? <Badge mono>{threadId}</Badge> : null}
              <button type="button" className="btn btn-ghost btn-sm" onClick={startNewThread}>
                <Icon name="refresh" size={12} /> New thread
              </button>
            </>
          }
        />
        <div className="card-body stack" style={{ gap: 12 }}>
          <form onSubmit={submit} className="stack" style={{ gap: 12 }}>
            <textarea
              ref={composerRef}
              className="textarea"
              placeholder="Paste the customer's message. Ctrl+Enter sends."
              value={message}
              onChange={(event) => setMessage(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) submit(event)
              }}
              rows={4}
              aria-label="Customer message"
            />
            <div className="row" style={{ gap: 10, flexWrap: 'wrap' }}>
              <input
                className="input"
                style={{ maxWidth: 260 }}
                placeholder="customer email (optional)"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                aria-label="Customer email"
              />
              <input
                className="input mono"
                style={{ maxWidth: 220 }}
                placeholder="thread id (blank = new)"
                value={threadId}
                onChange={(event) => setThreadId(event.target.value)}
                aria-label="Thread id"
              />
              <button type="submit" className="btn btn-primary" disabled={pending || !message.trim()}>
                {pending ? <Spinner size={13} /> : <Icon name="send" size={13} />}
                Send ticket
              </button>
            </div>
          </form>
          {!result ? (
            <div className="stack" style={{ gap: 6 }}>
              <span className="tiny faint">Try one of the demo tickets</span>
              <div className="suggestions">
                {EXAMPLES.map((example) => (
                  <button type="button" key={example} className="suggestion" onClick={() => setMessage(example)}>
                    {example}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
          {error ? <Banner tone="danger" icon="alert"><strong>{error.code}</strong> {error.message}</Banner> : null}
        </div>
      </Card>

      {threadId ? (
        <Card>
          <CardHeader
            title="Conversation"
            subtitle={`Memory for thread ${threadId}`}
            icon="ask"
            actions={loadingThread ? <Spinner size={12} /> : (
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => loadThread(threadId)}>
                <Icon name="refresh" size={12} /> Reload
              </button>
            )}
          />
          <div className="card-body">
            {threadError ? (
              <ErrorState title="Could not load this thread" message={threadError.message} code={threadError.code} onRetry={() => loadThread(threadId)} />
            ) : loadingThread && !history.length ? (
              <div className="stack" style={{ gap: 8 }}><Skeleton height={40} /><Skeleton width="70%" height={40} /></div>
            ) : history.length ? (
              <div className="transcript">
                {history.map((turn, index) => (
                  <div className={`bubble ${turn.role === 'customer' ? 'bubble-customer' : 'bubble-agent'}`} key={index}>
                    <span className="bubble-role">{turn.role === 'customer' ? 'Customer' : 'Agent'}</span>
                    {turn.content}
                  </div>
                ))}
              </div>
            ) : (
              <EmptyState icon="ask" title="No messages yet on this thread">
                Send the first ticket and the conversation will appear here, kept by the checkpointer.
              </EmptyState>
            )}
          </div>
        </Card>
      ) : null}

      {pending ? (
        <Card><div className="card-body stack" style={{ gap: 10 }}>
          <Skeleton width="40%" height={14} />
          <Skeleton height={64} />
          <Skeleton width="80%" height={12} />
        </div></Card>
      ) : null}

      {result ? (
        <TurnResult result={result} onDecide={decide} deciding={deciding} decisionError={decisionError} />
      ) : (
        <Card>
          <div className="card-body">
            <EmptyState icon="layers" title="No turn yet">
              Submit a ticket to see triage, the nodes the graph visits, the tools it calls, and the approval gate
              when an action would move money.
            </EmptyState>
          </div>
        </Card>
      )}
    </div>
  )
}
