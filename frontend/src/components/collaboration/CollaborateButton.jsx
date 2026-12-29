import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AnimatePresence, motion } from 'framer-motion'
import { Users, X, UserPlus, Loader2 } from 'lucide-react'
import api from '../../api/client'
import { useToast } from '../../hooks/useToast'
import { resolveMediaUrl } from '../../lib/media'
import { usePresenceForForm } from '../../context/RealtimeContext'

function Avatar({ name, src, size = 'w-7 h-7 text-xs' }) {
  return (
    <span className={`${size} rounded-full bg-gray-100 dark:bg-ink-800 text-gray-600 dark:text-gray-300 flex items-center justify-center font-semibold overflow-hidden shrink-0`}>
      {src ? <img src={resolveMediaUrl(src)} alt="" className="w-full h-full object-cover" /> : (name?.charAt(0)?.toUpperCase() || '?')}
    </span>
  )
}

function PresenceStack({ presence, selfId }) {
  const others = presence.filter((u) => u.user_id !== selfId)
  if (!others.length) return null
  return (
    <span className="hidden sm:flex items-center -space-x-1.5 mr-1" aria-label={others.map((u) => u.name).join(', ')}>
      {others.slice(0, 4).map((u) => (
        <span
          key={u.user_id}
          title={u.name}
          className="w-7 h-7 rounded-full border-2 border-white dark:border-ink-900 flex items-center justify-center text-[11px] font-semibold text-white"
          style={{ backgroundColor: u.color || '#475569' }}
        >
          {u.name?.charAt(0)?.toUpperCase() || '?'}
        </span>
      ))}
      {others.length > 4 && (
        <span className="w-7 h-7 rounded-full border-2 border-white dark:border-ink-900 bg-gray-100 dark:bg-ink-800 text-[11px] font-semibold text-gray-600 dark:text-gray-300 flex items-center justify-center">
          +{others.length - 4}
        </span>
      )}
    </span>
  )
}

export default function CollaborateButton({ formId }) {
  const { t } = useTranslation()
  const toast = useToast()
  const [open, setOpen] = useState(false)
  const [loading, setLoading] = useState(false)
  const [isOwner, setIsOwner] = useState(false)
  const [owner, setOwner] = useState(null)
  const [items, setItems] = useState([])
  const [email, setEmail] = useState('')
  const [inviting, setInviting] = useState(false)
  const [removingId, setRemovingId] = useState(null)
  const [error, setError] = useState('')
  const inputRef = useRef(null)
  const presence = usePresenceForForm(formId)
  const selfId = (() => {
    try { return JSON.parse(localStorage.getItem('user') || 'null')?.id } catch { return null }
  })()

  const load = useCallback(() => {
    if (!formId) return
    setLoading(true)
    api.get(`/forms/${formId}/collaborators`)
      .then((res) => {
        setIsOwner(!!res.data.is_owner)
        setOwner(res.data.owner || null)
        setItems(res.data.data || [])
      })
      .catch((err) => {
        setError(err.response?.data?.detail || err.response?.data?.message || t('collab.loadFailed'))
      })
      .finally(() => setLoading(false))
  }, [formId, t])

  useEffect(() => {
    if (!open) return
    setError('')
    load()
    setTimeout(() => inputRef.current?.focus(), 80)
  }, [open, load])

  useEffect(() => {
    if (!open) return
    const onKey = (e) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open])

  const handleInvite = async (e) => {
    e.preventDefault()
    const trimmed = email.trim()
    if (!trimmed || inviting) return
    setInviting(true)
    setError('')
    try {
      const res = await api.post(`/forms/${formId}/collaborators`, { email: trimmed })
      setItems((prev) => [...prev, res.data])
      setEmail('')
      toast.success(t('collab.invitedSuccess'))
    } catch (err) {
      setError(err.response?.data?.message || err.response?.data?.detail || t('collab.inviteFailed'))
    } finally {
      setInviting(false)
    }
  }

  const handleRemove = async (userId) => {
    if (removingId) return
    setRemovingId(userId)
    setError('')
    try {
      await api.delete(`/forms/${formId}/collaborators/${userId}`)
      setItems((prev) => prev.filter((c) => c.user_id !== userId))
      toast.success(t('collab.removedSuccess'))
    } catch (err) {
      setError(err.response?.data?.message || err.response?.data?.detail || t('collab.removeFailed'))
    } finally {
      setRemovingId(null)
    }
  }

  if (!formId) return null

  return (
    <>
      <PresenceStack presence={presence} selfId={selfId} />
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="inline-flex items-center gap-1.5 h-9 px-2.5 sm:px-3 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-ink-900 text-sm font-medium text-gray-600 dark:text-gray-300 hover:text-ink dark:hover:text-gray-100 hover:border-gray-300 dark:hover:border-gray-600 transition-colors"
        aria-label={t('collab.button')}
        title={t('collab.button')}
      >
        <Users className="w-4 h-4" />
        <span className="hidden sm:inline">{t('collab.button')}</span>
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-50 flex items-center justify-center bg-ink/50 p-4 backdrop-blur-sm"
            onClick={() => setOpen(false)}
          >
            <motion.div
              initial={{ scale: 0.97, y: 8, opacity: 0 }}
              animate={{ scale: 1, y: 0, opacity: 1 }}
              exit={{ scale: 0.97, y: 8, opacity: 0 }}
              transition={{ duration: 0.14 }}
              className="bg-white dark:bg-ink-900 border border-gray-200 dark:border-ink-800 rounded-2xl w-full max-w-md shadow-lift overflow-hidden"
              onClick={(e) => e.stopPropagation()}
              role="dialog"
              aria-modal="true"
              aria-labelledby="collab-modal-title"
            >
              <div className="px-5 pt-5 pb-4 flex items-start justify-between gap-3">
                <div>
                  <h3 id="collab-modal-title" className="font-display text-lg font-semibold text-ink dark:text-gray-100">
                    {t('collab.title')}
                  </h3>
                  <p className="text-sm text-gray-500 dark:text-gray-400 mt-0.5">
                    {t('collab.subtitle')}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setOpen(false)}
                  className="p-1.5 -mr-1 rounded-lg text-gray-400 hover:text-ink dark:hover:text-gray-100 hover:bg-gray-100 dark:hover:bg-ink-800 transition-colors"
                  aria-label={t('common.close')}
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              {isOwner && (
                <form onSubmit={handleInvite} className="px-5 pb-4">
                  <label className="field-label" htmlFor="collab-email">{t('collab.inviteLabel')}</label>
                  <div className="flex gap-2">
                    <input
                      ref={inputRef}
                      id="collab-email"
                      type="email"
                      value={email}
                      onChange={(e) => { setEmail(e.target.value); setError('') }}
                      placeholder={t('collab.invitePlaceholder')}
                      className="input-field flex-1 min-w-0"
                      autoComplete="off"
                      required
                    />
                    <button
                      type="submit"
                      disabled={inviting || !email.trim()}
                      className="inline-flex items-center gap-1.5 h-11 px-4 rounded-xl bg-primary text-white text-sm font-semibold hover:bg-primary-600 transition-colors disabled:opacity-50 disabled:cursor-not-allowed shrink-0"
                    >
                      {inviting ? <Loader2 className="w-4 h-4 animate-spin" /> : <UserPlus className="w-4 h-4" />}
                    </button>
                  </div>
                </form>
              )}

              {error && (
                <div className="mx-5 mb-3 rounded-xl border border-incorrect/30 bg-incorrect-soft px-3 py-2 text-sm text-incorrect" role="alert">
                  {error}
                </div>
              )}

              <div className="px-5 pb-5">
                <p className="field-label">{t('collab.people')}</p>
                {loading ? (
                  <div className="flex items-center gap-2 py-6 text-sm text-gray-500 dark:text-gray-400">
                    <Loader2 className="w-4 h-4 animate-spin" /> {t('common.loading')}
                  </div>
                ) : (
                  <ul className="divide-y divide-gray-100 dark:divide-gray-800 border border-gray-100 dark:border-gray-800 rounded-xl overflow-hidden max-h-64 overflow-y-auto">
                    {owner && (
                      <li className="flex items-center gap-3 px-3 py-2.5">
                        <Avatar name={owner.name} src={owner.avatar} />
                        <div className="min-w-0 flex-1">
                          <p className="text-sm font-medium text-ink dark:text-gray-100 truncate">{owner.name}</p>
                          <p className="text-xs text-gray-400 truncate">{owner.email}</p>
                        </div>
                        <span className="text-xs font-medium text-gray-400">{t('collab.owner')}</span>
                      </li>
                    )}
                    {items.map((c) => (
                      <li key={c.user_id} className="flex items-center gap-3 px-3 py-2.5">
                        <Avatar name={c.name} src={c.avatar} />
                        <div className="min-w-0 flex-1">
                          <p className="text-sm font-medium text-ink dark:text-gray-100 truncate">{c.name}</p>
                          <p className="text-xs text-gray-400 truncate">{c.email}</p>
                        </div>
                        {isOwner ? (
                          <button
                            type="button"
                            onClick={() => handleRemove(c.user_id)}
                            disabled={removingId === c.user_id}
                            className="text-xs font-medium text-incorrect hover:bg-incorrect-soft px-2 py-1 rounded-lg transition-colors disabled:opacity-50"
                          >
                            {removingId === c.user_id ? t('collab.removing') : t('collab.remove')}
                          </button>
                        ) : (
                          <span className="text-xs font-medium text-gray-400">{t('collab.collaborator')}</span>
                        )}
                      </li>
                    ))}
                    {!owner && items.length === 0 && (
                      <li className="px-3 py-6 text-center text-sm text-gray-400">{t('collab.empty')}</li>
                    )}
                  </ul>
                )}
                {!isOwner && !loading && (
                  <p className="text-xs text-gray-400 dark:text-gray-500 mt-3">{t('collab.ownerOnlyHint')}</p>
                )}
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </>
  )
}
