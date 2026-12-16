import { bindAgent, unbindAgent } from '../services/agent.js'
import { getActiveCompanyId } from '../services/active-company.js'
import { button, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { downloadFile, requestApi, uploadFile } from '../services/api-client.js'

const templates = [
  { id: 'executive_board', label: 'Executive Board', description: 'Síntesis para dirección general.' },
  { id: 'bi_study', label: 'Business Intelligence Study', description: 'Calidad de datos, medidas y relaciones.' },
  { id: 'procurement_strategy', label: 'Procurement Strategy', description: 'Lectura de compras y proveedores cuando la fuente lo permita.' },
  { id: 'inventory_intelligence', label: 'Inventory Intelligence', description: 'Lectura de inventario cuando la fuente lo permita.' },
  { id: 'strategic_research', label: 'Strategic Research', description: 'Estructura adaptable a una pregunta de investigación.' },
]
const depths = ['Ejecutiva', 'Analítica', 'Detallada']

function emptyState() {
  return {
    accessToken: '', file: null, source: null, company: '', project: '', responsible: '', objective: '',
    depth: 'Analítica', templateId: 'executive_board', includeAnnexes: false,
    uploading: false, generating: false, error: '', notice: '',
  }
}

let state = emptyState()

function deleteDataset(datasetId, token) {
  if (!datasetId || !token) return Promise.resolve()
  return requestApi(`/api/v1/data/${encodeURIComponent(datasetId)}`, { method: 'DELETE', token }).catch(() => undefined)
}

async function prepareSource(container) {
  const current = state
  if (!current.file || !current.accessToken) {
    current.error = 'Selecciona un archivo CSV o Excel para preparar la fuente del informe.'
    render(container)
    return
  }
  const oldDatasetId = current.source?.dataset_id
  current.error = ''
  current.notice = ''
  current.uploading = true
  render(container)
  try {
    const source = await uploadFile('/api/v1/data/preview', current.file, { company_id: getActiveCompanyId(), header_row: 1 }, current.accessToken)
    if (state !== current) {
      await deleteDataset(source.dataset_id, current.accessToken)
      return
    }
    current.source = source
    current.notice = `Fuente preparada: ${source.filename} · ${source.rows.toLocaleString('es')} filas y ${source.columns.length} columnas.`
    if (oldDatasetId && oldDatasetId !== source.dataset_id) void deleteDataset(oldDatasetId, current.accessToken)
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo procesar el archivo.'
  } finally {
    if (state === current) {
      current.uploading = false
      render(container)
    }
  }
}

async function generateReport(container, event) {
  event.preventDefault()
  const current = state
  current.error = ''
  current.notice = ''
  if (!current.source?.dataset_id) {
    current.error = 'Carga primero un archivo CSV o Excel para generar el informe.'
    render(container)
    return
  }
  if (!current.company.trim() || !current.project.trim() || !current.objective.trim()) {
    current.error = 'Completa compañía, proyecto y objetivo del informe.'
    render(container)
    return
  }
  current.generating = true
  render(container)
  try {
    const projectName = current.project.trim().replace(/[^\w-]+/g, '_') || 'presentacion'
    await downloadFile('/api/v1/reports/pdf', {
      method: 'POST',
      token: current.accessToken,
      body: {
        dataset_id: current.source.dataset_id,
        company: current.company,
        project: current.project,
        responsible: current.responsible,
        objective: current.objective,
        depth: current.depth,
        template_id: current.templateId,
        include_annexes: current.includeAnnexes && current.depth !== 'Ejecutiva',
      },
      filename: `informe_ejecutivo_arex_${projectName}.pdf`,
    })
    if (state === current) current.notice = 'Informe PDF generado y descargado con las métricas calculadas sobre la fuente completa.'
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo generar el PDF.'
  } finally {
    if (state === current) {
      current.generating = false
      render(container)
    }
  }
}

async function clearSource(container) {
  const current = state
  const datasetId = current.source?.dataset_id
  const token = current.accessToken
  current.source = null
  current.file = null
  current.notice = ''
  current.error = ''
  render(container)
  await deleteDataset(datasetId, token)
}

function render(container) {
  container.replaceChildren()
  const header = element('header', 'reports-native-heading')
  const copy = element('div')
  copy.append(element('p', 'data-native-eyebrow', 'AREX 2.0 · OPERACIÓN'), element('h1', '', 'Presentaciones y reportes'), element('p', '', 'Genera un informe ejecutivo PDF con estadísticas calculadas en Python sobre una fuente real.'))
  header.append(copy, element('span', 'reports-native-status', '▧ Exportación PDF'))
  container.append(header)

  const sourceCard = element('section', 'data-native-card reports-native-card')
  const sourceHeading = element('div', 'data-native-card-heading')
  sourceHeading.append(element('span', 'data-native-icon', '▧'), element('div'))
  sourceHeading.lastChild.append(element('h2', '', 'Fuente del informe'), element('p', '', 'La carga se conserva temporalmente durante el análisis y se elimina al salir de esta página.'))
  const picker = element('label', 'data-native-file')
  const input = textInput({ name: 'file', type: 'file' })
  input.accept = '.csv,.xlsx,.xlsm'
  input.className = 'data-native-file-input'
  input.disabled = state.uploading || state.generating
  input.addEventListener('change', () => {
    const oldDatasetId = state.source?.dataset_id
    state.file = input.files?.[0] ?? null
    state.source = null
    state.error = ''
    state.notice = ''
    void deleteDataset(oldDatasetId, state.accessToken)
    render(container)
  })
  picker.append(element('span', 'data-native-file-mark', '▤'))
  const fileCopy = element('span', 'data-native-file-copy')
  fileCopy.append(element('strong', '', state.file?.name ?? state.source?.filename ?? 'Seleccionar archivo CSV o Excel'), element('small', '', 'La hoja inicial se utiliza en libros Excel.'))
  picker.append(fileCopy, element('span', 'data-native-file-action', 'Examinar'), input)
  const sourceActions = element('div', 'reports-native-actions')
  sourceActions.append(button(state.uploading ? 'Preparando fuente…' : 'Preparar fuente', 'data-native-button', () => { void prepareSource(container) }, { disabled: state.uploading || state.generating || !state.file }))
  if (state.file || state.source) sourceActions.append(button('Quitar fuente', 'data-native-button data-native-button--subtle', () => { void clearSource(container) }, { disabled: state.generating }))
  sourceCard.append(sourceHeading, picker, sourceActions)
  if (state.source) sourceCard.append(element('p', 'data-native-privacy', `${state.source.filename}: ${state.source.rows.toLocaleString('es')} filas × ${state.source.columns.length} columnas.`))
  container.append(sourceCard)

  const configCard = element('section', 'data-native-card reports-native-card')
  const configHeading = element('div', 'data-native-card-heading')
  configHeading.append(element('span', 'data-native-icon', '▤'), element('div'))
  configHeading.lastChild.append(element('h2', '', 'Configurar presentación'), element('p', '', 'Define el propósito y nivel de detalle del documento.'))
  const form = document.createElement('form')
  const formGrid = element('div', 'reports-native-form-grid')
  for (const [name, label, required, maxLength] of [
    ['company', 'Compañía', true, 140], ['project', 'Proyecto', true, 140], ['responsible', 'Responsable (opcional)', false, 140],
  ]) {
    const inputControl = textInput({ name, value: state[name], required, maxLength })
    inputControl.addEventListener('input', () => { state[name] = inputControl.value })
    formGrid.append(field(label, inputControl, 'native-field'))
  }
  const template = selectInput('template', templates.map((item) => ({ value: item.id, label: item.label })), state.templateId)
  template.addEventListener('change', () => { state.templateId = template.value; render(container) })
  const templateField = field('Plantilla editorial', template, 'native-field')
  templateField.append(element('small', '', templates.find((item) => item.id === state.templateId)?.description ?? ''))
  formGrid.append(templateField)
  const depth = selectInput('depth', depths, state.depth)
  depth.addEventListener('change', () => {
    state.depth = depth.value
    if (depth.value === 'Ejecutiva') state.includeAnnexes = false
    render(container)
  })
  formGrid.append(field('Profundidad', depth, 'native-field'))
  const objective = document.createElement('textarea')
  objective.name = 'objective'
  objective.value = state.objective
  objective.required = true
  objective.maxLength = 1000
  objective.rows = 3
  objective.addEventListener('input', () => { state.objective = objective.value })
  formGrid.append(field('Objetivo del informe', objective, 'native-field reports-native-objective'))
  form.append(formGrid)
  const annex = document.createElement('input')
  annex.type = 'checkbox'
  annex.checked = state.includeAnnexes
  annex.disabled = state.depth === 'Ejecutiva'
  annex.addEventListener('change', () => { state.includeAnnexes = annex.checked })
  const annexLabel = element('label', 'reports-native-checkbox')
  annexLabel.append(annex, element('span', '', state.depth === 'Ejecutiva' ? 'El nivel ejecutivo no incluye tablas ni anexos.' : 'Incluir anexo de hasta 500 registros de muestra'))
  form.append(annexLabel)
  form.append(button(state.generating ? 'Generando PDF…' : 'Generar y descargar PDF', 'data-native-button', null, { type: 'submit', disabled: state.generating || state.uploading || !state.source }))
  form.addEventListener('submit', (event) => { void generateReport(container, event) })
  configCard.append(configHeading, form)
  if (state.error) configCard.append(feedback('error', state.error))
  if (state.notice) configCard.append(feedback('success', state.notice))
  configCard.append(element('p', 'data-native-privacy', 'El backend calcula el informe y genera el PDF; plantillas y datos no se envían a terceros desde el navegador.'))
  container.append(configCard)
}

export function renderReports(container, accessToken) {
  bindAgent('reportes', () => ({ source: state.source }), {
    'dataset-updated': result => {
      if (state.source?.dataset_id !== result.dataset_id) return
      Object.assign(state.source, result)
      state.notice = 'Fuente actualizada por AREX.'
      render(container)
    },
  })
  state.accessToken = accessToken
  render(container)
}

export function disposeReports() {
  unbindAgent()
  const previous = state
  state = emptyState()
  void deleteDataset(previous.source?.dataset_id, previous.accessToken)
}
