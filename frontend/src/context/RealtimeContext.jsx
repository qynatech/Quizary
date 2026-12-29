import { createContext, useContext, useEffect, useMemo, useRef, useState, useCallback } from 'react'
import { useAuth } from '../hooks/useAuth'
import { CLIENT_ID } from '../lib/clientId'

const RealtimeContext = createContext(null)
const PresenceContext = createContext({ users: [], selfId: null })
const EMPTY = []

function getWsUrl() {
  const base = (import.meta.env.VITE_API_URL || 'http://localhost:8000/api').replace(/\/+$/, '')
  return base.replace(/^http/, 'ws') + '/ws'
}

export function RealtimeProvider({ children }) {
  const { user } = useAuth()
  const userId = user?.id
  const wsRef = useRef(null)
  const connectedRef = useRef(false)
  const retryRef = useRef(0)
  const subsRef = useRef(new Map())
  const globalRef = useRef(new Set())
  // formId (string) -> last presence location; survives reconnect
  const desiredRef = useRef(new Map())
  const [connected, setConnected] = useState(false)
  const [presenceByForm, setPresenceByForm] = useState({})

  const send = useCallback((payload) => {
    const ws = wsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload))
      return true
    }
    return false
  }, [])

  useEffect(() => {
    const token = localStorage.getItem('token')
    if (!userId || !token) return
    let closed = false
    let timer = null

    const connect = () => {
      if (closed) return
      let ws
      let pingTimer = null
      try {
        ws = new WebSocket(getWsUrl())
      } catch {
        timer = setTimeout(connect, 3000)
        return
      }
      wsRef.current = ws
      ws.onopen = () => {
        ws.send(JSON.stringify({ type: 'auth', token, client_id: CLIENT_ID }))
      }
      ws.onmessage = (event) => {
        let msg
        try { msg = JSON.parse(event.data) } catch { return }
        if (!msg || typeof msg !== 'object') return
        if (msg.type === 'ready') {
          connectedRef.current = true
          setConnected(true)
          retryRef.current = 0
          if (!pingTimer) {
            pingTimer = setInterval(() => {
              if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'ping' }))
            }, 25000)
          }
          desiredRef.current.forEach((location, key) => {
            ws.send(JSON.stringify({ type: 'subscribe', form_id: Number(key) }))
            if (location) ws.send(JSON.stringify({ type: 'presence', form_id: Number(key), location }))
          })
          return
        }
        if (msg.type === 'presence') {
          const key = String(msg.form_id)
          setPresenceByForm((prev) => ({ ...prev, [key]: msg.users || [] }))
          return
        }
        if (msg.type === 'forms.changed') {
          globalRef.current.forEach((fn) => fn(msg))
          return
        }
        if (msg.type === 'form.removed') {
          const key = String(msg.form_id)
          desiredRef.current.delete(key)
          setPresenceByForm((prev) => {
            if (!(key in prev)) return prev
            const next = { ...prev }
            delete next[key]
            return next
          })
          const sub = subsRef.current.get(key)
          sub?.removedRef?.current?.(msg)
          globalRef.current.forEach((fn) => fn(msg))
          return
        }
        if (msg.type === 'form.changed') {
          if (msg.client_id && msg.client_id === CLIENT_ID) return
          const sub = subsRef.current.get(String(msg.form_id))
          sub?.changedRef?.current?.(msg)
          globalRef.current.forEach((fn) => fn(msg))
        }
      }
      ws.onclose = () => {
        if (pingTimer) { clearInterval(pingTimer); pingTimer = null }
        if (wsRef.current === ws) wsRef.current = null
        connectedRef.current = false
        setConnected(false)
        if (closed) return
        const delay = Math.min(10000, 1000 * 2 ** retryRef.current)
        retryRef.current += 1
        timer = setTimeout(connect, delay)
      }
      ws.onerror = () => {
        try { ws.close() } catch { /* ignore */ }
      }
    }

    connect()
    return () => {
      closed = true
      if (timer) clearTimeout(timer)
      const ws = wsRef.current
      wsRef.current = null
      connectedRef.current = false
      setConnected(false)
      if (ws) {
        try { ws.close() } catch { /* ignore */ }
      }
    }
  }, [userId])

  // Reset stale state on logout/account switch.
  useEffect(() => {
    if (userId) return
    subsRef.current.clear()
    desiredRef.current.clear()
    setPresenceByForm({})
  }, [userId])

  const registerForm = useCallback((key, handlersRef) => {
    subsRef.current.set(key, handlersRef)
    if (!desiredRef.current.has(key)) desiredRef.current.set(key, null)
    if (connectedRef.current) send({ type: 'subscribe', form_id: Number(key) })
  }, [send])

  const unregisterForm = useCallback((key) => {
    subsRef.current.delete(key)
    desiredRef.current.delete(key)
    if (connectedRef.current) send({ type: 'unsubscribe', form_id: Number(key) })
    setPresenceByForm((prev) => {
      if (!(key in prev)) return prev
      const next = { ...prev }
      delete next[key]
      return next
    })
  }, [send])

  const setPresenceForForm = useCallback((key, location) => {
    desiredRef.current.set(key, location)
    send({ type: 'presence', form_id: Number(key), location })
  }, [send])

  const registerGlobal = useCallback((fn) => {
    globalRef.current.add(fn)
    return () => globalRef.current.delete(fn)
  }, [])

  const value = useMemo(() => ({
    connected,
    presenceByForm,
    registerForm,
    unregisterForm,
    setPresenceForForm,
    registerGlobal,
  }), [connected, presenceByForm, registerForm, unregisterForm, setPresenceForForm, registerGlobal])

  return <RealtimeContext.Provider value={value}>{children}</RealtimeContext.Provider>
}

function useRealtimeContext() {
  return useContext(RealtimeContext)
}

// Subscribe to form events + presence. Handlers and context are kept in refs
// so presence updates do not tear down and recreate the subscription.
export function useFormRealtime(formId, { onChanged, onRemoved } = {}) {
  const ctx = useRealtimeContext()
  const ctxRef = useRef(ctx)
  ctxRef.current = ctx

  const changedRef = useRef(onChanged)
  const removedRef = useRef(onRemoved)
  changedRef.current = onChanged
  removedRef.current = onRemoved

  const subRef = useRef(null)
  if (!subRef.current) subRef.current = { changedRef, removedRef }
  subRef.current.changedRef = changedRef
  subRef.current.removedRef = removedRef

  const key = formId != null ? String(formId) : null
  useEffect(() => {
    const c = ctxRef.current
    if (!c || !key) return
    c.registerForm(key, subRef.current)
    return () => c.unregisterForm(key)
  }, [key])

  const presence = (ctx && key && ctx.presenceByForm[key]) || EMPTY
  const setPresence = useCallback((location) => {
    if (key) ctxRef.current?.setPresenceForForm(key, location)
  }, [key])

  return { presence, setPresence, connected: ctx?.connected || false }
}

export function usePresenceForForm(formId) {
  const ctx = useRealtimeContext()
  if (!ctx || formId == null) return EMPTY
  return ctx.presenceByForm[String(formId)] || EMPTY
}

// Listen for user-level events (invite/remove) and any form.changed event.
export function useRealtimeEvents(handler) {
  const ctx = useRealtimeContext()
  const ctxRef = useRef(ctx)
  ctxRef.current = ctx
  const handlerRef = useRef(handler)
  handlerRef.current = handler
  useEffect(() => {
    const c = ctxRef.current
    if (!c) return
    return c.registerGlobal((msg) => handlerRef.current?.(msg))
  }, [])
}

// Presence context provided by form editing pages so nested cards can highlight
// the element another collaborator is working on.
export function FormPresenceProvider({ users, selfId, children }) {
  const value = useMemo(() => ({ users: users || EMPTY, selfId: selfId ?? null }), [users, selfId])
  return <PresenceContext.Provider value={value}>{children}</PresenceContext.Provider>
}

export function useFormPresence() {
  return useContext(PresenceContext)
}

export function presenceAt(users, type, id, selfId) {
  if (!Array.isArray(users) || !users.length) return EMPTY
  return users.filter((u) => (
    u.user_id !== selfId
    && u.location
    && u.location.type === type
    && String(u.location.id) === String(id)
  ))
}

export function PresenceTags({ users, className = '' }) {
  if (!users || !users.length) return null
  return (
    <span className={`inline-flex flex-wrap items-center gap-1 ${className}`}>
      {users.map((u) => (
        <span
          key={u.user_id}
          className="inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium leading-tight text-white"
          style={{ backgroundColor: u.color || '#475569' }}
        >
          {u.name}
        </span>
      ))}
    </span>
  )
}
