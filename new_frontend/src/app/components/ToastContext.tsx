'use client'
import React, { createContext, useContext, useState, useCallback, useMemo, useRef, useEffect } from 'react'
import Toast from './Toast'
import styles from './Toast.module.css'

type ToastType = 'success' | 'error' | 'info'

interface ToastContextValue {
  showToast: (message: string, type?: ToastType) => void
}

interface ToastItem { id: number; message: string; type: ToastType }

const MAX_VISIBLE = 4
const DURATION_MS = { success: 4000, info: 4000, error: 6000 }

const ToastContext = createContext<ToastContextValue>({ showToast: () => {} })

export function useToast() { return useContext(ToastContext) }

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([])
  const nextId = useRef(0)
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>())

  const dismiss = useCallback((id: number) => {
    const t = timers.current.get(id)
    if (t) clearTimeout(t)
    timers.current.delete(id)
    setToasts(list => list.filter(x => x.id !== id))
  }, [])

  const startTimer = useCallback(({ id, type }: ToastItem) => {
    clearTimeout(timers.current.get(id))
    timers.current.set(id, setTimeout(() => dismiss(id), DURATION_MS[type]))
  }, [dismiss])

  const showToast = useCallback((message: string, type: ToastType = 'info') => {
    const toast = { id: nextId.current++, message, type }
    // The same message again replaces the one on screen instead of stacking up.
    setToasts(list => [...list.filter(t => t.message !== message || t.type !== type), toast].slice(-MAX_VISIBLE))
    startTimer(toast)
  }, [startTimer])

  // A toast being read or operated (hover, keyboard focus) doesn't disappear.
  const pause = () => { timers.current.forEach(clearTimeout); timers.current.clear() }
  const resume = () => toasts.forEach(startTimer)

  useEffect(() => {
    const map = timers.current
    return () => { map.forEach(clearTimeout); map.clear() }
  }, [])

  const value = useMemo(() => ({ showToast }), [showToast])

  const close = (id: number) => {
    dismiss(id)
    // The closed toast can't report the pointer leaving it, so restart the paused ones here.
    toasts.filter(t => t.id !== id).forEach(startTimer)
  }

  const renderToast = (t: ToastItem) => (
    <Toast key={t.id} message={t.message} type={t.type} onClose={() => close(t.id)} />
  )

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className={styles.stack} onMouseEnter={pause} onMouseLeave={resume} onFocus={pause} onBlur={resume}>
        {/* Both live regions exist before any message: screen readers ignore regions added with their text. */}
        <div className={styles.region} role="status" aria-atomic="false">
          {toasts.filter(t => t.type !== 'error').map(renderToast)}
        </div>
        <div className={styles.region} role="alert" aria-atomic="false">
          {toasts.filter(t => t.type === 'error').map(renderToast)}
        </div>
      </div>
    </ToastContext.Provider>
  )
}
