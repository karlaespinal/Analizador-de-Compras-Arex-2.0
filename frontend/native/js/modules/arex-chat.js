import { projectBody, projectPrompts, previewCard } from './consolidation-preview.js'
import { saveTransformation } from '../services/projected-actions.js'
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
    connectionChecked: false, connectionState: 'disconnected',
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
    owner.connectionState = configuration.configured ? 'connected' : 'disconnected'
    if (activeHost) renderArexChat(activeHost, owner.accessToken, owner.userId)
  }).catch(() => {
    if (state !== owner) return
    owner.connectionState = 'disconnected'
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
window.addEventListener('arex:project-context', () => {
  if (!activeHost || state.published || !state.useDataContext) return
  state.request?.abort()
  state.request = null
  state.sending = false
  stopVoiceConversation(state, false)
  stopSpeech()
  discardRecording(state)
  state.messages = []
  state.voiceLastUserText = ''
  state.voiceLastAssistantText = ''
  state.transcribing = false
  state.scopeKey = null
  state.draft = ''
  state.error = ''
  if (state.open) renderArexChat(activeHost, state.accessToken, state.userId)
})
window.addEventListener('arex:gemini-config-changed', () => {
  if (!state.userId) return
  state.scopeKey = null
  discardPending(state)
  if (state.sending) cancelResponse()
  state.connectionChecked = false
  state.connectionState = 'disconnected'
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

function discardPending(owner) {
  for (const item of owner.messages) {
    if (item.action?.status === 'pending') void discardProposal(item.action, item.id)
  }
}

function cancelResponse() {
  const owner = state
  owner.request?.abort()
  owner.messages = owner.messages.map(item => item.pending
    ? { ...item, failed: true, pending: false, content: 'Respuesta cancelada.', tool: null } : item)
  if (owner.voiceMode) returnToChatBox(owner)
  renderArexChat(activeHost, owner.accessToken, owner.userId)
}

function pauseControl() {
  const control = button('Ⅱ', 'arex-native-control', () => {
    const speech = window.speechSynthesis
    if (!speech?.speaking) return
    if (speech.paused) speech.resume()
    else speech.pause()
    control.textContent = speech.paused ? '▶' : 'Ⅱ'
  }, { ariaLabel: 'Pausar o reanudar lectura' })
  return control
}

async function loadPublicationOptions(owner, model) {
  const sequence = owner.catalogSequence = (owner.catalogSequence ?? 0) + 1
  owner.model = model
  owner.publication = null
  owner.versions = []
  owner.error = ''
  owner.loadingCatalog = true
  renderArexChat(activeHost, owner.accessToken, owner.userId)
  try {
    const path = '/api/v1/dashboard/models' + (model ? '/' + encodeURIComponent(model) + '/versions' : '?limit=100')
    const data = await requestApi(path, { token: owner.accessToken, companyId: owner.company })
    if (state !== owner || sequence !== owner.catalogSequence || owner.company !== getActiveCompanyId()) return
    if (model) owner.versions = data
    else owner.models = data.items
    if (!(model ? owner.versions : owner.models)?.length) owner.error = 'No hay publicaciones disponibles en este ámbito.'
  } catch {
    owner.error = 'No se pudo consultar el catálogo de publicaciones.'
  } finally {
    if (state === owner && sequence === owner.catalogSequence && owner.company === getActiveCompanyId()) {
      owner.loadingCatalog = false
      renderArexChat(activeHost, owner.accessToken, owner.userId)
    }
  }
}

function publicationFields(scope, owner) {
  const select = (label, options, value, onChange) => {
    const input = document.createElement('select')
    input.setAttribute('aria-label', label)
    input.append(new Option(label, ''))
    for (const [text, id] of options) input.append(new Option(text, id))
    input.value = value ?? ''
    input.disabled = owner.sending || owner.loadingCatalog
    input.onchange = () => onChange(input.value)
    scope.append(input)
  }
  select('Modelo publicado', (owner.models ?? []).map(m => [m.name, m.model_id]), owner.model,
    id => void loadPublicationOptions(owner, id))
  if (owner.model) select('Versión publicada', owner.versions.map(v => ['v' + v.version, v.version]),
    owner.publication?.version, version => {
      const v = owner.versions.find(item => String(item.version) === version)
      owner.publication = v ? { model_id: owner.model, version: v.version, snapshot_sha256: v.snapshot_sha256 } : null
      owner.scopeKey = null
      owner.error = ''
      renderArexChat(activeHost, owner.accessToken, owner.userId)
    })
}

function businessOutput(card, data) {
  const ref = data.publication
  const owner = state
  card.append(element('strong', '', data.title ?? 'Catálogo publicado'),
    element('small', '', ' · v' + ref.version + ' · ' + ref.model_id))
  if (data.calculated_at) card.append(element('p', '', new Date(data.calculated_at).toLocaleString()))
  const facts = data.facts ?? data
  for (const [name, value] of Object.entries(facts.totals ?? {})) {
    card.append(element('p', '', name + ' · ' + (value ?? 'Sin datos')))
  }
  if (facts.comparison?.totals) {
    for (const [name, value] of Object.entries(facts.comparison.totals)) {
      card.append(element('p', '', name + ' · período anterior ' + (value ?? 'Sin datos') +
        ' · variación ' + (facts.comparison.absolute_change?.[name] ?? 'Sin datos')))
    }
  }
  const rows = Array.isArray(facts) ? facts : facts.rows ?? facts.records ?? facts.series ?? data.sources
  if (rows?.length) {
    const table = element('table', 'arex-facts')
    const keys = Object.keys(rows[0]).slice(0, 12)
    const header = table.insertRow()
    for (const key of keys) header.append(element('th', '', key))
    for (const row of rows.slice(0, 20)) {
      const tr = table.insertRow()
      for (const key of keys) tr.insertCell().textContent = typeof row[key] === 'object'
        ? JSON.stringify(row[key]) : String(row[key] ?? '—')
    }
    card.append(table)
  }
  if (data.definition && facts.dashboard_id) {
    card.append(button('Abrir dashboard guardado', 'arex-native-proposal-button', () => {
      if (owner !== state || owner.company !== getActiveCompanyId() ||
          owner.publication?.snapshot_sha256 !== ref.snapshot_sha256) return
      requestView({ type: 'navigate', route: 'dashboard', saved: { ...ref, dashboard_id: facts.dashboard_id,
        revision: facts.revision, company: owner.company } })
    }))
  }
  const details = element('details')
  details.append(element('summary', '', 'Ver datos, filtros y procedencia'), element('pre', '', JSON.stringify(data, null, 2)))
  card.append(details)
  return card
}

function renderOutput(ui) {
  if (ui.type === 'project_preview') return previewCard(ui.data, {
    onApproveMeasures: measures => {
      const context = ui.data.semantic_query
      if (state.company !== getActiveCompanyId() || !context?.revision || !ui.data.context?.project_id) return
      emit('approve-semantic-measures', {
        project_id: ui.data.context.project_id,
        expected_revision: context.revision,
        measures,
      })
    },
  })
  const card = element('section', 'arex-native-proposal')
  card.style.overflowX = 'auto'
  if (ui.type === 'business') return businessOutput(card, ui.data)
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
  if (proposal.section && proposal.section !== currentRoute()) {
    throw new Error('Cambió el módulo. Solicita una nueva propuesta.')
  }
  const { dataset, view } = agentScope()
  const id = { transfer: dataset?.dataset_id, dashboard: dataset?.dataset_id, data: dataset?.dataset_id, integration: view.integration_id, projected: view.result_id }[proposal.module]
  if (proposal.module === 'projected' && proposal.status === 'pending') {
    if (proposal.lineal_id && (proposal.lineal_id !== (view.lineal_id ?? dataset?.dataset_id)
      || proposal.lineal_version !== (view.lineal_version ?? dataset?.version ?? 0))) {
      throw new Error('Cambió la fuente de Datos Lineal. Solicita una propuesta nueva.')
    }
    const selected = proposal.operations.flatMap(op => op.resolved_filters ?? []).find(filter => filter.selected_codes)
    if (selected && JSON.stringify(selected.selected_codes) !== JSON.stringify(view.selected)) {
      throw new Error('La selección cambió. Solicita una propuesta nueva.')
    }
  }
  if (proposal.company_id !== getActiveCompanyId() || !id || id !== proposal.target) {
    throw new Error('Cambió la empresa o la selección. Vuelve al origen para revisar los cambios.')
  }
}

function renderMessage(message) {
  const row = element('article', `arex-native-message arex-native-message--${message.role}`)
  if (message.role === 'assistant') row.append(element('span', 'arex-native-avatar', 'A'))
  const bubble = element('div', 'arex-native-bubble')
  if (message.tool) {
    const labels = { running: 'Consultando', completed: 'Consulta completada', pending: 'Propuesta pendiente', failed: 'Consulta rechazada' }
    bubble.append(element('small', '', (labels[message.tool.state] ?? 'Herramienta') + ' · ' + message.tool.name))
  }
  if (message.outputs?.some(ui => ui.type === 'business') && message.content) bubble.append(element('small', '', 'Explicación generada'))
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
  if (proposal.status === 'pending') {
    const preview = element('details')
    preview.open = true
    preview.append(element('summary', '', 'Revisar propuesta · ' + proposal.target),
      element('pre', '', JSON.stringify({
        revisión: proposal.expected_version, origen: proposal.origin, operaciones: proposal.operations,
        muestraAnterior: proposal.before_sample, muestraPropuesta: proposal.after_sample,
      }, null, 2)))
    card.append(preview)
  }
  if (proposal.units != null) card.append(element('p', '', 'Variación de compra · ' + proposal.units.toLocaleString('es') + ' unidades'))
  if (proposal.status === 'pending' && proposal.challenge) {
    card.append(element('p', '', proposal.voiceApproved ? 'Voz verificada. Confirma en pantalla.'
      : 'Di «AREX, confirmo ' + proposal.challenge + '» y luego confirma en pantalla.'))
  }
  if (proposal.impact != null) card.append(element('p', '', 'Variación de inversión · ' + proposal.impact.toLocaleString('es')))
  for (const warning of proposal.warnings ?? []) card.append(element('p', '', warning))
  for (const [label, rows] of [['Prioridades por cobertura', proposal.priority], ['Pronóstico', proposal.forecast]]) {
    if (!Array.isArray(rows) || !rows.length) continue
    const details = document.createElement('details')
    details.append(element('summary', '', label), renderOutput({ type: 'table', rows, total: rows.length }))
    card.append(details)
  }
  if (proposal.error) card.append(element('p', 'arex-native-proposal-error', proposal.error))
  if (proposal.status === 'applied') {
    card.append(element('p', 'arex-native-proposal-status', 'Cambios aplicados · versión ' + proposal.version))
    if (proposal.module === 'projected' && proposal.operations?.length && proposal.operations[0].op !== 'undo' && !proposal.lineal_id) {
      card.append(button('Guardar transformación', 'arex-native-proposal-button arex-native-proposal-button--outline', () => {
        try { saveTransformation(proposal) }
        catch (error) { card.append(element('p', 'arex-native-proposal-error', error.message)) }
      }))
    }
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
    }, { disabled: proposal.status === 'applying' || Boolean(proposal.challenge && !proposal.voiceApproved) }))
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
      body: { company_id: getActiveCompanyId(), confirmation: proposal.proposal_id,
        challenge: proposal.voiceApproved ? proposal.challenge : undefined },
    })
    if (state !== owner) return
    updateProposal(messageId, {
      status: 'applied', result_id: result.result_id, version: result.version, undo_available: result.undo_available,
    }, owner)
    if (owner.company === getActiveCompanyId()) {
      updateViews(result)
      if (owner.voiceMode) speakVoiceResponse(owner, 'Cambios aplicados.' + (result.summary
        ? ' Compra final de ' + result.summary.final_units + ' unidades.' : ''))
    }
  } catch (error) {
    emit('action-failed', proposal.proposal_id)
    if (owner.voiceMode) speakVoiceResponse(owner, 'No pude verificar la aplicación. Revisa la propuesta.')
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
    return true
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
    if (owner.company === getActiveCompanyId()) {
      updateViews(result)
      if (owner.voiceMode) speakVoiceResponse(owner, 'Cambio deshecho.')
    }
  } catch (error) {
    if (state !== owner) return
    if (owner.voiceMode) speakVoiceResponse(owner, 'No pude deshacer el cambio. Revisa la versión.')
    updateProposal(messageId, {
      status: 'applied', error: error instanceof Error ? error.message : 'No se pudo deshacer el cambio.',
    }, owner)
  }
}

function handleOperation(owner, content, voice, scope) {
  const command = content.toLowerCase().replace(/[.,¡!¿?]/g, '').trim().replace(/\s+/g, ' ')
  const pending = owner.messages.findLast(item => item.action?.status === 'pending' && item.action.module === 'projected')
  const reply = text => {
    if (owner !== state) return
    owner.messages.push({ id: owner.nextId++, role: 'assistant', content: text })
    returnToChatBox(owner)
    if (owner.voiceMode) speakVoiceResponse(owner, text)
  }
  const confirm = /^(?:arex )?confirm(?:a|o|ar)(?: los cambios| la propuesta)?(?: [0-9 ]+)?$/.test(command)
  const cancel = /^(?:arex )?(?:cancela|cancelar|descarta)(?: los cambios| la propuesta| la operación)?$/.test(command)
  const undo = /^(?:arex )?(?:deshaz|revierte|deshacer)(?: el último cambio| la última modificación| la última operación)?$/.test(command)
  if (pending && !confirm && !cancel) {
    updateProposal(pending.id, { status: 'discarded' }, owner)
    void discardProposal(pending.action, pending.id)
  }
  if (!undo && !confirm && !cancel) return false
  if (!pending && !undo && owner.messages.at(-1)?.action?.module !== 'projected') return false
  owner.draft = ''
  owner.messages.push({ id: owner.nextId++, role: 'user', content })
  if (undo) {
    const last = owner.messages.findLast(item => item.action?.module === 'projected' && item.action.status === 'applied'
      && item.action.target === scope.result_id && item.action.version === scope.result_version)
    if (!last?.action.undo_available || voice || last.action.risk === 3) {
      owner.messages.pop()
      return false
    }
    else reply('Pulsa Deshacer en la tarjeta del cambio.')
    return true
  }
  if (!pending) reply('No hay una propuesta pendiente de Proyectado.')
  else if (cancel) {
    void discardProposal(pending.action, pending.id).then(ok => reply(ok ? 'Propuesta descartada.' : 'No pude verificar la cancelación.'))
  } else {
    const p = pending.action
    if (scope.result_id !== p.target || scope.result_version !== p.expected_version || owner.company !== getActiveCompanyId()) {
      reply('Cambió la selección o la versión. Solicita otra propuesta.')
    } else if (p.challenge) {
      if (voice && owner.verifiedProposal === p.proposal_id && command.replaceAll(' ', '') === 'arexconfirmo' + p.challenge) {
        updateProposal(pending.id, { voiceApproved: true }, owner)
        reply('Confirmación verbal recibida. Pulsa Confirmar cambios para aplicar.')
      } else reply('Repite la frase con el código de la tarjeta o cancela la propuesta.')
    } else reply('Para autorizar esta operación pulsa Confirmar cambios en la tarjeta.')
  }
  return true
}

function sendMessage(event, suggested, voice = false) {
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
  if (current.published && !current.publication) {
    current.error = 'Selecciona el modelo y la versión antes de consultar.'
    if (current.voiceMode) returnToChatBox(current)
    renderArexChat(activeHost, current.accessToken, current.userId)
    return
  }
  const projectMode = currentRoute() === 'consolidacion-datos' && current.useDataContext && !current.published
  const projectContextStatus = view.projectContextStatus
    ?? (view.project?.source_ids?.length ? 'ready' : 'unavailable')
  if (projectMode && (projectContextStatus !== 'ready' || !view.project?.source_ids?.length)) {
    current.error = projectContextStatus === 'empty'
      ? 'No hay fuentes incluidas en el contexto. Pulsa «Cambiar fuentes» y selecciona al menos una antes de enviar.'
      : projectContextStatus === 'stale'
        ? 'El proyecto o la selección de fuentes cambió. Actualiza la vista y confirma las fuentes antes de enviar.'
        : 'Selecciona un proyecto con fuentes disponibles en Consolidación antes de enviar.'
    if (current.voiceMode) returnToChatBox(current)
    renderArexChat(activeHost, current.accessToken, current.userId)
    return
  }
  const scope = current.publication ? { publication: current.publication,
    ...(currentRoute() === 'proyectado' ? { result_id: view.result_id, result_version: view.result_version } : {}) } : current.useDataContext ? { dataset_id: dataset?.dataset_id, dataset_version: dataset?.version,
    mapping: dataset?.mapping ?? {}, ...view } : {}
  if (!projectMode && handleOperation(current, content, voice, scope)) return
  const scopeKey = JSON.stringify([getActiveCompanyId(), currentRoute(), current.publication, scope.dataset_id, scope.dataset_version, scope.result_id,
    scope.result_version, scope.lineal_id, scope.lineal_version, scope.integration_id, scope.connection_id, scope.project,
    scope.conversation_id, current.useDataContext])
  if (scopeKey !== current.scopeKey) {
    current.scopeKey = scopeKey
    current.historyStart = current.messages.length
    current.conversation = projectMode && view.conversation_id ? view.conversation_id : crypto.randomUUID()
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
    body: projectMode ? projectBody(view.project, content, voice, null, view.conversation_id ?? current.conversation) : {
      message: content, channel: voice ? 'voz' : 'texto', final: true,
      history,
      ...scope, conversation_id: current.conversation, data_enabled: current.useDataContext,
      company_id: getActiveCompanyId(),
      section: currentRoute(),
    },
    onEvent: ({ data }) => {
      if (state !== current || controller.signal.aborted || !data || typeof data !== 'object') return
      if (current.company !== getActiveCompanyId()) return
      if (data.tool) {
        current.messages = current.messages.map(item => item.id === assistantId ? { ...item, tool: data.tool } : item)
        renderArexChat(activeHost, current.accessToken, current.userId)
      }
      if (data.ui) {
        if (['navigate', 'forecast', 'projection'].includes(data.ui.type)) {
          if (current.voiceMode && (data.ui.route === 'dashboard' || data.ui.type === 'forecast')) minimizeVoiceExperience(current)
          if (!requestView(data.ui)) current.error = 'No se pudo abrir la vista con la fuente seleccionada.'
        } else if (['project_preview', 'business', 'chart', 'table', 'pdf', 'export'].includes(data.ui.type)) {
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
        if (current.voiceMode) returnToChatBox(current)
        current.messages = current.messages.map((item) => item.id === assistantId ? { ...item, action: data.action } : item)
        renderArexChat(activeHost, current.accessToken, current.userId)
      }
    },
  }).then(() => {
    if (state !== current) return
    if (!projectMode) current.connectionState = 'connected'
    current.messages = current.messages.map((item) => item.id === assistantId ? { ...item, pending: false } : item)
  }).catch((error) => {
    if (state !== current || controller.signal.aborted) return
    if (!projectMode) current.connectionState = 'disconnected'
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
      if (answer?.content && !answer.failed) speakVoiceResponse(current, answer.content +
        (answer.action?.challenge ? ' Lee en voz alta la frase de la tarjeta y confirma en pantalla.' : ''))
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
    if (rms >= VOICE_THRESHOLD && !(owner.voiceStatus === 'speaking'
      && owner.messages.some(item => item.action?.challenge && item.action.status === 'pending'))) {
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
    const pending = owner.messages.findLast(item => item.action?.status === 'pending' && item.action.challenge)
    if (pending) form.append('proposal_id', pending.action.proposal_id)
    const result = await requestApi('/api/v1/arex/voice/transcribe', {
      method: 'POST', token: owner.accessToken, body: form, signal: controller.signal,
    })
    if (state !== owner || !owner.voiceMode || owner.voiceSession !== session || controller.signal.aborted) return
    const transcript = String(result?.transcript ?? '').trim()
    if (!transcript) throw new Error('No te escuché bien. Repite tu solicitud cuando AREX vuelva a escuchar.')
    const normalize = text => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim()
    const heard = normalize(transcript)
    if (result.final === false || result.partial === true || !heard
      || normalize(owner.voiceLastAssistantText).includes(heard)) {
      owner.voiceStatus = 'listening'
      startVoiceRecorder(owner)
      return
    }
    owner.verifiedProposal = result.verified_proposal
    owner.voiceLastUserText = transcript
    owner.voiceStatus = 'processing'
    owner.draft = transcript
    sendMessage(undefined, undefined, true)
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
    discardVoiceRecording(owner)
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
  actions.append(pauseControl())
  if (state.sending) actions.append(button('Cancelar respuesta', 'arex-voice-end', cancelResponse))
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
  const voiceSession = state.voiceSession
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
    if (state !== currentState || voiceSession !== state.voiceSession) { stream.getTracks().forEach((track) => track.stop()); return }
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
        if (state !== current || current.voiceSession !== voiceSession) return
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
        if (state !== current || current.voiceSession !== voiceSession) return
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
    const connection = element('small', 'arex-native-connection')
    connection.dataset.status = state.connectionState
    connection.setAttribute('aria-label', state.connectionState === 'connected' ? 'API conectada' : 'API desconectada')
    connection.title = state.connectionState === 'connected' ? 'API conectada' : 'API desconectada'
    brand.lastChild.append(element('strong', '', 'Arex IA'), connection)
    const controls = element('div', 'arex-native-controls')
    if (state.sending) controls.append(button('×', 'arex-native-control', cancelResponse, { ariaLabel: 'Cancelar respuesta' }))
    else controls.append(pauseControl())
    controls.append(button('■', 'arex-native-control', stopSpeech, { ariaLabel: 'Detener lectura de voz' }))
    controls.append(button('⌫', 'arex-native-control', () => {
      if (state.sending) return
      state.scopeKey = null
      discardPending(state)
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
    const inProject = currentRoute() === 'consolidacion-datos'
    const projectMode = inProject && state.useDataContext && !state.published
    const projectContextStatus = view.projectContextStatus
      ?? (view.project?.source_ids?.length ? 'ready' : 'unavailable')
    const hasContext = inProject || activeDataset || view.integration_id || view.connection_id || view.result_id
    if (hasContext) {
      const sourceOption = document.createElement('option')
      sourceOption.value = 'active'
      sourceOption.textContent = inProject ? (view.projectName || 'Proyecto de Consolidación') : !activeDataset ? 'Contexto del módulo' : `${activeDataset.filename} · ${activeDataset.rows.toLocaleString()} filas`
      scopeSelect.append(sourceOption)
    }
    scopeSelect.append(new Option('Modelo empresarial publicado', 'published'))
    scopeSelect.value = state.published ? 'published' : state.useDataContext && hasContext ? 'active' : 'none'
    scopeSelect.disabled = state.sending
    scopeSelect.addEventListener('change', () => {
      state.scopeKey = null
      state.useDataContext = scopeSelect.value !== 'none'
      state.published = scopeSelect.value === 'published'
      state.publication = null
      state.error = ''
      discardPending(state)
      state.messages = []
      if (state.published) return void loadPublicationOptions(state, '')
      renderArexChat(host, state.accessToken, state.userId)
    })
    scopeLabel.append(scopeSelect)
    scope.append(scopeLabel)
    if (state.published) publicationFields(scope, state)
    if (projectMode) {
      const sourceNames = (view.projectSources ?? []).map(source => source.logical_name).filter(Boolean)
      scope.append(
        element('span', 'arex-native-project-name', `Proyecto activo: ${view.projectName || 'Sin proyecto'} · revisión ${view.projectRevision ?? '—'}`),
        element('span', 'arex-native-project-sources', sourceNames.length
          ? `Fuentes incluidas: ${sourceNames.join(' · ')}`
          : 'Fuentes incluidas: ninguna'),
        element('small', 'arex-native-project-status', projectContextStatus === 'ready'
          ? 'Este es el alcance que AREX recibirá en la siguiente consulta.'
          : projectContextStatus === 'empty'
            ? 'Selecciona al menos una fuente para habilitar las consultas del proyecto.'
            : 'El contexto debe actualizarse antes de enviar una consulta.'),
        button('Cambiar fuentes', 'arex-native-scope-action', () => emit('edit-project-sources'), {
          disabled: state.sending,
          ariaLabel: 'Cambiar las fuentes seleccionadas del proyecto',
        }),
      )
    } else {
      scope.append(element('span', '', state.published
        ? 'Los agregados y metadatos se comparten con el proveedor seleccionado.'
        : state.recording
          ? 'Grabando… el audio se transcribe al detener la grabación.'
          : state.transcribing
            ? 'Transcribiendo audio…'
            : activeDataset
              ? 'Las estadísticas se calculan en el backend sobre todos los registros.'
              : 'Carga una fuente desde Datos lineal para habilitar análisis de datos.'))
    }
    const messages = element('div', 'arex-native-messages')
    messages.setAttribute('aria-live', 'polite')
    if (!state.messages.length) {
      const welcome = element('div', 'arex-native-welcome')
      const hour = new Date().getHours()
      const greeting = hour < 12 ? 'Buenos días' : hour < 19 ? 'Buenas tardes' : 'Buenas noches'
      const introduction = projectMode
        ? 'Puedo consultar el catálogo semántico, conciliar ventas y proponer modelos en modo de solo lectura. Elige las fuentes en Analizar con AREX.'
        : activeDataset
        ? `Soy Arex, especialista en compras e inventario. Tengo disponible ${activeDataset.filename} con ${activeDataset.rows.toLocaleString()} registros y puedo resumir sus estadísticas completas.`
        : 'Soy Arex, especialista en compras, abastecimiento, inventarios y estadística avanzada. Carga datos para que pueda fundamentar el análisis en tu sesión.'
      welcome.append(element('span', 'arex-native-welcome-mark', 'A'), element('h2', '', `${greeting}, soy Arex`), element('p', '', introduction))
      const examples = element('div', 'arex-native-suggestions')
      for (const suggestion of (projectMode ? projectPrompts : suggestions)) examples.append(button(suggestion, 'arex-native-suggestion', () => sendMessage(undefined, suggestion), { disabled: state.sending }))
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
    const composeRow = element('div', 'arex-native-compose-row')
    const entry = element('div', 'arex-native-entry')
    const draft = document.createElement('textarea')
    draft.value = state.draft
    draft.maxLength = 4000
    draft.rows = 1
    draft.placeholder = 'Escribe tu mensaje…'
    draft.setAttribute('aria-label', 'Mensaje para Arex')
    draft.disabled = state.sending || state.recording || state.transcribing
    const resizeDraft = () => {
      const maxHeight = Number.parseFloat(getComputedStyle(draft).maxHeight) || 120
      draft.style.height = 'auto'
      draft.style.height = `${Math.min(draft.scrollHeight, maxHeight)}px`
      draft.style.overflowY = draft.scrollHeight > maxHeight ? 'auto' : 'hidden'
    }
    draft.addEventListener('input', () => {
      state.draft = draft.value
      resizeDraft()
      send.disabled = state.sending || !state.draft.trim()
    })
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
    if (state.recording) voice.classList.add('arex-native-voice--recording')
    entry.append(draft, voice)
    const send = button(state.sending ? '…' : '➤', 'arex-native-send', null, { type: 'submit', disabled: state.sending || !state.draft.trim(), ariaLabel: 'Enviar mensaje' })
    composeRow.append(entry, send)
    composer.append(composeRow)
    composer.addEventListener('submit', (event) => sendMessage(event))
    panel.append(header, scope, messages)
    if (voiceBanner) panel.append(voiceBanner)
    if (state.error) panel.append(element('p', 'arex-native-error', state.error))
    const footerMessage = projectMode
      ? 'Las consultas semánticas usan la autorización persistente de Configuraciones → AREX IA; los cálculos se ejecutan en AREX.'
      : state.published
        ? 'Esta modalidad comparte agregados y metadatos del modelo publicado con el proveedor seleccionado.'
        : state.useDataContext && (activeDataset || view.integration_id || view.connection_id || view.result_id)
          ? 'En este análisis de módulo el proveedor puede recibir contexto, agregados y muestras limitadas; revisa las propuestas.'
          : 'Sin contexto de datos; revisa las propuestas antes de confirmar.'
    panel.append(voiceLaunch, composer, element('footer', 'arex-native-footer', footerMessage))
    root.append(panel)
    requestAnimationFrame(() => {
      messages.scrollTop = messages.scrollHeight
      resizeDraft()
    })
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
