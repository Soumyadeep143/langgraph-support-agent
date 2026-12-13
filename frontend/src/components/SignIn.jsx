import React, { useState } from 'react'
import { api } from '../api.js'
import { Button } from './ui.jsx'

/**
 * Sign in as an operator.
 *
 * Shown where an approval needs an identity. The role decides what the session
 * can do: an approver can decide, a viewer cannot, and the API enforces it
 * rather than the form.
 */
export default function SignIn({ onSignedIn, notice }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  const submit = async (event) => {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const session = await api.login(email.trim(), password)
      onSignedIn(session)
      setPassword('')
    } catch (err) {
      setError(err)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="stack" style={{ gap: 10 }} onSubmit={submit}>
      <p className="tiny muted" style={{ margin: 0 }}>
        {notice || 'Approving needs an operator account on this deployment.'}
      </p>
      <div className="row wrap" style={{ gap: 8 }}>
        <label className="field" style={{ flex: '1 1 220px' }}>
          <span className="label">Operator email</span>
          <input
            className="input"
            type="email"
            autoComplete="username"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            required
          />
        </label>
        <label className="field" style={{ flex: '1 1 220px' }}>
          <span className="label">Password</span>
          <input
            className="input"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
          />
        </label>
      </div>
      {error ? (
        <p className="tiny" style={{ margin: 0, color: 'var(--danger)' }}>
          {error.message}
        </p>
      ) : null}
      <div className="row">
        <Button type="submit" size="sm" icon={busy ? 'loader' : 'lock'}>
          {busy ? 'Signing in…' : 'Sign in'}
        </Button>
      </div>
    </form>
  )
}
