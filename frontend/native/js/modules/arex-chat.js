import { button, element } from '../core/dom.js'
import { currentRoute } from '../core/router.js'
import { agentScope, emit, updateViews, requestView, rememberProjection } from '../services/agent.js'
import { getActiveCompanyId } from '../services/active-company.js'
import { downloadFile, requestApi, streamEvents } from '../services/api-client.js'

const suggestions = [
  'Hazme un resumen del inventario.',
  '¿Qué columnas numéricas tienen valores atípicos?',
  'Resume los valores y datos faltantes de la fuente.',
]

const VOICE_SILENCE_MS = 950
const VOICE_MIN_SPEECH_MS = 250
const VOICE_MAX_LEAD_IN_MS = 1000
const VOICE_MAX_SEGMENT_MS = 60_000
const VOICE_THRESHOLD = 0.035

function emptyState(accessToken = '', userId = '') {
  return {
    accessToken, userId, company: getActiveCompanyId(), conversation: crypto.randomUUID(), open: false, messages: [], draft: '', sending: false,
    error: '', position: null, request: null, nextId: 1, useDataContext: true,
    recorder: null, recordingStream: null, recordingTimer: null, recording: false, transcribing: false,
    connectionChecked: false, connectionState: 'Verificando proveedor…',
    voiceMode: false, voiceExpanded: false, voiceMinimized: false, voiceStatus: 'ready', voiceError: '', voicePosition: null,
    voiceLevel: 0, voiceLastUserText: '', voiceLastAssistantText: '', voiceStream: null, voiceRecorder: null,
    voiceHasSpeech: false, voiceLastSpeechAt: 0, voiceSpeechStartedAt: 0,
    voiceRecorderStartedAt: 0, voiceFrame: null, voiceContext: null, voiceAnalyser: null, voiceData: null,
    voiceUtterance: null, voiceSession: 0, voiceTranscription: null, voiceAcquiring: false,
  }
}

let state = emptyState()
let activeHost = null

function clampPosition(left, top, panel) {
  return {
    left: Math.max(8, Math.min(window.innerWidth - panel.offsetWidth - 8, left)),
    top: Math.max(8, Math.min(window.innerHeight - panel.offsetHeight - 8, top)),
  }
}

function stopSpeech() {
  if ('speechSynthesis' in window) window.speechSynthesis.cancel()
  if (state.voiceUtterance) {
    state.voiceUtterance = null
    if (state.voiceMode && state.voiceStatus === 'speaking') {
      state.voiceStatus = 'listening'
      startVoiceRecorder(state)
      renderVoiceState(state)
    }
  }
}

function renderVoiceState(owner) {
  if (state === owner && activeHost) renderArexChat(activeHost, owner.accessToken, owner.userId)
}

function voiceStatusText(status) {
  return ({
    ready: 'AREX está listo',
    requesting: 'Conectando el micrófono…',
    listening: 'Te estoy escuchando…',
    processing: 'Analizando tu solicitud…',
    speaking: 'AREX está respondiendo…',
    error: 'No se pudo continuar',
  })[status] || 'AREX está listo'
}

function updateVoiceLevel(owner) {
  if (state !== owner || !activeHost) return
  for (const selector of ['.arex-voice-orb', '.arex-voice-mini-orb']) {
    const orb = activeHost.querySelector(selector)
    if (!orb) continue
    const mini = orb.classList.contains('arex-voice-mini-orb')
    orb.style.setProperty('--voice-level', String(owner.voiceLevel))
    orb.style.setProperty('--voice-scale', String(1 + owner.voiceLevel * (mini ? 0.1 : 0.075)))
    orb.style.setProperty('--voice-glow', `${mini ? 5 + owner.voiceLevel * 10 : 24 + owner.voiceLevel * 44}px`)
  }
}

function clampVoicePosition(left, top, card) {
  return {
    left: Math.max(12, Math.min(window.innerWidth - card.offsetWidth - 12, left)),
    top: Math.max(12, Math.min(window.innerHeight - card.offsetHeight - 12, top)),
  }
}

function beginVoiceDrag(event, card, handle) {
  if (event.target.closest('button')) return
  const bounds = card.getBoundingClientRect()
  const offsetX = event.clientX - bounds.left
  const offsetY = event.clientY - bounds.top
  handle.setPointerCapture(event.pointerId)
  const move = (pointerEvent) => {
    state.voicePosition = clampVoicePosition(pointerEvent.clientX - offsetX, pointerEvent.clientY - offsetY, card)
    card.style.left = `${state.voicePosition.left}px`
    card.style.top = `${state.voicePosition.top}px`
    card.style.transform = 'none'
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

function discardRecording(owner) {
  window.clearTimeout(owner.recordingTimer)
  if (owner.recorder) {
    owner.recorder.onstop = null
    try { if (owner.recorder.state !== 'inactive') owner.recorder.stop() } catch { /* El dispositivo puede haber detenido la grabación. */ }
  }
  owner.recordingStream?.getTracks().forEach((track) => track.stop())
  owner.recording = false
  owner.recorder = null
  owner.recordingStream = null
  owner.recordingTimer = null
}

function discardVoiceRecording(owner) {
  if (owner.voiceRecorder) {
    owner.voiceRecorder.onstop = null
    owner.voiceRecorder.ondataavailable = null
    try { if (owner.voiceRecorder.state !== 'inactive') owner.voiceRecorder.stop() } catch { /* La grabadora puede haberse detenido por el navegador. */ }
  }
  owner.voiceRecorder = null
  owner.voiceHasSpeech = false
}

function closeVoiceContext(owner) {
  try {
    const closing = owner.voiceContext?.close?.()
    closing?.catch(() => {})
  } catch { /* El contexto puede haberse cerrado al detener el dispositivo. */ }
  owner.voiceContext = null
}

function handleVoiceTrackEnded(owner, stream, session) {
  if (state !== owner || owner.voiceSession !== session || !owner.voiceMode || owner.voiceStream !== stream) return
  discardVoiceRecording(owner)
  owner.voiceUtterance = null
  if ('speechSynthesis' in window) window.speechSynthesis.cancel()
  if (owner.voiceFrame != null) cancelAnimationFrame(owner.voiceFrame)
  owner.voiceFrame = null
  owner.voiceStream = null
  stream.getTracks().forEach((track) => track.stop())
  closeVoiceContext(owner)
  owner.voiceAnalyser = null
  owner.voiceData = null
  owner.voiceStatus = 'error'
  owner.voiceError = 'El micrófono se desconectó. Comprueba el dispositivo e inténtalo de nuevo.'
  renderVoiceState(owner)
}

function speak(text) {
  if (!('speechSynthesis' in window)) {
    state.error = 'La lectura de voz no está disponible en este navegador.'
    if (activeHost) renderArexChat(activeHost, state.accessToken, state.userId)
    return
  }
  stopSpeech()
  const utterance = new SpeechSynthesisUtterance(text)
  utterance.lang = 'es-ES'
  window.speechSynthesis.speak(utterance)
}

function openChat() {
  if (!state.accessToken || !activeHost) return
  state.open = true
  renderArexChat(activeHost, state.accessToken, state.userId)
}

function loadProviderStatus(owner) {
  if (owner.connectionChecked || !owner.accessToken) return
  owner.connectionChecked = true
  void requestApi('/api/v1/arex/configuration', { token: owner.accessToken }).then((configuration) => {
    if (state !== owner) return
    owner.connectionState = configuration.configured
      ? `${configuration.label || "Gemini"} configurado · ${configuration.model}`
      : 'Proveedor sin configurar'
    if (activeHost) renderArexChat(activeHost, owner.accessToken, owner.userId)
  }).catch(() => {
    if (state !== owner) return
    owner.connectionState = 'Proveedor no disponible'
    if (activeHost) renderArexChat(activeHost, owner.accessToken, owner.userId)
  })
}

function getCompanyScopedDataset() {
  const { dataset } = agentScope()
  const companyId = getActiveCompanyId()
  if (dataset?.company_id && dataset.company_id !== companyId) return null
  return dataset
}

window.addEventListener('arex:open-chat', openChat)
window.addEventListener('arex:gemini-config-changed', () => {
  if (!state.userId) return
  state.connectionChecked = false
  state.connectionState = 'Verificando proveedor…'
  if (activeHost) renderArexChat(activeHost, state.accessToken, state.userId)
})
window.addEventListener('resize', () => {
  if (!activeHost) return
  let panelChanged = false
  const panel = activeHost.querySelector('.arex-native-panel')
  if (state.position && panel) {
    state.position = clampPosition(state.position.left, state.position.top, panel)
    panelChanged = true
  }
  const voiceWindow = activeHost.querySelector('.arex-voice-window')
  if (state.voicePosition && voiceWindow) {
    state.voicePosition = clampVoicePosition(state.voicePosition.left, state.voicePosition.top, voiceWindow)
    voiceWindow.style.left = `${state.voicePosition.left}px`
    voiceWindow.style.top = `${state.voicePosition.top}px`
    voiceWindow.style.transform = 'none'
  }
  if (panelChanged) renderArexChat(activeHost, state.accessToken, state.userId)
})

function beginDrag(event, panel, header) {
  if (event.target.closest('button')) return
  const bounds = panel.getBoundingClientRect()
  const offsetX = event.clientX - bounds.left
  const offsetY = event.clientY - bounds.top
  header.setPointerCapture(event.pointerId)
  const move = (pointerEvent) => {
    state.position = clampPosition(pointerEvent.clientX - offsetX, pointerEvent.clientY - offsetY, panel)
    panel.style.left = `${state.position.left}px`
    panel.style.top = `${state.position.top}px`
    panel.style.right = 'auto'
    panel.style.bottom = 'auto'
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

function renderOutput(ui) {
  const card = element('section', 'arex-native-proposal')
  card.style.overflowX = 'auto'
  if (ui.type === 'chart' && Array.isArray(ui.rows)) {
    card.append(element('strong', '', ui.title))
    const rows = ui.rows.slice(0, 24).filter(row => Number.isFinite(row.value))
    const max = Math.max(1, ...rows.map(row => Math.abs(row.value)))
    for (const row of rows) {
      const bar = document.createElement('progress')
      bar.max = max
      bar.value = Math.abs(row.value)
      card.append(element('div', '', row.label + ' · ' + row.value.toLocaleString('es')), bar)
    }
  } else if (ui.type === 'table' && Array.isArray(ui.rows)) {
    const table = document.createElement('table')
    const keys = Object.keys(ui.rows[0] ?? {}).slice(0, 12)
    const header = table.insertRow()
    for (const key of keys) header.append(element('th', '', key))
    for (const row of ui.rows.slice(0, 10)) {
      const line = table.insertRow()
      for (const key of keys) line.insertCell().textContent = String(row[key] ?? '—').slice(0, 150)
    }
    card.append(element('strong', '', ui.total + ' registros · muestra de ' + ui.rows.length), table)
    if (ui.total > ui.rows.length) card.append(button('Ver módulo', 'arex-native-proposal-button', () =>
      requestView({ type: 'navigate', route: ui.source === 'proyectado' ? 'proyectado' : 'datos-lineal' })))
  } else if (['pdf', 'export'].includes(ui.type)) {
    const pdf = ui.type === 'pdf'
    const download = button(pdf ? 'Generar PDF' : 'Exportar Proyectado', 'arex-native-proposal-button', async () => {
      download.disabled = true
      try {
        const { dataset, view } = agentScope()
        if (state.company !== getActiveCompanyId() || (pdf
          ? ui.body?.company_id !== state.company || (ui.body?.topic === 'ajustes'
            ? view.result_id !== ui.body.target || view.result_version !== ui.version
            : dataset?.dataset_id !== ui.body.target || (view.dataset_version ?? dataset?.version ?? 0) !== ui.version)
          : !ui.result_id || view.result_id !== ui.result_id || view.result_version !== ui.version || !['csv', 'xlsx'].includes(ui.format))) {
          throw new Error('La selección cambió. Solicita una descarga nueva.')
        }
        await downloadFile(pdf ? '/api/v1/arex/reports/pdf' : '/api/v1/projected/results/' + encodeURIComponent(ui.result_id) + '/export', {
          token: state.accessToken, body: pdf ? ui.body : { format: ui.format, expected_version: ui.version },
          filename: pdf ? 'reporte.pdf' : 'proyectado.' + ui.format,
        })
      } catch (error) {
        card.append(element('p', 'arex-native-proposal-error', error.message))
      } finally { download.disabled = false }
    })
    card.append(download)
  }
  return card
}

function checkTarget(proposal) {
  const { dataset, view } = agentScope()
  const id = { transfer: dataset?.dataset_id, dashboard: dataset?.dataset_id, data: dataset?.dataset_id, integration: view.integration_id, projected: view.result_id }[proposal.module]
  if (proposal.company_id !== getActiveCompanyId() || !id || id !== proposal.target) {
    throw new Error('Cambió la empresa o la selección. Vuelve al origen para revisar los cambios.')
  }
}

function renderMessage(message) {
  const row = element('article', `arex-native-message arex-native-message--${message.role}`)
  if (message.role === 'assistant') row.append(element('span', 'arex-native-avatar', 'A'))
  const bubble = element('div', 'arex-native-bubble')
  if (message.provider) bubble.append(element('small', '', message.provider))
  if (message.pending && !message.content) {
    bubble.append(element('span', 'arex-native-thinking', 'Arex está respondiendo…'))
  } else {
    const content = element('p', '', message.content)
    content.style.whiteSpace = 'pre-line'
    bubble.append(content)
  }
  if (message.role === 'assistant' && message.content && !message.pending) {
    bubble.append(button('◖', 'arex-native-speak', () => speak(message.content), { ariaLabel: 'Leer respuesta en voz alta' }))
  }
  if (message.role === 'assistant' && message.action) bubble.append(renderProposal(message.action, message.id))
  for (const ui of message.outputs ?? []) bubble.append(renderOutput(ui))
  row.append(bubble)
  return row
}

function renderProposal(proposal, messageId) {
  const card = element('section', 'arex-native-proposal')
  card.append(element('strong', '', proposal.summary || 'Arex propone cambios en Proyectado.'))
  const operations = element('ul', 'arex-native-proposal-operations')
  for (const operation of proposal.operations ?? []) {
    const { op, affected_rows, ...parameters } = operation
    const description = op + ' · ' + JSON.stringify(parameters)
    operations.append(element('li', '', description + (affected_rows == null ? '' : ' · ' + affected_rows + ' filas')))
  }
  if (proposal.impact != null) card.append(element('p', '', 'Variación de inversión · ' + proposal.impact.toLocaleString('es')))
  for (const warning of proposal.warnings ?? []) card.append(element('p', '', warning))
  card.append(operations)
  for (const [label, rows] of [['Prioridades por cobertura', proposal.priority], ['Pronóstico', proposal.forecast]]) {
    if (!Array.isArray(rows) || !rows.length) continue
    const details = document.createElement('details')
    details.append(element('summary', '', label), renderOutput({ type: 'table', rows, total: rows.length }))
    card.append(details)
  }
  if (proposal.before_sample?.length || proposal.after_sample?.length) {
    const details = document.createElement('details')
    details.append(element('summary', '', 'Ver muestra antes y después'))
    const sample = element('pre', 'arex-native-proposal-sample')
    sample.textContent = JSON.stringify({ antes: proposal.before_sample, después: proposal.after_sample }, null, 2)
    details.append(sample)
    card.append(details)
  }
  if (proposal.error) card.append(element('p', 'arex-native-proposal-error', proposal.error))
  if (proposal.status === 'applied') {
    card.append(element('p', 'arex-native-proposal-status', 'Cambios aplicados · versión ' + proposal.version))
    if (proposal.undo_available) {
      card.append(button('Deshacer cambios', 'arex-native-proposal-button arex-native-proposal-button--outline', () => {
        void undoProjectedAction(proposal, messageId)
      }))
    }
  } else if (proposal.status === 'undone') {
    card.append(element('p', 'arex-native-proposal-status', 'Se deshicieron los cambios.'))
  } else if (proposal.status === 'undoing') {
    card.append(element('p', 'arex-native-proposal-status', 'Deshaciendo cambios…'))
  } else if (proposal.status === 'discarded') {
    card.append(element('p', 'arex-native-proposal-status', 'Propuesta descartada.'))
  } else {
    const actions = element('div', 'arex-native-proposal-actions')
    actions.append(button(proposal.status === 'applying' ? 'Aplicando…' : 'Confirmar cambios', 'arex-native-proposal-button', () => {
      void applyProposal(proposal, messageId)
    }, { disabled: proposal.status === 'applying' }))
    actions.append(button('Descartar', 'arex-native-proposal-button arex-native-proposal-button--outline', () => {
      void discardProposal(proposal, messageId)
    }, { disabled: proposal.status === 'applying' }))
    card.append(actions)
  }
  return card
}

function updateProposal(messageId, changes, owner = state) {
  owner.messages = owner.messages.map((message) => message.id === messageId && message.action
    ? { ...message, action: { ...message.action, ...changes } }
    : message)
  if (state === owner && activeHost) renderArexChat(activeHost, owner.accessToken, owner.userId)
}

async function applyProposal(proposal, messageId) {
  const owner = state
  if (proposal.status === 'applying' || proposal.status === 'applied') return
  emit('action-started', proposal.proposal_id)
  updateProposal(messageId, { status: 'applying', error: '' }, owner)
  try {
    checkTarget(proposal)
    const result = await requestApi(`/api/v1/arex/actions/${encodeURIComponent(proposal.proposal_id)}/apply`, {
      method: 'POST', token: owner.accessToken,
      body: { company_id: getActiveCompanyId() },
    })
    if (state !== owner) return
    updateProposal(messageId, {
      status: 'applied', result_id: result.result_id, version: result.version, undo_available: result.undo_available,
    }, owner)
    if (owner.company === getActiveCompanyId()) updateViews(result)
  } catch (error) {
    emit('action-failed', proposal.proposal_id)
    if (state !== owner) return
    updateProposal(messageId, {
      status: 'pending', error: error instanceof Error ? error.message : 'No se pudo aplicar la propuesta.',
    }, owner)
  }
}

async function discardProposal(proposal, messageId) {
  const owner = state
  if (proposal.status === 'applying') return
  try {
    const query = proposal.company_id ? '?company_id=' + encodeURIComponent(proposal.company_id) : ''
    const response = await requestApi('/api/v1/arex/actions/' + encodeURIComponent(proposal.proposal_id) + query, {
      method: 'DELETE', token: owner.accessToken,
    })
    if (!response.cancelled) throw new Error('Propuesta caducada o ya procesada.')
    if (state === owner) updateProposal(messageId, { status: 'discarded' }, owner)
  } catch (error) {
    if (state === owner) updateProposal(messageId, {
      error: error instanceof Error ? error.message : 'No se pudo descartar la propuesta.',
    }, owner)
  }
}

async function undoProjectedAction(proposal, messageId) {
  const owner = state
  updateProposal(messageId, { status: 'undoing', error: '' }, owner)
  try {
    checkTarget(proposal)
    const data = proposal.module === 'data'
    const result = await requestApi(data ? '/api/v1/arex/data/undo' : '/api/v1/arex/projected/undo', {
      method: 'POST', token: owner.accessToken,
      body: {
        company_id: getActiveCompanyId(),
        [data ? 'dataset_id' : 'result_id']: proposal.target,
        version: proposal.version,
        ...(!data && { selected: true }),
      },
    })
    if (state !== owner) return
    updateProposal(messageId, { status: 'undone', undo_available: false }, owner)
    if (owner.company === getActiveCompanyId()) updateViews(result)
  } catch (error) {
    if (state !== owner) return
    updateProposal(messageId, {
      status: 'applied', error: error instanceof Error ? error.message : 'No se pudo deshacer el cambio.',
    }, owner)
  }
}

function sendMessage(event, suggested) {
  event?.preventDefault()
  const current = state
  const content = String(suggested ?? current.draft).trim()
  if (!content || current.sending) return
  if (!current.accessToken) {
    current.error = 'La sesión web no está disponible. Vuelve a iniciar sesión.'
    if (activeHost) renderArexChat(activeHost, current.accessToken, current.userId)
    return
  }

  stopSpeech()
  if (current.voiceMode) {
    discardVoiceRecording(current)
    current.voiceStatus = 'processing'
  }
  const { dataset, view } = agentScope()
  const scope = current.useDataContext ? { dataset_id: dataset?.dataset_id, dataset_version: dataset?.version,
    mapping: dataset?.mapping ?? {}, ...view } : {}
  const scopeKey = JSON.stringify([getActiveCompanyId(), scope.dataset_id, scope.dataset_version, scope.result_id,
    scope.result_version, scope.integration_id, scope.connection_id, current.useDataContext])
  if (scopeKey !== current.scopeKey) {
    current.scopeKey = scopeKey
    current.historyStart = current.messages.length
    current.conversation = crypto.randomUUID()
  }
  const history = current.messages.slice(current.historyStart).filter((item) => !item.failed && !item.pending && item.content.trim()).slice(-8).map(({ role, content: text }) => ({ role, content: text.slice(0, 4000) }))
  const userMessage = { id: current.nextId++, role: 'user', content }
  const assistantMessage = { id: current.nextId++, role: 'assistant', content: '', pending: true }
  const assistantId = assistantMessage.id
  const controller = new AbortController()
  current.request = controller
  current.messages = [...current.messages, userMessage, assistantMessage]
  current.draft = ''
  current.error = ''
  current.sending = true
  renderArexChat(activeHost, current.accessToken, current.userId)

  void streamEvents('/api/v1/arex/chat/stream', {
    token: current.accessToken,
    signal: controller.signal,
    body: {
      message: content,
      history,
      ...scope, conversation_id: current.conversation, data_enabled: current.useDataContext,
      company_id: getActiveCompanyId(),
      section: currentRoute(),
    },
    onEvent: ({ data }) => {
      if (state !== current || controller.signal.aborted || !data || typeof data !== 'object') return
      if (current.company !== getActiveCompanyId()) return
      if (data.provider) {
        current.messages = current.messages.map(item => item.id === assistantId
          ? { ...item, provider: data.provider + (data.fallback ? ' · respaldo' : '') } : item)
      }
      if (data.ui) {
        if (['navigate', 'forecast', 'projection'].includes(data.ui.type)) {
          if (!requestView(data.ui)) current.error = 'No se pudo abrir la vista con la fuente seleccionada.'
        } else if (['chart', 'table', 'pdf', 'export'].includes(data.ui.type)) {
          current.messages = current.messages.map(item => item.id === assistantId
            ? { ...item, outputs: [...(item.outputs ?? []), data.ui] } : item)
        }
      }
      if (typeof data.text === 'string') {
        current.messages = current.messages.map((item) => item.id === assistantId ? { ...item, content: item.content + data.text } : item)
        renderArexChat(activeHost, current.accessToken, current.userId)
      }
      if (data.action && typeof data.action === 'object') {
        emit('action-proposed', data.action.proposal_id)
        current.messages = current.messages.map((item) => item.id === assistantId ? { ...item, action: data.action } : item)
        renderArexChat(activeHost, current.accessToken, current.userId)
      }
    },
  }).then(() => {
    if (state !== current) return
    current.messages = current.messages.map((item) => item.id === assistantId ? { ...item, pending: false } : item)
  }).catch((error) => {
    if (state !== current || controller.signal.aborted) return
    const detail = error instanceof Error ? error.message : 'No se pudo completar la respuesta de Arex.'
    current.messages = current.messages.map((item) => item.id === assistantId
      ? { ...item, content: [item.content, detail].filter(Boolean).join('\n'), failed: true, pending: false }
      : item)
  }).finally(() => {
    if (state !== current || current.request !== controller) return
    current.request = null
    current.sending = false
    if (current.voiceMode && !controller.signal.aborted) {
      const answer = current.messages.find((item) => item.id === assistantId)
      current.voiceLastAssistantText = answer?.content ?? ''
      if (answer?.content && !answer.failed) speakVoiceResponse(current, answer.content)
      else {
        current.voiceStatus = 'listening'
        startVoiceRecorder(current)
        renderVoiceState(current)
      }
    } else renderArexChat(activeHost, current.accessToken, current.userId)
  })
}

async function startVoiceExperience(host = activeHost) {
  const owner = state
  owner.open = true
  owner.voiceExpanded = true
  owner.voiceMinimized = false
  owner.voiceError = ''
  if (!owner.accessToken) {
    owner.voiceStatus = 'error'
    owner.voiceError = 'Inicia sesión para conversar por voz con Arex.'
    renderVoiceState(owner)
    return
  }
  if (owner.voiceAcquiring) return
  if (!owner.voiceMode) {
    owner.voiceMode = true
    owner.voiceSession += 1
    owner.voiceStatus = 'requesting'
    owner.voicePosition = null
  }
  if (!owner.voiceStream) owner.voiceStatus = 'requesting'
  renderVoiceState(owner)

  if (owner.voiceStream) {
    owner.voiceStatus = 'listening'
    startVoiceRecorder(owner)
    renderVoiceState(owner)
    return
  }
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
    owner.voiceStatus = 'error'
    owner.voiceError = 'Este navegador no permite grabar audio. Puedes continuar escribiendo en el ChatBox.'
    renderVoiceState(owner)
    return
  }

  let acquiredStream = null
  let acquiredContext = null
  owner.voiceAcquiring = true
  try {
    acquiredStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    })
    if (state !== owner || !owner.voiceMode) {
      acquiredStream.getTracks().forEach((track) => track.stop())
      return
    }
    const AudioContext = window.AudioContext || window.webkitAudioContext
    if (!AudioContext) throw new Error('El análisis de audio no está disponible en este navegador.')
    acquiredContext = new AudioContext()
    const source = acquiredContext.createMediaStreamSource(acquiredStream)
    const analyser = acquiredContext.createAnalyser()
    analyser.fftSize = 1024
    source.connect(analyser)
    owner.voiceStream = acquiredStream
    owner.voiceContext = acquiredContext
    owner.voiceAnalyser = analyser
    owner.voiceData = new Float32Array(analyser.fftSize)
    const session = owner.voiceSession
    for (const track of acquiredStream.getAudioTracks?.() ?? []) {
      track.addEventListener('ended', () => handleVoiceTrackEnded(owner, acquiredStream, session), { once: true })
    }
    await acquiredContext.resume?.()
    if (state !== owner || !owner.voiceMode) return
    owner.voiceStatus = 'listening'
    startVoiceRecorder(owner)
    owner.voiceFrame = requestAnimationFrame(() => sampleVoice(owner))
    renderVoiceState(owner)
  } catch (error) {
    acquiredStream?.getTracks().forEach((track) => track.stop())
    try { await acquiredContext?.close?.() } catch { /* El contexto puede no haberse iniciado. */ }
    if (state !== owner || !owner.voiceMode) return
    owner.voiceStream = null
    owner.voiceContext = null
    owner.voiceAnalyser = null
    owner.voiceData = null
    owner.voiceStatus = 'error'
    owner.voiceError = error instanceof Error && error.name === 'NotAllowedError'
      ? 'El permiso del micrófono fue denegado. Permite el acceso en el navegador e inténtalo de nuevo.'
      : error instanceof Error && error.message
        ? error.message
        : 'No se pudo acceder al micrófono. Comprueba el dispositivo y los permisos del navegador.'
    renderVoiceState(owner)
  } finally {
    owner.voiceAcquiring = false
  }
}

function startVoiceRecorder(owner) {
  if (state !== owner || !owner.voiceMode || !owner.voiceStream || owner.voiceRecorder
    || !['listening', 'speaking'].includes(owner.voiceStatus)) return
  if (!window.MediaRecorder) {
    owner.voiceStatus = 'error'
    owner.voiceError = 'La grabación no está disponible en este navegador.'
    renderVoiceState(owner)
    return
  }
  try {
    const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4']
    const mimeType = candidates.find((type) => window.MediaRecorder.isTypeSupported?.(type))
    const recorder = mimeType ? new MediaRecorder(owner.voiceStream, { mimeType }) : new MediaRecorder(owner.voiceStream)
    const session = owner.voiceSession
    owner.voiceRecorder = recorder
    const chunks = []
    owner.voiceHasSpeech = false
    owner.voiceSpeechStartedAt = 0
    owner.voiceLastSpeechAt = 0
    owner.voiceRecorderStartedAt = performance.now()
    recorder.ondataavailable = (event) => {
      if (state !== owner || owner.voiceSession !== session || !event.data?.size) return
      chunks.push(event.data)
    }
    recorder.onerror = () => {
      if (state !== owner || owner.voiceSession !== session || owner.voiceRecorder !== recorder) return
      discardVoiceRecording(owner)
      owner.voiceStatus = 'error'
      owner.voiceError = 'Se interrumpió la grabación. Comprueba el micrófono e inténtalo de nuevo.'
      renderVoiceState(owner)
    }
    recorder.onstop = () => {
      if (state !== owner || owner.voiceSession !== session || owner.voiceRecorder !== recorder) return
      const hadSpeech = owner.voiceHasSpeech
      const speechDuration = owner.voiceLastSpeechAt - owner.voiceSpeechStartedAt
      const blob = new Blob(chunks, { type: recorder.mimeType || 'audio/webm' })
      owner.voiceRecorder = null
      owner.voiceHasSpeech = false
      if (hadSpeech && speechDuration >= VOICE_MIN_SPEECH_MS && blob.size) {
        void transcribeVoiceSegment(owner, blob, session)
      } else if (owner.voiceMode && ['listening', 'speaking'].includes(owner.voiceStatus)) {
        startVoiceRecorder(owner)
      }
    }
    recorder.start()
  } catch {
    owner.voiceStatus = 'error'
    owner.voiceError = 'No se pudo iniciar la grabación. Comprueba el micrófono e inténtalo de nuevo.'
    renderVoiceState(owner)
  }
}

function finishVoiceRecording(owner) {
  const recorder = owner.voiceRecorder
  if (!recorder || recorder.state === 'inactive') return
  try { recorder.stop() } catch {
    owner.voiceStatus = 'error'
    owner.voiceError = 'No se pudo finalizar la grabación. Inténtalo de nuevo.'
    renderVoiceState(owner)
  }
}

function sampleVoice(owner) {
  if (state !== owner || !owner.voiceMode || !owner.voiceAnalyser || !owner.voiceData) return
  const now = performance.now()
  owner.voiceAnalyser.getFloatTimeDomainData(owner.voiceData)
  let power = 0
  for (const sample of owner.voiceData) power += sample * sample
  const rms = Math.sqrt(power / owner.voiceData.length)
  owner.voiceLevel = Math.min(1, rms * 14)
  updateVoiceLevel(owner)

  if (['listening', 'speaking'].includes(owner.voiceStatus)) {
    if (rms >= VOICE_THRESHOLD) {
      if (owner.voiceStatus === 'speaking') {
        owner.voiceUtterance = null
        if ('speechSynthesis' in window) window.speechSynthesis.cancel()
        owner.voiceStatus = 'listening'
        owner.voiceError = ''
        renderVoiceState(owner)
      }
      if (!owner.voiceHasSpeech) {
        owner.voiceHasSpeech = true
        owner.voiceSpeechStartedAt = now
      }
      owner.voiceLastSpeechAt = now
    } else if (owner.voiceHasSpeech && now - owner.voiceLastSpeechAt >= VOICE_SILENCE_MS) {
      finishVoiceRecording(owner)
    }
    // Renovar la grabación en silencio evita recortar la cabecera del audio.
    if (owner.voiceRecorder && !owner.voiceHasSpeech && now - owner.voiceRecorderStartedAt >= VOICE_MAX_LEAD_IN_MS) {
      discardVoiceRecording(owner)
      startVoiceRecorder(owner)
    } else if (owner.voiceRecorder && now - owner.voiceRecorderStartedAt >= VOICE_MAX_SEGMENT_MS) {
      finishVoiceRecording(owner)
    }
  }
  owner.voiceFrame = requestAnimationFrame(() => sampleVoice(owner))
}

async function transcribeVoiceSegment(owner, blob, session) {
  if (state !== owner || !owner.voiceMode || owner.voiceSession !== session || owner.voiceTranscription) return
  if (blob.size > 8 * 1024 * 1024) {
    owner.voiceStatus = 'error'
    owner.voiceError = 'La grabación supera el límite de 8 MB. Habla durante menos tiempo e inténtalo de nuevo.'
    renderVoiceState(owner)
    return
  }
  owner.voiceStatus = 'processing'
  owner.voiceError = ''
  renderVoiceState(owner)
  const controller = new AbortController()
  owner.voiceTranscription = controller
  try {
    const form = new FormData()
    form.append('audio', blob, 'arex-conversacion.webm')
    const result = await requestApi('/api/v1/arex/voice/transcribe', {
      method: 'POST', token: owner.accessToken, body: form, signal: controller.signal,
    })
    if (state !== owner || !owner.voiceMode || owner.voiceSession !== session || controller.signal.aborted) return
    const transcript = String(result?.transcript ?? '').trim()
    if (!transcript) throw new Error('No te escuché bien. Repite tu solicitud cuando AREX vuelva a escuchar.')
    owner.voiceLastUserText = transcript
    owner.voiceStatus = 'processing'
    owner.draft = transcript
    sendMessage()
  } catch (error) {
    if (state !== owner || controller.signal.aborted) return
    owner.voiceStatus = 'error'
    owner.voiceError = error instanceof Error ? error.message : 'No se pudo transcribir el audio.'
    renderVoiceState(owner)
  } finally {
    if (owner.voiceTranscription === controller) owner.voiceTranscription = null
  }
}

function speakVoiceResponse(owner, text) {
  if (state !== owner || !owner.voiceMode) return
  if (!('speechSynthesis' in window) || typeof SpeechSynthesisUtterance === 'undefined') {
    owner.voiceStatus = 'error'
    owner.voiceError = 'La lectura de voz no está disponible en este navegador.'
    startVoiceRecorder(owner)
    renderVoiceState(owner)
    return
  }
  if (!text.trim()) {
    owner.voiceStatus = 'listening'
    startVoiceRecorder(owner)
    renderVoiceState(owner)
    return
  }
  if (window.speechSynthesis.speaking || window.speechSynthesis.pending) window.speechSynthesis.cancel()
  const utterance = new SpeechSynthesisUtterance(text)
  utterance.lang = 'es-ES'
  owner.voiceUtterance = utterance
  owner.voiceLastAssistantText = text
  owner.voiceStatus = 'speaking'
  owner.voiceError = ''
  startVoiceRecorder(owner)
  utterance.onstart = () => {
    if (state !== owner || owner.voiceUtterance !== utterance) return
    owner.voiceStatus = 'speaking'
    renderVoiceState(owner)
  }
  utterance.onboundary = () => {
    if (state === owner && owner.voiceUtterance === utterance) {
      owner.voiceLevel = Math.max(owner.voiceLevel, 0.32)
      updateVoiceLevel(owner)
    }
  }
  const finish = () => {
    if (state !== owner || owner.voiceUtterance !== utterance) return
    owner.voiceUtterance = null
    owner.voiceLevel = 0
    owner.voiceStatus = 'listening'
    startVoiceRecorder(owner)
    renderVoiceState(owner)
  }
  utterance.onend = finish
  utterance.onerror = finish
  window.speechSynthesis.speak(utterance)
  renderVoiceState(owner)
}

function retryVoiceListening(owner = state) {
  if (state !== owner || !owner.voiceMode) return
  owner.voiceError = ''
  if (!owner.voiceStream) {
    void startVoiceExperience(activeHost)
    return
  }
  owner.voiceStatus = 'listening'
  startVoiceRecorder(owner)
  renderVoiceState(owner)
}

function stopVoiceConversation(owner = state, render = true) {
  owner.voiceSession += 1
  owner.voiceTranscription?.abort()
  owner.voiceTranscription = null
  owner.voiceUtterance = null
  if ('speechSynthesis' in window) window.speechSynthesis.cancel()
  if (owner.voiceFrame != null) cancelAnimationFrame(owner.voiceFrame)
  owner.voiceFrame = null
  if (owner.voiceRecorder) {
    owner.voiceRecorder.onstop = null
    try { if (owner.voiceRecorder.state !== 'inactive') owner.voiceRecorder.stop() } catch { /* La grabadora puede haberse detenido por el navegador. */ }
  }
  owner.voiceRecorder = null
  owner.voiceStream?.getTracks().forEach((track) => track.stop())
  owner.voiceStream = null
  closeVoiceContext(owner)
  owner.voiceAnalyser = null
  owner.voiceData = null
  owner.voiceMode = false
  owner.voiceExpanded = false
  owner.voiceMinimized = false
  owner.voiceStatus = 'ready'
  owner.voiceError = ''
  owner.voiceLevel = 0
  if (render && state === owner && activeHost) renderArexChat(activeHost, owner.accessToken, owner.userId)
}

function returnToChatBox(owner = state) {
  owner.open = true
  owner.voiceExpanded = false
  owner.voiceMinimized = false
  renderVoiceState(owner)
}

function minimizeVoiceExperience(owner = state) {
  owner.voiceExpanded = false
  owner.voiceMinimized = true
  renderVoiceState(owner)
}

function restoreVoiceExperience(owner = state) {
  owner.voiceExpanded = true
  owner.voiceMinimized = false
  renderVoiceState(owner)
}

function renderVoiceOrb(status, className, level) {
  const orb = element('div', `${className} arex-voice-orb--${status}`)
  orb.setAttribute('aria-hidden', 'true')
  orb.dataset.state = status
  orb.style.setProperty('--voice-level', String(level))
  for (const layer of ['arex-voice-orb-core', 'arex-voice-orb-glint', 'arex-voice-orb-wave']) {
    orb.append(element('span', layer))
  }
  return orb
}

function renderVoiceExperience() {
  const overlay = element('section', 'arex-voice-experience')
  overlay.setAttribute('role', 'region')
  overlay.setAttribute('aria-label', 'Experiencia de voz de Arex')
  const card = element('div', 'arex-voice-window')
  card.dataset.state = state.voiceStatus
  if (state.voicePosition) {
    card.style.left = `${state.voicePosition.left}px`
    card.style.top = `${state.voicePosition.top}px`
    card.style.transform = 'none'
  }

  const header = element('header', 'arex-voice-header')
  header.addEventListener('pointerdown', (event) => beginVoiceDrag(event, card, header))
  const brand = element('div', 'arex-voice-brand')
  brand.append(element('span', 'arex-voice-brand-mark', 'A'), element('div'))
  brand.lastChild.append(element('strong', '', 'AREX'), element('small', '', 'Asistente de voz'))
  const controls = element('div', 'arex-voice-window-controls')
  controls.append(button('−', 'arex-voice-window-control', () => minimizeVoiceExperience(), { ariaLabel: 'Minimizar experiencia de voz' }))
  controls.append(button('↩', 'arex-voice-window-control', () => returnToChatBox(), { ariaLabel: 'Volver al ChatBox' }))
  header.append(brand, controls)

  const stage = element('div', 'arex-voice-stage')
  stage.dataset.state = state.voiceStatus
  stage.append(renderVoiceOrb(state.voiceStatus, 'arex-voice-orb', state.voiceLevel))
  const stateLabel = element('p', 'arex-voice-status', voiceStatusText(state.voiceStatus))
  stateLabel.setAttribute('role', 'status')
  stateLabel.setAttribute('aria-live', 'polite')
  stage.append(stateLabel)
  stage.append(element('p', 'arex-voice-hint', state.voiceStatus === 'listening'
    ? '¿Qué necesitas ahora?'
    : state.voiceStatus === 'error' ? 'Revisa el micrófono o vuelve al ChatBox.' : 'La conversación conserva el contexto del chat.'))

  const information = element('div', 'arex-voice-information')
  const userText = state.voiceLastUserText || 'Tu última pregunta aparecerá aquí.'
  const assistantText = state.voiceLastAssistantText || 'La respuesta de AREX aparecerá aquí.'
  information.append(
    element('div', 'arex-voice-transcript', `TÚ · ${userText.slice(0, 220)}`),
    element('div', 'arex-voice-response', `AREX · ${assistantText.slice(0, 260)}`),
  )
  const indicators = element('div', 'arex-voice-indicators')
  const micIndicator = element('span', 'arex-voice-indicator', state.voiceStream ? 'Micrófono activo' : 'Micrófono inactivo')
  micIndicator.dataset.active = state.voiceStream ? 'true' : 'false'
  const speakerIndicator = element('span', 'arex-voice-indicator', state.voiceStatus === 'speaking' ? 'Voz en reproducción' : 'Voz en espera')
  speakerIndicator.dataset.active = state.voiceStatus === 'speaking' ? 'true' : 'false'
  indicators.append(micIndicator, speakerIndicator)

  if (state.voiceError) {
    const error = element('p', 'arex-voice-error', state.voiceError)
    error.setAttribute('role', 'alert')
    information.append(error)
  }

  const actions = element('div', 'arex-voice-actions')
  if (state.voiceStatus === 'error') {
    actions.append(button('Reintentar escucha', 'arex-voice-retry', () => retryVoiceListening(), { ariaLabel: 'Reintentar escucha' }))
  }
  actions.append(button('Finalizar voz', 'arex-voice-end', () => stopVoiceConversation(), { ariaLabel: 'Finalizar conversación de voz' }))
  card.append(header, stage, information, indicators, actions)
  overlay.append(card)
  return overlay
}

function renderVoiceMini(root) {
  const mini = element('aside', 'arex-voice-mini')
  const restore = button('', 'arex-voice-mini-restore', () => restoreVoiceExperience(), { ariaLabel: 'Restaurar experiencia de voz' })
  restore.append(renderVoiceOrb(state.voiceStatus, 'arex-voice-mini-orb', state.voiceLevel))
  restore.append(element('span', '', 'AREX'))
  const finish = button('×', 'arex-voice-mini-end', () => stopVoiceConversation(), { ariaLabel: 'Finalizar conversación de voz' })
  mini.append(restore, finish)
  root.append(mini)
}

async function toggleVoice(host) {
  stopSpeech()
  if (state.sending) {
    state.request?.abort()
    state.request = null
    state.messages = state.messages.filter(item => !item.pending || item.action).map(item => ({ ...item, pending: false }))
    state.sending = false
  }
  const currentState = state
  if (state.recording) {
    state.recorder?.stop()
    return
  }
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
    state.error = 'La grabación no está disponible en este navegador. Puedes continuar escribiendo.'
    renderArexChat(host, state.accessToken, state.userId)
    return
  }
  if (!state.accessToken) {
    state.error = 'Inicia sesión para transcribir una pregunta.'
    renderArexChat(host, state.accessToken, state.userId)
    return
  }
  let acquiredStream = null
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    acquiredStream = stream
    if (state !== currentState) { stream.getTracks().forEach((track) => track.stop()); return }
    const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4']
    const mimeType = candidates.find((type) => MediaRecorder.isTypeSupported(type))
    const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream)
    const chunks = []
    state.recording = true
    state.recordingStream = stream
    state.recorder = recorder
    state.error = ''
    recorder.ondataavailable = (event) => { if (event.data?.size) chunks.push(event.data) }
    recorder.onstop = async () => {
      const current = state
      current.recording = false
      current.transcribing = true
      window.clearTimeout(current.recordingTimer)
      current.recordingTimer = null
      current.recordingStream?.getTracks().forEach((track) => track.stop())
      current.recordingStream = null
      current.recorder = null
      if (activeHost) renderArexChat(activeHost, current.accessToken, current.userId)
      try {
        const blob = new Blob(chunks, { type: recorder.mimeType || 'audio/webm' })
        if (blob.size > 8 * 1024 * 1024) throw new Error('La grabación supera el límite de 8 MB. Graba una pregunta más corta.')
        const form = new FormData()
        form.append('audio', blob, 'arex-pregunta.webm')
        const result = await requestApi('/api/v1/arex/voice/transcribe', {
          method: 'POST', token: current.accessToken, body: form,
        })
        if (state !== current) return
        const transcript = String(result?.transcript ?? '').trim()
        if (!transcript) throw new Error('AREX no recibió una transcripción. Inténtalo de nuevo.')
        current.transcribing = false
        current.draft = transcript
        renderArexChat(activeHost, current.accessToken, current.userId)
        requestAnimationFrame(() => {
          const input = activeHost?.querySelector('.arex-native-entry textarea')
          input?.focus()
          input?.setSelectionRange(input.value.length, input.value.length)
        })
      } catch (error) {
        if (state !== current) return
        current.transcribing = false
        current.error = error instanceof Error ? error.message : 'No se pudo transcribir la grabación.'
        renderArexChat(activeHost, current.accessToken, current.userId)
      }
    }
    recorder.start(1000)
    state.recordingTimer = window.setTimeout(() => {
      if (state.recording) state.recorder?.stop()
    }, 60_000)
    renderArexChat(host, state.accessToken, state.userId)
  } catch {
    acquiredStream?.getTracks().forEach((track) => track.stop())
    state.recording = false
    state.error = 'No se pudo acceder al micrófono. Revisa el permiso del navegador e inténtalo de nuevo.'
    renderArexChat(host, state.accessToken, state.userId)
  }
}

export function renderArexChat(host, accessToken, userId) {
  activeHost = host
  if (state.company !== getActiveCompanyId() || (state.userId && state.userId !== userId)) {
    rememberProjection(null)
    state.request?.abort()
    stopVoiceConversation(state, false)
    stopSpeech()
    discardRecording(state)
    state = emptyState(accessToken, userId)
  } else {
    state.accessToken = accessToken
    state.userId = userId
  }
  loadProviderStatus(state)
  const root = element('div', 'arex-native-root')
  if (state.open) {
    const panel = element('section', 'arex-native-panel')
    panel.setAttribute('aria-label', 'Chat con Arex')
    panel.setAttribute('aria-modal', 'false')
    if (state.position) {
      panel.style.left = `${state.position.left}px`
      panel.style.top = `${state.position.top}px`
      panel.style.right = 'auto'
      panel.style.bottom = 'auto'
    }
    const header = element('header', 'arex-native-header')
    header.addEventListener('pointerdown', (event) => beginDrag(event, panel, header))
    const brand = element('div', 'arex-native-brand')
    brand.append(element('span', 'arex-native-brand-mark', 'A'), element('div'))
    const connection = element('small', '', state.connectionState)
    connection.dataset.status = state.connectionState.includes(' configurado ·') ? 'configured' : 'disconnected'
    brand.lastChild.append(element('strong', '', 'Arex IA'), connection)
    const controls = element('div', 'arex-native-controls')
    controls.append(button('■', 'arex-native-control', stopSpeech, { ariaLabel: 'Detener lectura de voz' }))
    controls.append(button('⌫', 'arex-native-control', () => {
      if (state.sending) return
      state.scopeKey = null
      state.messages = []
      state.error = ''
      renderArexChat(host, state.accessToken, state.userId)
    }, { disabled: state.sending, ariaLabel: 'Limpiar conversación' }))
    controls.append(button('⌄', 'arex-native-control', () => {
      state.open = false
      renderArexChat(host, state.accessToken, state.userId)
    }, { ariaLabel: 'Minimizar chat' }))
    controls.append(button('×', 'arex-native-control', () => {
      state.open = false
      renderArexChat(host, state.accessToken, state.userId)
    }, { ariaLabel: 'Cerrar chat' }))
    header.append(brand, controls)

    const activeDataset = getCompanyScopedDataset()
    const scope = element('div', 'arex-native-scope')
    const scopeLabel = element('label', '', 'Contexto de análisis')
    const scopeSelect = document.createElement('select')
    scopeSelect.setAttribute('aria-label', 'Contexto de análisis de Arex')
    const generalOption = document.createElement('option')
    generalOption.value = 'none'
    generalOption.textContent = 'Conversación general'
    scopeSelect.append(generalOption)
    const { view } = agentScope()
    const hasContext = activeDataset || view.integration_id || view.connection_id || view.result_id
    if (hasContext) {
      const sourceOption = document.createElement('option')
      sourceOption.value = 'active'
      sourceOption.textContent = !activeDataset ? 'Contexto del módulo' : `${activeDataset.filename} · ${activeDataset.rows.toLocaleString()} filas`
      scopeSelect.append(sourceOption)
    }
    scopeSelect.value = state.useDataContext && hasContext ? 'active' : 'none'
    scopeSelect.disabled = state.sending
    scopeSelect.addEventListener('change', () => {
      state.scopeKey = null
      state.useDataContext = scopeSelect.value === 'active'
      renderArexChat(host, state.accessToken, state.userId)
    })
    scopeLabel.append(scopeSelect)
    scope.append(scopeLabel, element('span', '', state.recording
      ? 'Grabando… el audio se transcribe al detener la grabación.'
      : state.transcribing
        ? 'Transcribiendo audio…'
        : activeDataset
          ? 'Las estadísticas se calculan en el backend sobre todos los registros.'
          : 'Carga una fuente desde Datos lineal para habilitar análisis de datos.'))
    const messages = element('div', 'arex-native-messages')
    messages.setAttribute('aria-live', 'polite')
    if (!state.messages.length) {
      const welcome = element('div', 'arex-native-welcome')
      const hour = new Date().getHours()
      const greeting = hour < 12 ? 'Buenos días' : hour < 19 ? 'Buenas tardes' : 'Buenas noches'
      const introduction = activeDataset
        ? `Soy Arex, especialista en compras e inventario. Tengo disponible ${activeDataset.filename} con ${activeDataset.rows.toLocaleString()} registros y puedo resumir sus estadísticas completas.`
        : 'Soy Arex, especialista en compras, abastecimiento, inventarios y estadística avanzada. Carga datos para que pueda fundamentar el análisis en tu sesión.'
      welcome.append(element('span', 'arex-native-welcome-mark', 'A'), element('h2', '', `${greeting}, soy Arex`), element('p', '', introduction))
      const examples = element('div', 'arex-native-suggestions')
      for (const suggestion of suggestions) examples.append(button(suggestion, 'arex-native-suggestion', () => sendMessage(undefined, suggestion), { disabled: state.sending }))
      welcome.append(examples)
      messages.append(welcome)
    }
    for (const message of state.messages) messages.append(renderMessage(message))
    const voiceBanner = state.voiceMode && !state.voiceExpanded && !state.voiceMinimized
      ? element('div', 'arex-native-voice-banner') : null
    if (voiceBanner) {
      voiceBanner.append(element('span', 'arex-native-voice-banner-status', `Conversación de voz activa · ${voiceStatusText(state.voiceStatus)}`))
      voiceBanner.append(button('Mostrar voz', 'arex-native-voice-banner-button', () => restoreVoiceExperience(), { ariaLabel: 'Mostrar experiencia de voz' }))
      voiceBanner.append(button('Finalizar', 'arex-native-voice-banner-end', () => stopVoiceConversation(), { ariaLabel: 'Finalizar conversación de voz' }))
    }
    const voiceLaunch = button(state.voiceMode ? '◉ Abrir experiencia de voz' : '🎙 Escuchar conversación', 'arex-native-voice-launch', () => {
      if (state.voiceMode) restoreVoiceExperience()
      else void startVoiceExperience(host)
    }, {
      disabled: state.sending || state.recording || state.transcribing,
      ariaLabel: state.voiceMode ? 'Abrir experiencia de voz' : 'Escuchar conversación',
    })
    const composer = document.createElement('form')
    composer.className = 'arex-native-composer'
    const entry = element('div', 'arex-native-entry')
    const draft = document.createElement('textarea')
    draft.value = state.draft
    draft.maxLength = 4000
    draft.rows = 2
    draft.placeholder = 'Escribe tu mensaje…'
    draft.setAttribute('aria-label', 'Mensaje para Arex')
    draft.disabled = state.sending || state.recording || state.transcribing
    draft.addEventListener('input', () => { state.draft = draft.value; send.disabled = state.sending || !state.draft.trim() })
    draft.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault()
        sendMessage()
      }
    })
    const voice = button(state.recording ? '■' : '🎙', 'arex-native-voice', () => { void toggleVoice(host) }, {
      disabled: state.transcribing || state.voiceMode,
      ariaLabel: state.voiceMode ? 'El micrófono del modo de voz está activo' : state.recording ? 'Detener grabación y transcribir' : 'Iniciar grabación',
    })
    voice.title = state.recording ? 'Detener y transcribir' : 'Grabar pregunta (máximo 60 segundos)'
    if (state.recording) voice.classList.add('arex-native-voice--recording')
    entry.append(draft, voice)
    const send = button(state.sending ? '…' : '➤', 'arex-native-send', null, { type: 'submit', disabled: state.sending || !state.draft.trim(), ariaLabel: 'Enviar mensaje' })
    composer.append(entry, send)
    composer.addEventListener('submit', (event) => sendMessage(event))
    panel.append(header, scope, messages)
    if (voiceBanner) panel.append(voiceBanner)
    if (state.error) panel.append(element('p', 'arex-native-error', state.error))
    panel.append(voiceLaunch, composer, element('footer', 'arex-native-footer', 'Con contexto, el proveedor recibe agregados y muestras limitadas. Cada cambio requiere confirmación.'))
    root.append(panel)
    requestAnimationFrame(() => { messages.scrollTop = messages.scrollHeight })
  }

  if (state.voiceMode && state.voiceExpanded) root.append(renderVoiceExperience())
  else if (state.voiceMode && state.voiceMinimized) renderVoiceMini(root)

  root.append(button(state.open ? '×' : '✦  Preguntar a Arex', `arex-native-launcher${state.open ? ' arex-native-launcher--open' : ''}`, () => {
    state.open = !state.open
    renderArexChat(host, state.accessToken, state.userId)
  }, { ariaLabel: state.open ? 'Cerrar chat de Arex' : 'Abrir chat de Arex' }))
  host.replaceChildren(root)
}

export function disposeArexChat() {
  rememberProjection(null)
  state.request?.abort()
  stopVoiceConversation(state, false)
  stopSpeech()
  discardRecording(state)
  state = emptyState()
  activeHost?.replaceChildren()
  activeHost = null
}
