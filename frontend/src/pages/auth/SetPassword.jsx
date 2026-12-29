import { useState } from 'react'
import { useNavigate, useLocation } from 'react-router-dom'
import { motion } from 'framer-motion'
import { Eye, EyeOff, Lock, AlertCircle } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useAuth } from '../../hooks/useAuth'
import { Button, Input, Card } from '../../components/ui'
import { AuthShell } from '../../components/auth/AuthShell'
import { getAuthenticatedPath } from '../../lib/authRedirect'

export default function SetPassword() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const location = useLocation()
  const { setupPassword, logout } = useAuth()
  const from = location.state?.from || new URLSearchParams(location.search).get('next') || '/'

  const [form, setForm] = useState({ password: '', password_confirmation: '' })
  const [showPassword, setShowPassword] = useState(false)
  const [showConfirm, setShowConfirm] = useState(false)
  const [error, setError] = useState('')
  const [fieldErrors, setFieldErrors] = useState({})
  const [loading, setLoading] = useState(false)

  function validate() {
    const errors = {}
    if (!form.password) errors.password = t('auth.passwordRequired')
    else if (form.password.length < 8) errors.password = t('auth.passwordMin')
    else if (!/^[!-~]+$/.test(form.password)) errors.password = t('auth.passwordInvalid')
    if (!form.password_confirmation) errors.password_confirmation = t('auth.confirmRequired')
    else if (form.password !== form.password_confirmation) errors.password_confirmation = t('auth.confirmMismatch')
    setFieldErrors(errors)
    return Object.keys(errors).length === 0
  }

  async function handleSubmit(e) {
    e.preventDefault()
    setError('')
    if (!validate()) return
    setLoading(true)
    try {
      const updated = await setupPassword(form.password, form.password_confirmation)
      navigate(getAuthenticatedPath(updated, from), { replace: true })
    } catch (err) {
      const status = err.response?.status
      const msg = err.response?.data?.message
      if (status === 422) {
        const errors = {}
        let schemaMsg = ''
        const details = err.response?.data?.errors || []
        details.forEach((item) => {
          const key = Object.keys(item)[0]
          if (!key) return
          if (key === '_schema') schemaMsg = item[key]
          else if (key === 'new_password') errors.password = item[key]
          else if (key === 'new_password_confirmation') errors.password_confirmation = item[key]
          else errors[key] = item[key]
        })
        if (schemaMsg) setError(schemaMsg)
        else if (Object.keys(errors).length) setFieldErrors(errors)
        else setError(msg || t('auth.validationFailed'))
      } else {
        setError(msg || t('auth.somethingWrong'))
      }
    } finally {
      setLoading(false)
    }
  }

  async function handleLogout() {
    await logout()
    navigate('/login', { replace: true })
  }

  function update(field, value) {
    setForm((prev) => ({ ...prev, [field]: value }))
    if (fieldErrors[field]) setFieldErrors((prev) => ({ ...prev, [field]: '' }))
  }

  return (
    <AuthShell
      eyebrow={t('auth.setPasswordEyebrow')}
      title={t('auth.setPasswordTitle')}
      subtitle={t('auth.setPasswordSubtitle')}
      footer={
        <>
          {t('auth.setPasswordLogoutPrompt')}{' '}
          <button
            type="button"
            onClick={handleLogout}
            className="font-semibold text-primary hover:text-primary-600 transition-colors"
          >
            {t('auth.setPasswordLogout')}
          </button>
        </>
      }
    >
      <motion.div initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.35 }}>
        <Card className="p-6 md:p-7">
          {error && (
            <motion.div
              initial={{ opacity: 0, y: -8 }}
              animate={{ opacity: 1, y: 0 }}
              className="flex items-center gap-2 bg-incorrect-soft border border-incorrect/20 text-incorrect px-4 py-3 rounded-xl text-sm mb-5"
            >
              <AlertCircle className="w-4 h-4 shrink-0" />
              {error}
            </motion.div>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            <div className="relative">
              <Input
                label={t('auth.newPassword')}
                type={showPassword ? 'text' : 'password'}
                placeholder={t('auth.passwordHint')}
                value={form.password}
                onChange={(e) => update('password', e.target.value)}
                error={fieldErrors.password}
                autoComplete="new-password"
                className="pl-10 pr-10"
              />
              <Lock className="pointer-events-none absolute left-3.5 top-12 -translate-y-1/2 w-[18px] h-[18px] text-gray-400 dark:text-gray-500" />
              <button
                type="button"
                onClick={() => setShowPassword((p) => !p)}
                className="absolute right-3.5 top-12 -translate-y-1/2 text-gray-400 dark:text-gray-500 hover:text-gray-600 dark:hover:text-gray-400 transition-colors"
                aria-label={showPassword ? t('auth.hidePassword') : t('auth.showPassword')}
              >
                {showPassword ? <EyeOff className="w-[18px] h-[18px]" /> : <Eye className="w-[18px] h-[18px]" />}
              </button>
            </div>

            <div className="relative">
              <Input
                label={t('auth.confirmPassword')}
                type={showConfirm ? 'text' : 'password'}
                placeholder={t('auth.confirmPassword')}
                value={form.password_confirmation}
                onChange={(e) => update('password_confirmation', e.target.value)}
                error={fieldErrors.password_confirmation}
                autoComplete="new-password"
                className="pl-10 pr-10"
              />
              <Lock className="pointer-events-none absolute left-3.5 top-12 -translate-y-1/2 w-[18px] h-[18px] text-gray-400 dark:text-gray-500" />
              <button
                type="button"
                onClick={() => setShowConfirm((p) => !p)}
                className="absolute right-3.5 top-12 -translate-y-1/2 text-gray-400 dark:text-gray-500 hover:text-gray-600 dark:hover:text-gray-400 transition-colors"
                aria-label={showConfirm ? t('auth.hidePassword') : t('auth.showPassword')}
              >
                {showConfirm ? <EyeOff className="w-[18px] h-[18px]" /> : <Eye className="w-[18px] h-[18px]" />}
              </button>
            </div>

            <Button type="submit" loading={loading} className="w-full" size="lg">
              {t('auth.setPasswordSubmit')}
            </Button>
          </form>
        </Card>
      </motion.div>
    </AuthShell>
  )
}
