export function getAuthenticatedPath(user, fallback = '/') {
  if (user?.needs_password_setup) return '/set-password'
  if (user?.role === 'admin') return '/admin'
  return fallback || '/'
}
