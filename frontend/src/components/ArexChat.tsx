import { useEffect, useRef, useState, type PointerEvent, type FormEvent, type KeyboardEvent } from 'react'
import { Bot, ChevronDown, LoaderCircle, Mic, Send, Sparkles, Trash2, Volume2, X } from 'lucide-react'

import { streamArexChat, type ArexChatMessage } from '../api/client'
import { useAuth } from '../auth/AuthProvider'
import '../styles/arex.css'

interface ChatMessage extends ArexChatMessage {
  id: number
  pending?: boolean
}

const SUGGESTIONS = [
  '¿Qué puede hacer Arex en esta versión?',
  '¿Qué métricas suelen ayudar en compras e inventarios?',
  '¿Cómo se interpreta una proyección de demanda?',
]

export default function ArexChat() {
  const { session, user } = useAuth()
  const [open, setOpen] = useState(false)
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [position, setPosition] = useState<{ left: number; top: number } | null>(null)
  const panelRef = useRef<HTMLElement>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const requestRef = useRef<AbortController | null>(null)
  const nextId = useRef(1)

  useEffect(() => {
    requestRef.current?.abort()
    requestRef.current = null
    setMessages([])
    setError(null)
    setSending(false)
  }, [user?.id])

  useEffect(() => {
    const openChat = () => setOpen(true)
    window.addEventListener('arex:open-chat', openChat)
    return () => window.removeEventListener('arex:open-chat', openChat)
  }, [])

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' })
  }, [messages, open])

  useEffect(() => () => requestRef.current?.abort(), [])

  function beginDrag(event: PointerEvent<HTMLElement>) {
    if ((event.target as HTMLElement).closest('button')) return
    const panel = panelRef.current
    if (!panel) return
    const rect = panel.getBoundingClientRect()
    event.currentTarget.setPointerCapture(event.pointerId)
    const offsetX = event.clientX - rect.left
    const offsetY = event.clientY - rect.top
    const move = (moveEvent: globalThis.PointerEvent) => {
      setPosition({
        left: Math.max(8, Math.min(window.innerWidth - panel.offsetWidth, moveEvent.clientX - offsetX)),
        top: Math.max(8, Math.min(window.innerHeight - panel.offsetHeight, moveEvent.clientY - offsetY)),
      })
    }
    const stop = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', stop)
      window.removeEventListener('pointercancel', stop)
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', stop, { once: true })
    window.addEventListener('pointercancel', stop, { once: true })
  }

  async function sendMessage(event?: FormEvent<HTMLFormElement>, suggestedMessage?: string) {
    event?.preventDefault()
    const content = (suggestedMessage ?? draft).trim()
    if (!content || sending) return
    if (!session?.access_token) {
      setError('La sesión web no está disponible. Vuelve a iniciar sesión.')
      return
    }

    const history = messages.filter((item) => !item.pending).slice(-8).map(({ role, content: text }) => ({ role, content: text }))
    const userMessage: ChatMessage = { id: nextId.current++, role: 'user', content }
    const assistantMessage: ChatMessage = { id: nextId.current++, role: 'assistant', content: '', pending: true }
    const assistantId = assistantMessage.id
    const controller = new AbortController()
    requestRef.current = controller
    setMessages((current) => [...current, userMessage, assistantMessage])
    setDraft('')
    setError(null)
    setSending(true)

    try {
      await streamArexChat(content, history, session.access_token, (text) => {
        setMessages((current) => current.map((item) => item.id === assistantId
          ? { ...item, content: item.content + text }
          : item))
      }, controller.signal)
      setMessages((current) => current.map((item) => item.id === assistantId ? { ...item, pending: false } : item))
    } catch (reason) {
      if (controller.signal.aborted) return
      setError(reason instanceof Error ? reason.message : 'No se pudo completar la respuesta de Arex.')
      setMessages((current) => current.map((item) => item.id === assistantId
        ? { ...item, content: item.content || 'No pude completar esta respuesta.', pending: false }
        : item))
    } finally {
      if (requestRef.current === controller) requestRef.current = null
      setSending(false)
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      void sendMessage()
    }
  }

  function speak(content: string) {
    if (!('speechSynthesis' in window)) {
      setError('La lectura de voz no está disponible en este navegador.')
      return
    }
    window.speechSynthesis.cancel()
    const utterance = new SpeechSynthesisUtterance(content)
    utterance.lang = 'es-ES'
    window.speechSynthesis.speak(utterance)
  }

  return (
    <div className="arex-chat-root">
      {open && (
        <section
          className="arex-chat-panel"
          ref={panelRef}
          aria-label="Chat con Arex"
          style={position ? { left: position.left, top: position.top, right: 'auto', bottom: 'auto' } : undefined}
        >
          <header className="arex-chat-header" onPointerDown={beginDrag}>
            <div className="arex-chat-brand"><span><Bot size={18} /></span><div><strong>Arex IA</strong><small>Asistente de compras e inventarios</small></div></div>
            <div className="arex-chat-header-actions">
              <button type="button" title="Limpiar conversación" aria-label="Limpiar conversación" disabled={sending} onClick={() => { setMessages([]); setError(null) }}><Trash2 size={15} /></button>
              <button type="button" title="Minimizar chat" aria-label="Minimizar chat" onClick={() => setOpen(false)}><ChevronDown size={17} /></button>
              <button type="button" title="Cerrar chat" aria-label="Cerrar chat" onClick={() => setOpen(false)}><X size={16} /></button>
            </div>
          </header>

          <div className="arex-chat-scope"><Sparkles size={13} /><span>Gemini responde cuando la clave del servidor está configurada; este chat aún no accede a tus datos.</span></div>

          <div className="arex-chat-messages" ref={scrollRef} aria-live="polite" aria-relevant="additions text">
            {messages.length === 0 && (
              <div className="arex-chat-welcome">
                <span className="arex-chat-welcome-icon"><Bot size={23} /></span>
                <h2>Hola, soy Arex</h2>
                <p>Puedo conversar sobre compras, abastecimiento, inventarios y análisis. En esta etapa no veo tus archivos ni puedo consultar o modificar datos.</p>
                <div className="arex-chat-suggestions">
                  {SUGGESTIONS.map((suggestion) => <button key={suggestion} type="button" disabled={sending} onClick={() => void sendMessage(undefined, suggestion)}>{suggestion}</button>)}
                </div>
              </div>
            )}
            {messages.map((item) => (
              <article className={`arex-chat-message arex-chat-message--${item.role}`} key={item.id}>
                {item.role === 'assistant' && <span className="arex-chat-message-icon"><Bot size={14} /></span>}
                <div className="arex-chat-bubble">
                  {item.pending && !item.content
                    ? <span className="arex-chat-thinking"><LoaderCircle size={14} className="arex-chat-spin" /> Arex está pensando…</span>
                    : <p>{item.content}</p>}
                  {item.role === 'assistant' && item.content && !item.pending && (
                    <button className="arex-chat-speak" type="button" aria-label="Leer respuesta en voz alta" title="Leer respuesta" onClick={() => speak(item.content)}><Volume2 size={13} /></button>
                  )}
                </div>
              </article>
            ))}
          </div>

          {error && <p className="arex-chat-error" role="alert">{error}</p>}

          <form className="arex-chat-composer" onSubmit={(event) => void sendMessage(event)}>
            <div className="arex-chat-input-wrap">
              <textarea
                aria-label="Mensaje para Arex"
                value={draft}
                maxLength={4000}
                rows={2}
                placeholder="Escribe tu mensaje…"
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={handleKeyDown}
                disabled={sending}
              />
              <button type="button" className="arex-chat-mic" disabled title="Entrada por voz pendiente" aria-label="Entrada por voz pendiente"><Mic size={16} /></button>
            </div>
            <button className="arex-chat-send" type="submit" disabled={sending || !draft.trim()} aria-label={sending ? 'Arex está respondiendo' : 'Enviar mensaje'}>
              {sending ? <LoaderCircle size={17} className="arex-chat-spin" /> : <Send size={16} />}
            </button>
          </form>
          <footer className="arex-chat-footer">Las respuestas pueden requerir verificación; no se han conectado fuentes de datos.</footer>
        </section>
      )}
      <button
        className={`arex-chat-launcher${open ? ' arex-chat-launcher--open' : ''}`}
        type="button"
        aria-label={open ? 'Cerrar chat de Arex' : 'Abrir chat de Arex'}
        onClick={() => setOpen((current) => !current)}
      >
        {open ? <X size={20} /> : <><Bot size={20} /><span>Preguntar a Arex</span></>}
      </button>
    </div>
  )
}