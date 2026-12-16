import { useEffect, useState, type FormEvent } from 'react'
import { ArrowLeft, ArrowRight, BarChart3, Boxes, CircleAlert, LoaderCircle, LockKeyhole, Mail, ShieldCheck } from 'lucide-react'

import { useAuth } from '../auth/AuthProvider'
import { getAuthRedirectUrl, supabaseClient } from '../auth/supabase'
import '../styles/auth.css'

type AuthMode = 'sign-in' | 'sign-up' | 'recover' | 'new-password'
type Feedback = { kind: 'success' | 'error'; message: string }

function friendlyAuthError(error: unknown, mode: AuthMode): string {
  const message = error instanceof Error ? error.message.toLowerCase() : ''
  if (message.includes('invalid login credentials')) return 'El correo o la contraseña no son correctos.'
  if (message.includes('email not confirmed')) return 'Confirma tu correo electrónico antes de iniciar sesión.'
  if (message.includes('password should be at least') || message.includes('password is too short')) {
    return 'La contraseña debe tener al menos 8 caracteres.'
  }
  if (message.includes('empresa') && (message.includes('duplicate') || message.includes('unique'))) {
    return 'Ya existe una empresa con ese nombre y país. Contacta al administrador de esa empresa.'
  }
  if (mode === 'sign-up') return 'No se pudo crear la cuenta. Revisa los datos o intenta iniciar sesión.'
  if (mode === 'recover') return 'No se pudo enviar el correo. Inténtalo nuevamente más tarde.'
  if (mode === 'new-password') return 'No se pudo actualizar la contraseña. Solicita un enlace de recuperación nuevo.'
  return 'No se pudo iniciar sesión. Inténtalo nuevamente.'
}

export default function AuthPage() {
  const { configured, isPasswordRecovery, authCallbackError, signOut } = useAuth()
  const [mode, setMode] = useState<AuthMode>(isPasswordRecovery ? 'new-password' : 'sign-in')
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState<Feedback | null>(null)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [fullName, setFullName] = useState('')
  const [companyName, setCompanyName] = useState('')
  const [country, setCountry] = useState('')
  const [tradeName, setTradeName] = useState('')

  useEffect(() => {
    if (isPasswordRecovery) {
      setMode('new-password')
      setFeedback(null)
    }
  }, [isPasswordRecovery])

  const changeMode = (nextMode: AuthMode) => {
    setMode(nextMode)
    setFeedback(null)
    setPassword('')
    setConfirmPassword('')
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setFeedback(null)
    if (!supabaseClient) {
      setFeedback({ kind: 'error', message: 'Supabase no está configurado. Completa las variables de entorno del frontend.' })
      return
    }

    if (mode === 'sign-up' && [fullName, companyName, country, email].some((value) => !value.trim())) {
      setFeedback({ kind: 'error', message: 'Completa nombre, correo, empresa y país.' })
      return
    }
    if ((mode === 'sign-up' || mode === 'new-password') && password.length < 8) {
      setFeedback({ kind: 'error', message: 'La contraseña debe tener al menos 8 caracteres.' })
      return
    }
    if ((mode === 'sign-up' || mode === 'new-password') && password !== confirmPassword) {
      setFeedback({ kind: 'error', message: 'Las contraseñas no coinciden.' })
      return
    }

    setBusy(true)
    try {
      if (mode === 'sign-in') {
        const { error } = await supabaseClient.auth.signInWithPassword({
          email: email.trim().toLowerCase(),
          password,
        })
        if (error) throw error
      } else if (mode === 'sign-up') {
        const { error } = await supabaseClient.auth.signUp({
          email: email.trim().toLowerCase(),
          password,
          options: {
            emailRedirectTo: getAuthRedirectUrl(),
            data: {
              full_name: fullName.trim(),
              company_name: companyName.trim(),
              country: country.trim(),
              company_trade_name: tradeName.trim() || null,
            },
          },
        })
        if (error) throw error
        setMode('sign-in')
        setPassword('')
        setConfirmPassword('')
        setFeedback({
          kind: 'success',
          message: 'Registro recibido. Revisa tu correo y confirma la cuenta para activar el acceso a AREX.',
        })
      } else if (mode === 'recover') {
        const { error } = await supabaseClient.auth.resetPasswordForEmail(email.trim().toLowerCase(), {
          redirectTo: getAuthRedirectUrl(),
        })
        if (error) throw error
        setFeedback({
          kind: 'success',
          message: 'Si el correo está registrado, recibirás instrucciones para recuperar la contraseña.',
        })
      } else {
        const { error } = await supabaseClient.auth.updateUser({ password })
        if (error) throw error
        const { error: signOutError } = await supabaseClient.auth.signOut()
        if (signOutError) throw signOutError
        window.history.replaceState({}, document.title, '/login')
        setPassword('')
        setConfirmPassword('')
        setMode('sign-in')
        setFeedback({ kind: 'success', message: 'Contraseña actualizada. Ya puedes iniciar sesión.' })
      }
    } catch (error) {
      setFeedback({ kind: 'error', message: friendlyAuthError(error, mode) })
    } finally {
      setBusy(false)
    }
  }

  async function cancelRecovery() {
    try {
      await signOut()
      window.history.replaceState({}, document.title, '/login')
      changeMode('sign-in')
    } catch {
      setFeedback({ kind: 'error', message: 'No se pudo cerrar la sesión de recuperación. Inténtalo de nuevo.' })
    }
  }

  const isSignUp = mode === 'sign-up'
  const isRecover = mode === 'recover'
  const isNewPassword = mode === 'new-password'
  const title = isSignUp ? 'Crea tu cuenta' : isRecover ? 'Recupera tu acceso' : isNewPassword ? 'Nueva contraseña' : 'Te damos la bienvenida'
  const description = isSignUp
    ? 'Registra tu usuario y espacio empresarial para comenzar.'
    : isRecover
      ? 'Te enviaremos un enlace seguro para restablecer tu contraseña.'
      : isNewPassword
        ? 'Elige una contraseña nueva para tu cuenta AREX.'
        : 'Inicia sesión para continuar a tu espacio de trabajo.'

  return (
    <main className="auth-page">
      <section className="auth-story" aria-label="AREX inteligencia de compras">
        <div className="auth-brand">
          <span className="auth-brand-mark"><Boxes size={21} strokeWidth={2} /></span>
          <span><strong>AREX</strong><small>INTELLIGENCE</small></span>
          <span className="auth-version">2.0</span>
        </div>
        <div className="auth-story-content">
          <span className="auth-eyebrow"><BarChart3 size={15} /> INTELIGENCIA PARA COMPRAR MEJOR</span>
          <h1>Claridad en tus datos.<br /><span>Confianza en cada decisión.</span></h1>
          <p>Un espacio seguro para analizar compras, inventario y abastecimiento de tu empresa.</p>
        </div>
        <div className="auth-story-footer"><ShieldCheck size={16} /> Acceso seguro gestionado por Supabase Auth</div>
        <div className="auth-decoration auth-decoration--one" aria-hidden="true" />
        <div className="auth-decoration auth-decoration--two" aria-hidden="true" />
      </section>

      <section className="auth-form-side">
        <div className="auth-form-card">
          <div className="auth-form-heading">
            <span className="auth-form-icon"><LockKeyhole size={19} /></span>
            <div>
              <p className="auth-kicker">ACCESO A AREX</p>
              <h2>{title}</h2>
              <p className="auth-description">{description}</p>
            </div>
          </div>

          {!configured && (
            <div className="auth-feedback auth-feedback--error" role="alert">
              <CircleAlert size={17} />
              <span>Supabase no está configurado. Define <code>VITE_SUPABASE_URL</code> y <code>VITE_SUPABASE_ANON_KEY</code> y reinicia el frontend.</span>
            </div>
          )}

          {authCallbackError && (
            <div className="auth-feedback auth-feedback--error" role="alert">
              <CircleAlert size={17} />
              <span>{authCallbackError}</span>
            </div>
          )}

          {feedback && (
            <div className={`auth-feedback auth-feedback--${feedback.kind}`} role={feedback.kind === 'error' ? 'alert' : 'status'}>
              {feedback.kind === 'error' ? <CircleAlert size={17} /> : <Mail size={17} />}
              <span>{feedback.message}</span>
            </div>
          )}

          <form className="auth-form" onSubmit={(event) => void handleSubmit(event)}>
            {isSignUp && (
              <>
                <label className="auth-field">
                  <span>Nombre completo</span>
                  <input autoComplete="name" maxLength={120} required value={fullName} onChange={(event) => setFullName(event.target.value)} />
                </label>
                <label className="auth-field">
                  <span>Nombre de la empresa</span>
                  <input autoComplete="organization" maxLength={160} required value={companyName} onChange={(event) => setCompanyName(event.target.value)} />
                </label>
                <div className="auth-field-row">
                  <label className="auth-field">
                    <span>País</span>
                    <input autoComplete="country-name" maxLength={100} required value={country} onChange={(event) => setCountry(event.target.value)} />
                  </label>
                  <label className="auth-field">
                    <span>Nombre comercial <small>Opcional</small></span>
                    <input autoComplete="organization" maxLength={160} value={tradeName} onChange={(event) => setTradeName(event.target.value)} />
                  </label>
                </div>
              </>
            )}

            {!isNewPassword && (
              <label className="auth-field">
                <span>Correo electrónico</span>
                <input
                  autoComplete="email"
                  maxLength={254}
                  required
                  type="email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                />
              </label>
            )}

            {!isRecover && (
              <label className="auth-field">
                <span>{isNewPassword ? 'Nueva contraseña' : 'Contraseña'}</span>
                <input
                  autoComplete={isNewPassword ? 'new-password' : isSignUp ? 'new-password' : 'current-password'}
                  minLength={isSignUp || isNewPassword ? 8 : undefined}
                  maxLength={128}
                  required
                  type="password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                />
              </label>
            )}

            {(isSignUp || isNewPassword) && (
              <label className="auth-field">
                <span>Confirmar contraseña</span>
                <input
                  autoComplete="new-password"
                  minLength={8}
                  maxLength={128}
                  required
                  type="password"
                  value={confirmPassword}
                  onChange={(event) => setConfirmPassword(event.target.value)}
                />
              </label>
            )}

            {mode === 'sign-in' && (
              <button className="auth-text-button auth-forgot-link" type="button" onClick={() => changeMode('recover')}>
                ¿Olvidaste tu contraseña?
              </button>
            )}

            <button className="auth-submit" type="submit" disabled={busy || !configured}>
              {busy ? <LoaderCircle className="auth-spinner" size={17} /> : <span>{isSignUp ? 'Crear cuenta' : isRecover ? 'Enviar enlace de recuperación' : isNewPassword ? 'Actualizar contraseña' : 'Iniciar sesión'}</span>}
              {!busy && <ArrowRight size={17} />}
            </button>
          </form>

          <div className="auth-mode-switch">
            {isSignUp ? (
              <>¿Ya tienes una cuenta? <button className="auth-text-button" type="button" onClick={() => changeMode('sign-in')}>Inicia sesión</button></>
            ) : isRecover || isNewPassword ? (
              <button className="auth-text-button auth-back-button" type="button" onClick={() => void (isNewPassword ? cancelRecovery() : changeMode('sign-in'))}><ArrowLeft size={14} /> Volver al inicio de sesión</button>
            ) : (
              <>¿Aún no tienes una cuenta? <button className="auth-text-button" type="button" onClick={() => changeMode('sign-up')}>Crear cuenta</button></>
            )}
          </div>
        </div>
        <p className="auth-privacy-note"><ShieldCheck size={14} /> Tus credenciales se procesan de forma segura por Supabase.</p>
      </section>
    </main>
  )
}