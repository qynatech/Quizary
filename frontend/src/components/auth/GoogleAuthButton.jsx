import { useEffect, useRef } from 'react'

const GIS_SCRIPT = 'https://accounts.google.com/gsi/client'
let gisPromise = null

function loadGis() {
  if (window.google?.accounts?.id) return Promise.resolve()
  if (!gisPromise) {
    gisPromise = new Promise((resolve, reject) => {
      const script = document.createElement('script')
      script.src = GIS_SCRIPT
      script.async = true
      script.defer = true
      script.onload = () => resolve()
      script.onerror = () => {
        gisPromise = null
        script.remove()
        reject(new Error('Failed to load Google Identity Services'))
      }
      document.head.appendChild(script)
    })
  }
  return gisPromise
}

export function GoogleAuthButton({ onCredential, onError, text = 'continue_with' }) {
  const clientId = import.meta.env.VITE_GOOGLE_CLIENT_ID
  const containerRef = useRef(null)
  const credentialRef = useRef(onCredential)
  const errorRef = useRef(onError)

  useEffect(() => {
    credentialRef.current = onCredential
    errorRef.current = onError
  })

  useEffect(() => {
    if (!clientId) return undefined
    let cancelled = false
    loadGis()
      .then(() => {
        if (cancelled || !containerRef.current) return
        window.google.accounts.id.initialize({
          client_id: clientId,
          callback: (response) => {
            if (response?.credential) credentialRef.current?.(response.credential)
            else errorRef.current?.()
          },
          ux_mode: 'popup',
          auto_select: false,
          cancel_on_tap_outside: true,
        })
        window.google.accounts.id.renderButton(containerRef.current, {
          type: 'standard',
          theme: 'outline',
          size: 'large',
          shape: 'pill',
          text,
          logo_alignment: 'left',
          width: Math.min(Math.max(containerRef.current.clientWidth || 320, 200), 400),
        })
      })
      .catch(() => {
        if (!cancelled) errorRef.current?.()
      })
    return () => {
      cancelled = true
    }
  }, [clientId, text])

  if (!clientId) return null
  return (
    <div>
      <div ref={containerRef} className="flex min-h-[44px] justify-center" />
    </div>
  )
}
