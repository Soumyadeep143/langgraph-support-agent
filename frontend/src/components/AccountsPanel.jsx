import React, { useCallback, useEffect, useState } from 'react'
import { api } from '../api.js'
import { Badge, Button, Card, CardHeader, SkeletonRows } from './ui.jsx'
import { useAsync } from '../lib/hooks.js'

const ROLES = ['viewer', 'reviewer', 'approver', 'admin']
const MIN_PASSWORD = 12

/**
 * Who can sign in, for an admin.
 *
 * Only rendered for an admin; the API refuses everyone else with a 403, so a
 * hidden panel is a convenience rather than the check. Two things the panel says
 * out loud because the API will refuse them: the last admin cannot be removed or
 * demoted, and an account declared in the deployment's environment is changed
 * there, not here.
 */
export default function AccountsPanel({ notify }) {
  const accounts = useAsync(() => api.adminAccounts(), [])
  const [busy, setBusy] = useState(null)
  const [form, setForm] = useState({ email: '', name: '', role: 'reviewer', password: '' })
  const [passwords, setPasswords] = useState({})
  const [error, setError] = useState(null)

  const reload = useCallback(() => accounts.reload(), [accounts])

  useEffect(() => {
    if (accounts.error) setError(accounts.error)
  }, [accounts.error])

  const rows = accounts.data?.accounts || []
  const admins = rows.filter((row) => row.role === 'admin' && !row.disabled).length

  const run = async (key, action, message) => {
    setBusy(key)
    setError(null)
    try {
      await action()
      notify?.(message, 'success')
      await reload()
      return true
    } catch (err) {
      setError(err)
      notify?.(err.message, 'error')
      return false
    } finally {
      setBusy(null)
    }
  }

  const create = async (event) => {
    event.preventDefault()
    if (form.password.length < MIN_PASSWORD) {
      setError({ message: `A password needs at least ${MIN_PASSWORD} characters.` })
      return
    }
    const done = await run(
      'create',
      () => api.createAccount(form),
      `${form.email} can sign in now`,
    )
    if (done) setForm({ email: '', name: '', role: 'reviewer', password: '' })
  }

  return (
    <Card>
      <CardHeader
        title="Accounts and roles"
        subtitle={
          accounts.data
            ? `${rows.length} account${rows.length === 1 ? '' : 's'} · ${admins} active admin${admins === 1 ? '' : 's'}`
            : 'Reading the accounts…'
        }
        icon="lock"
        actions={
          <Button size="sm" variant="ghost" icon="refresh" onClick={reload}>
            Refresh
          </Button>
        }
      />
      <div className="card-body" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--sp-4)' }}>
        {accounts.loading && !accounts.data ? (
          <SkeletonRows rows={3} height={20} />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <caption className="sr-only">Accounts that can sign in, with their role</caption>
              <thead>
                <tr>
                  <th scope="col">Account</th>
                  <th scope="col">Role</th>
                  <th scope="col">Source</th>
                  <th scope="col">New password</th>
                  <th scope="col">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => {
                  const fromEnv = row.source === 'environment'
                  const lastAdmin = row.role === 'admin' && admins <= 1 && !row.disabled
                  return (
                    <tr key={row.email}>
                      <td>
                        <div className="stack" style={{ gap: 2 }}>
                          <span className="mono tiny">{row.email}</span>
                          <span className="tiny faint">{row.name}</span>
                          {row.disabled ? <Badge tone="danger">disabled</Badge> : null}
                        </div>
                      </td>
                      <td>
                        <label className="field-inline">
                          <span className="sr-only">Role for {row.email}</span>
                          <select
                            className="input input-sm"
                            value={row.role}
                            disabled={fromEnv || busy === row.email}
                            title={
                              fromEnv
                                ? 'Declared in SUPPORT_AGENT_ACCOUNTS; change it there'
                                : lastAdmin
                                  ? 'This is the last admin; make another admin first'
                                  : 'Change the role'
                            }
                            onChange={(event) =>
                              run(
                                row.email,
                                () => api.updateAccount(row.email, { role: event.target.value }),
                                `${row.email} is now a ${event.target.value}`,
                              )
                            }
                          >
                            {ROLES.map((role) => (
                              <option key={role} value={role}>
                                {role}
                              </option>
                            ))}
                          </select>
                        </label>
                      </td>
                      <td className="tiny faint">{row.source}</td>
                      <td>
                        <div className="row" style={{ gap: 6 }}>
                          <input
                            className="input input-sm"
                            type="password"
                            placeholder={`${MIN_PASSWORD}+ characters`}
                            aria-label={`New password for ${row.email}`}
                            value={passwords[row.email] || ''}
                            disabled={fromEnv}
                            onChange={(event) =>
                              setPasswords((previous) => ({ ...previous, [row.email]: event.target.value }))
                            }
                          />
                          <Button
                            size="sm"
                            variant="ghost"
                            disabled={fromEnv || (passwords[row.email] || '').length < MIN_PASSWORD}
                            onClick={() =>
                              run(
                                row.email,
                                async () => {
                                  await api.setAccountPassword(row.email, passwords[row.email])
                                  setPasswords((previous) => ({ ...previous, [row.email]: '' }))
                                },
                                `Password set for ${row.email}`,
                              )
                            }
                          >
                            Set
                          </Button>
                        </div>
                      </td>
                      <td>
                        <div className="row" style={{ gap: 6 }}>
                          <Button
                            size="sm"
                            variant="ghost"
                            disabled={fromEnv || busy === `${row.email}:toggle`}
                            title={lastAdmin ? 'This is the last admin; make another admin first' : undefined}
                            onClick={() =>
                              run(
                                `${row.email}:toggle`,
                                () => api.updateAccount(row.email, { disabled: !row.disabled }),
                                row.disabled ? `${row.email} can sign in again` : `${row.email} is disabled`,
                              )
                            }
                          >
                            {row.disabled ? 'Enable' : 'Disable'}
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            disabled={fromEnv || lastAdmin || busy === `${row.email}:delete`}
                            title={lastAdmin ? 'This is the last admin; make another admin first' : undefined}
                            onClick={() =>
                              run(
                                `${row.email}:delete`,
                                () => api.deleteAccount(row.email),
                                `${row.email} was removed`,
                              )
                            }
                          >
                            Remove
                          </Button>
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}

        <form onSubmit={create} className="stack" style={{ gap: 8 }}>
          <p className="label" style={{ margin: 0 }}>
            Add an account
          </p>
          <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
            <label className="field-inline">
              <span className="sr-only">Email</span>
              <input
                className="input input-sm"
                type="email"
                required
                placeholder="name@example.com"
                aria-label="Email for the new account"
                value={form.email}
                onChange={(event) => setForm({ ...form, email: event.target.value })}
              />
            </label>
            <label className="field-inline">
              <span className="sr-only">Name</span>
              <input
                className="input input-sm"
                placeholder="Display name"
                aria-label="Display name for the new account"
                value={form.name}
                onChange={(event) => setForm({ ...form, name: event.target.value })}
              />
            </label>
            <label className="field-inline">
              <span className="sr-only">Role</span>
              <select
                className="input input-sm"
                aria-label="Role for the new account"
                value={form.role}
                onChange={(event) => setForm({ ...form, role: event.target.value })}
              >
                {ROLES.map((role) => (
                  <option key={role} value={role}>
                    {role}
                  </option>
                ))}
              </select>
            </label>
            <label className="field-inline">
              <span className="sr-only">Password</span>
              <input
                className="input input-sm"
                type="password"
                placeholder={`${MIN_PASSWORD}+ characters`}
                aria-label="Password for the new account"
                value={form.password}
                onChange={(event) => setForm({ ...form, password: event.target.value })}
              />
            </label>
            <Button type="submit" size="sm" variant="primary" disabled={busy === 'create'}>
              Create account
            </Button>
          </div>
          {error ? (
            <p className="tiny" style={{ color: 'var(--danger)', margin: 0 }}>
              {error.message}
            </p>
          ) : null}
        </form>

        <p className="tiny faint" style={{ margin: 0 }}>
          {accounts.data?.note} The last admin cannot be removed or demoted, and a password is never shown again after it
          is set.
        </p>
      </div>
    </Card>
  )
}
