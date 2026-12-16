import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import type { EmailOtpType, Session, User } from '@supabase/supabase-js'

import { supabaseClient } from './supabase'

interface AuthContextValue {
  configured: boolean
  loading: boolean
  session: Session | null
  user: User | null
  isPasswordRecovery: boolean
  authCallbackError: string | null
  signOut: () => Promise<void>
}

const AuthContext = createContext<AuthContextValue | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null)
  const [loading, setLoading] = useState(true)
  const [isPasswordRecovery, setIsPasswordRecovery] = useState(false)
  const [authCallbackError, setAuthCallbackError] = useState<string | null>(null)

  useEffect(() => {
    if (!supabaseClient) {
      setLoading(false)
      return
    }

    let active = true
    const url = new URL(window.location.href)
    const tokenHash = url.searchParams.get('token_hash')
    const otpType = url.searchParams.get('type')
    const validOtpTypes = ['email', 'signup', 'recovery', 'invite']
    const hasOtpCallback = Boolean(tokenHash && otpType && validOtpTypes.includes(otpType))
    const hasOtpParams = url.searchParams.has('token_hash') || url.searchParams.has('type')
    const hashParams = new URLSearchParams(url.hash.slice(1))
    const callbackError = url.searchParams.has('error') || url.searchParams.has('error_description')
      || hashParams.has('error') || hashParams.has('error_description')

    const { data: { subscription } } = supabaseClient.auth.onAuthStateChange((event, nextSession) => {
      if (!active) return
      setSession(nextSession)
      if (event !== 'INITIAL_SESSION' || (!hasOtpParams && !callbackError)) setLoading(false)
      if (event === 'PASSWORD_RECOVERY') {
        setIsPasswordRecovery(true)
        try { window.sessionStorage.setItem('arex-auth-password-recovery', 'true') } catch { /* El enlace sigue activo en esta pestaña. */ }
      }
      if (event === 'SIGNED_OUT') {
        setIsPasswordRecovery(false)
        try { window.sessionStorage.removeItem('arex-auth-password-recovery') } catch { /* No afecta al cierre de sesión. */ }
      }
    })

    if (hasOtpCallback && tokenHash && otpType) {
      url.searchParams.delete('token_hash')
      url.searchParams.delete('type')
      window.history.replaceState({}, document.title, `${url.pathname}${url.search}${url.hash}`)
      const verifiedType: EmailOtpType = otpType === 'signup' ? 'email' : otpType as EmailOtpType
      void supabaseClient.auth.verifyOtp({ token_hash: tokenHash, type: verifiedType }).then(({ data, error }) => {
        if (!active) return
        if (error) {
          setAuthCallbackError('El enlace venció o ya fue utilizado. Solicita uno nuevo e inténtalo otra vez.')
        } else {
          setSession(data.session)
          setAuthCallbackError(null)
          if (otpType === 'recovery') {
            setIsPasswordRecovery(true)
            try { window.sessionStorage.setItem('arex-auth-password-recovery', 'true') } catch { /* El enlace sigue activo en esta pestaña. */ }
          }
        }
        setLoading(false)
      }).catch(() => {
        if (!active) return
        setAuthCallbackError('No se pudo validar el enlace. Solicita uno nuevo e inténtalo otra vez.')
        setLoading(false)
      })
    } else if (hasOtpParams) {
      url.searchParams.delete('token_hash')
      url.searchParams.delete('type')
      window.history.replaceState({}, document.title, `${url.pathname}${url.search}${url.hash}`)
      setAuthCallbackError('El enlace no es válido. Solicita otro correo e inténtalo de nuevo.')
      setLoading(false)
    } else if (callbackError) {
      url.searchParams.delete('error')
      url.searchParams.delete('error_description')
      url.searchParams.delete('error_code')
      hashParams.delete('error')
      hashParams.delete('error_description')
      hashParams.delete('error_code')
      url.hash = hashParams.size ? hashParams.toString() : ''
      window.history.replaceState({}, document.title, `${url.pathname}${url.search}${url.hash}`)
      setAuthCallbackError('El enlace venció o no es válido. Solicita otro correo e inténtalo de nuevo.')
      setLoading(false)
    } else {
      void supabaseClient.auth.getSession().then(({ data, error }) => {
        if (!active) return
        if (!error) {
          setSession(data.session)
          try {
            if (data.session && window.sessionStorage.getItem('arex-auth-password-recovery') === 'true') {
              setIsPasswordRecovery(true)
            }
          } catch { /* La sesión se puede usar aunque el almacenamiento no esté disponible. */ }
        }
        setLoading(false)
      }).catch(() => {
        if (active) setLoading(false)
      })
    }

    return () => {
      active = false
      subscription.unsubscribe()
    }
  }, [])

  const signOut = useCallback(async () => {
    if (!supabaseClient) throw new Error('Supabase no está configurado.')
    const { error } = await supabaseClient.auth.signOut()
    if (error) throw error
  }, [])

  const value = useMemo<AuthContextValue>(() => ({
    configured: Boolean(supabaseClient),
    loading,
    session,
    user: session?.user ?? null,
    isPasswordRecovery,
    authCallbackError,
    signOut,
  }), [authCallbackError, isPasswordRecovery, loading, session, signOut])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext)
  if (!context) throw new Error('useAuth debe utilizarse dentro de AuthProvider.')
  return context
}