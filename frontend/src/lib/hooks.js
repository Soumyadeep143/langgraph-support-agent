import { useCallback, useEffect, useRef, useState } from 'react'

/** Small async-state hook: {data, error, loading, reload}. */
export function useAsync(loader, deps = [], { immediate = true } = {}) {
  const [state, setState] = useState({ data: null, error: null, loading: immediate })
  const loaderRef = useRef(loader)
  loaderRef.current = loader
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  const run = useCallback(async () => {
    setState((previous) => ({ ...previous, loading: true }))
    try {
      const data = await loaderRef.current()
      if (!alive.current) return
      setState({ data, error: null, loading: false })
    } catch (error) {
      if (!alive.current) return
      setState((previous) => ({ data: previous.data, error, loading: false }))
    }
  }, [])

  useEffect(() => {
    if (immediate) run()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)

  return { ...state, reload: run, setData: (data) => setState({ data, error: null, loading: false }) }
}

/** Re-run `fn` on an interval, but only while the tab is visible. */
export function usePolling(fn, intervalMs, { enabled = true } = {}) {
  const saved = useRef(fn)
  saved.current = fn

  useEffect(() => {
    if (!enabled || !intervalMs) return undefined
    let timer = null
    const tick = () => {
      if (document.visibilityState === 'visible') saved.current()
    }
    timer = setInterval(tick, intervalMs)
    const onVisible = () => {
      if (document.visibilityState === 'visible') saved.current()
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [enabled, intervalMs])
}

export function useMediaQuery(query) {
  const [matches, setMatches] = useState(() =>
    typeof window === 'undefined' ? false : window.matchMedia(query).matches,
  )

  useEffect(() => {
    const list = window.matchMedia(query)
    const onChange = (event) => setMatches(event.matches)
    setMatches(list.matches)
    list.addEventListener('change', onChange)
    return () => list.removeEventListener('change', onChange)
  }, [query])

  return matches
}

export function usePrefersReducedMotion() {
  return useMediaQuery('(prefers-reduced-motion: reduce)')
}

/** Count up to a value, skipping the animation when motion is reduced. */
export function useCountUp(value, { durationMs = 620 } = {}) {
  const target = Number(value) || 0
  const reduced = usePrefersReducedMotion()
  const [display, setDisplay] = useState(target)
  const from = useRef(0)

  useEffect(() => {
    if (reduced) {
      setDisplay(target)
      from.current = target
      return undefined
    }
    const start = performance.now()
    const origin = from.current
    let frame = 0
    const step = (now) => {
      const t = Math.min(1, (now - start) / durationMs)
      const eased = 1 - Math.pow(1 - t, 3)
      setDisplay(origin + (target - origin) * eased)
      if (t < 1) frame = requestAnimationFrame(step)
      else from.current = target
    }
    frame = requestAnimationFrame(step)
    return () => cancelAnimationFrame(frame)
  }, [target, durationMs, reduced])

  return display
}

/** Copy text to the clipboard and report success for a moment. */
export function useCopy() {
  const [copied, setCopied] = useState(false)
  const timer = useRef(null)

  useEffect(() => () => clearTimeout(timer.current), [])

  const copy = useCallback(async (text) => {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text)
      } else {
        const area = document.createElement('textarea')
        area.value = text
        area.setAttribute('readonly', '')
        area.style.position = 'fixed'
        area.style.opacity = '0'
        document.body.appendChild(area)
        area.select()
        document.execCommand('copy')
        document.body.removeChild(area)
      }
      setCopied(true)
      clearTimeout(timer.current)
      timer.current = setTimeout(() => setCopied(false), 1800)
      return true
    } catch {
      return false
    }
  }, [])

  return { copied, copy }
}
