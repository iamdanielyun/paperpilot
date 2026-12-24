import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { Quote } from '../api/types'

const WS_BASE = (import.meta.env.VITE_WS_URL ?? import.meta.env.VITE_API_URL ?? '')
  .replace(/^http/, 'ws')
  .replace(/\/$/, '')

type SocketFrame =
  | { type: 'quotes'; quotes: Quote[] }
  | { type: 'fill'; symbol: string; qty: number; price: string; side: string }
  | { type: 'connected' | 'pong' | 'run_progress' }

export interface LiveFeed {
  quotes: Record<string, Quote>
  connected: boolean
  lastFill: { symbol: string; qty: number; price: string; side: string } | null
}

/**
 * Subscribes to the account websocket for quotes and fills, falling back to
 * polling when the socket cannot be opened (demo mode, or an API that is
 * asleep). The UI never needs to know which one it got.
 */
export function useLiveQuotes(accountId: number | undefined, symbols: string[]): LiveFeed {
  const [quotes, setQuotes] = useState<Record<string, Quote>>({})
  const [connected, setConnected] = useState(false)
  const [lastFill, setLastFill] = useState<LiveFeed['lastFill']>(null)
  const socketRef = useRef<WebSocket | null>(null)
  const symbolKey = symbols.join(',')

  // Initial snapshot, and the poll fallback.
  useEffect(() => {
    let cancelled = false
    const pull = () => {
      api
        .quotes(symbols.length ? symbols : undefined)
        .then((response) => {
          if (cancelled) return
          setQuotes((previous) => {
            const next = { ...previous }
            for (const quote of response.quotes) next[quote.symbol] = quote
            return next
          })
        })
        .catch(() => undefined)
    }
    pull()
    const timer = window.setInterval(pull, connected ? 60_000 : 20_000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [symbolKey, connected])

  useEffect(() => {
    if (!accountId || api.mode === 'demo' || !WS_BASE) return
    let closed = false
    const socket = new WebSocket(`${WS_BASE}/ws/accounts/${accountId}`)
    socketRef.current = socket

    socket.onopen = () => !closed && setConnected(true)
    socket.onclose = () => !closed && setConnected(false)
    socket.onerror = () => !closed && setConnected(false)
    socket.onmessage = (event: MessageEvent<string>) => {
      try {
        const payload = JSON.parse(event.data) as SocketFrame
        if (payload.type === 'quotes') {
          setQuotes((previous) => {
            const next = { ...previous }
            for (const quote of payload.quotes) next[quote.symbol] = quote
            return next
          })
        } else if (payload.type === 'fill') {
          setLastFill({
            symbol: payload.symbol,
            qty: payload.qty,
            price: payload.price,
            side: payload.side,
          })
        }
      } catch {
        // A frame we cannot parse is not worth breaking the dashboard over.
      }
    }

    const ping = window.setInterval(() => {
      if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'ping' }))
    }, 25_000)

    return () => {
      closed = true
      window.clearInterval(ping)
      socket.close()
      socketRef.current = null
    }
  }, [accountId])

  return { quotes, connected, lastFill }
}
