/**
 * One place that knows how this service refuses a write.
 *
 * Two refusals are real conditions and neither is a failure:
 *   - 429 rate_limited: the deployment allows 60 writes a minute per client, and
 *     a whole suite run inside one minute can reach that. The body carries
 *     retry_after_seconds, so the suite waits the time the service asked for
 *     rather than failing the limiter it is testing.
 *   - 502/503/504: a free instance waking after it idled behind its proxy.
 *
 * Both are waited out, and a write that never lands throws instead of passing.
 */
export async function write(request, method, url, options = {}, attempts = 4) {
  let response = null
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    response = await request[method](url, options)
    const status = response.status()
    if (status === 429) {
      const body = await response.json().catch(() => ({}))
      const wait = Number(body?.detail?.retry_after_seconds ?? 5)
      await new Promise((resolve) => setTimeout(resolve, (wait + 1) * 1000))
      continue
    }
    if ([502, 503, 504].includes(status) && attempt < attempts) {
      await new Promise((resolve) => setTimeout(resolve, 5000))
      continue
    }
    return response
  }
  return response
}
