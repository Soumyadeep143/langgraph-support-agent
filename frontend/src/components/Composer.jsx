import React, { useState } from 'react'
import { api } from '../api.js'
import Icon from './icons.jsx'
import ColdStartNotice from './ColdStart.jsx'
import { Banner, Button } from './ui.jsx'
import { Sheet } from './ui.jsx'
import { useSlow } from '../lib/hooks.js'

const EXAMPLES = [
  'I want a refund for ORD-1007, the lamp arrived damaged.',
  'Where is my order ORD-1001?',
  'Please refund ORD-1005, the mug arrived chipped.',
  'How long do refunds take to reach my card?',
]

/**
 * New ticket composer. Posts to POST /tickets and hands the turn result back to
 * the app, which opens the new thread. Nothing here decides what the graph does.
 */
export default function Composer({ open, onClose, onCreated }) {
  const [message, setMessage] = useState('')
  const [email, setEmail] = useState('')
  const [threadId, setThreadId] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState(null)
  const waking = useSlow(pending)

  const submit = async (event) => {
    event.preventDefault()
    const text = message.trim()
    if (!text || pending) return
    setPending(true)
    setError(null)
    try {
      const turn = await api.submitTicket({
        message: text,
        thread_id: threadId.trim() || null,
        customer_email: email.trim() || null,
      })
      setMessage('')
      setEmail('')
      setThreadId('')
      onCreated?.(turn)
    } catch (err) {
      setError(err)
    } finally {
      setPending(false)
    }
  }

  return (
    <Sheet
      open={open}
      onClose={onClose}
      title="New ticket"
      subtitle="Runs the real graph: triage, tools, and the approval gate"
      footer={
        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
          <Button
            variant="primary"
            icon={pending ? 'loader' : 'send'}
            onClick={submit}
            disabled={pending || !message.trim()}
            className="btn-block"
          >
            {pending ? 'Running the graph…' : 'Send ticket'}
          </Button>
        </div>
      }
    >
      <form onSubmit={submit} className="stack" style={{ gap: 'var(--sp-4)' }}>
        <label className="field">
          <span className="label">Customer message</span>
          <textarea
            className="textarea"
            placeholder="Paste the customer's message…"
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            rows={5}
            autoFocus
          />
          <span className="hint">Ctrl or ⌘ + Enter sends.</span>
        </label>

        <div className="stack" style={{ gap: 8 }}>
          <span className="tiny faint">Or start from a demo ticket</span>
          <div className="chip-row">
            {EXAMPLES.map((example) => (
              <button
                type="button"
                key={example}
                className="suggestion"
                onClick={() => setMessage(example)}
              >
                <Icon name="sparkle" size={13} style={{ marginTop: 2, flex: 'none' }} />
                {example}
              </button>
            ))}
          </div>
        </div>

        <div className="stack" style={{ gap: 'var(--sp-3)' }}>
          <label className="field">
            <span className="label">Customer email (optional)</span>
            <input
              className="input"
              type="email"
              placeholder="mei.lin@example.com"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              autoComplete="email"
            />
            <span className="hint">Used to resolve the customer when the message does not name one.</span>
          </label>
          <label className="field">
            <span className="label">Thread id (optional)</span>
            <input
              className="input mono"
              placeholder="blank starts a new thread"
              value={threadId}
              onChange={(event) => setThreadId(event.target.value)}
            />
            <span className="hint">Reuse a thread id to keep the conversation memory.</span>
          </label>
        </div>

        {waking ? <ColdStartNotice what="The API" /> : null}

        {error ? (
          <Banner tone="danger" icon="alert">
            <strong>{error.code}</strong> {error.message}
          </Banner>
        ) : null}
      </form>
    </Sheet>
  )
}
