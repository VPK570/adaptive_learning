'use client'

import { CheckCircle, AlertCircle, Info, X } from 'lucide-react'
import styles from './Toast.module.css'

const icons = { success: CheckCircle, error: AlertCircle, info: Info }

/** One message. Announced by the live region around it (see ToastContext), so it has no role of its own. */
export default function Toast({ message, type, onClose }: { message: string; type: 'success' | 'error' | 'info'; onClose: () => void }) {
  const Icon = icons[type]
  return (
    <div className={`${styles.toast} ${styles[type]}`}>
      <Icon size={18} className={styles.icon} aria-hidden="true" />
      <span className={styles.message}>{message}</span>
      <button type="button" className={styles.close} onClick={onClose} aria-label="Close"><X size={16} aria-hidden="true" /></button>
    </div>
  )
}
