// The operator session, kept in localStorage.
//
// The token is an HMAC-signed session issued by POST /auth/login. It is not a
// password and it expires; the API re-checks the account on every use, so
// removing the account invalidates it even if this copy is still here.
import { useEffect, useState } from 'react'

const KEY = 'support-agent.session'

export function readSession() {
  try {
    const raw = window.localStorage.getItem(KEY)
    return raw ? JSON.parse(raw) : null
  } catch {
    return null
  }
}

export function writeSession(session) {
  try {
    if (session) window.localStorage.setItem(KEY, JSON.stringify(session))
    else window.localStorage.removeItem(KEY)
  } catch {
    /* a browser with storage disabled simply has no session */
  }
  window.dispatchEvent(new Event('support-agent:session'))
}

export function useSession() {
  const [session, setSession] = useState(() => readSession())
  useEffect(() => {
    const sync = () => setSession(readSession())
    window.addEventListener('support-agent:session', sync)
    window.addEventListener('storage', sync)
    return () => {
      window.removeEventListener('support-agent:session', sync)
      window.removeEventListener('storage', sync)
    }
  }, [])
  return {
    session,
    signIn: (next) => writeSession(next),
    signOut: () => writeSession(null),
  }
}
