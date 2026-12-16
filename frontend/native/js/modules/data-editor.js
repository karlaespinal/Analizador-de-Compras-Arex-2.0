import { bindAgent, unbindAgent } from '../services/agent.js'
import { getActiveDataset } from '../services/active-dataset.js'
import { getActiveCompanyId } from '../services/active-company.js'
import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { downloadFile, requestApi, uploadFile } from '../services/api-client.js'

const PAGE_SIZE = 25
const operations = [
  ['separar_por_delimitador', 'Separar por delimitador', 'Divide una columna en varias.'],
  ['convertir_tipo', 'Convertir tipo de dato', 'Convierte texto, números o fechas.'],
  ['concatenar_columnas', 'Concatenar columnas', 'Combina valores de varias columnas.'],
  ['eliminar_duplicados', 'Eliminar duplicados', 'Conserva las apariciones indicadas.'],
  ['limpiar_espacios', 'Limpiar espacios', 'Quita espacios iniciales y repetidos.'],
  ['eliminar_filas_vacias', 'Eliminar filas vacías', 'Retira las filas sin valores.'],
  ['eliminar_columnas_vacias', 'Eliminar columnas vacías', 'Retira las columnas sin valores.'],
  ['reemplazar_valores', 'Reemplazar valores', 'Sustituye valores en columnas elegidas.'],
  ['eliminar_columnas', 'Eliminar columnas', 'Quita columnas seleccionadas.'],
  ['renombrar_columna', 'Renombrar columna', 'Cambia el nombre de una columna.'],
  ['gestionar_nulos', 'Gestionar valores nulos', 'Elimina o rellena valores ausentes.'],
]

function emptyState() {
  return {
    accessToken: '', file: null, source: null, editor: null, search: '', page: 1,
    sheet: '', headerRow: 1,
    operation: 'renombrar_columna', parameters: {}, busy: false, tableBusy: false,
    exportBusy: false, error: '', tableError: '', queryTimer: undefined, queryController: undefined,
  }
}

let state = emptyState()

function deleteDataset(id, token) {
  if (!id || !token) return Promise.resolve()
  return requestApi(`/api/v1/data/${encodeURIComponent(id)}`, { method: 'DELETE', token }).catch(() => undefined)
}

function setParameter(name, value) {
  state.parameters = { ...state.parameters, [name]: value }
}

function textControl(container, labelText, name, { value = '', required = false, type = 'text', min, max, placeholder = '' } = {}) {
  const control = textInput({ name, value: state.parameters[name] ?? value, type, required, min, max, placeholder })
  control.addEventListener('input', () => setParameter(name, type === 'number' ? Number(control.value) : control.value))
  container.append(field(labelText, control, 'editor-native-field'))
  return control
}

function selectControl(container, labelText, name, choices, { value, required = false, rerenderOnChange = false } = {}) {
  const selected = state.parameters[name] ?? value ?? choices[0]?.value ?? ''
  const control = selectInput(name, choices, selected)
  control.required = required
  control.addEventListener('change', () => {
    setParameter(name, control.value)
    if (rerenderOnChange) render(container.closest('.page-content'))
  })
  container.append(field(labelText, control, 'editor-native-field'))
  return control
}

function checkboxControl(container, labelText, name, fallback = false, rerenderOnChange = false) {
  const control = document.createElement('input')
  control.type = 'checkbox'
  control.checked = state.parameters[name] ?? fallback
  control.addEventListener('change', () => {
    setParameter(name, control.checked)
    if (rerenderOnChange) render(container.closest('.page-content'))
  })
  const wrapper = element('label', 'editor-native-checkbox')
  wrapper.append(control, element('span', '', labelText))
  container.append(wrapper)
  return control
}

function multiColumnControl(container, labelText, columns, name = 'columnas', required = false) {
  const control = document.createElement('select')
  control.multiple = true
  control.required = required
  control.size = Math.min(4, Math.max(2, columns.length))
  const selected = state.parameters[name] ?? []
  for (const column of columns) {
    const option = element('option', '', column)
    option.value = column
    option.selected = selected.includes(column)
    control.append(option)
  }
  control.addEventListener('change', () => setParameter(name, Array.from(control.selectedOptions, (option) => option.value)))
  const wrapper = field(labelText, control, 'editor-native-field editor-native-field--wide')
  wrapper.append(element('small', '', 'Usa Ctrl o Cmd para seleccionar varias columnas.'))
  container.append(wrapper)
}

function operationFields(columns) {
  const fields = element('div', 'editor-native-fields')
  const column = () => selectControl(fields, 'Columna', 'columna', columns.map((item) => ({ value: item, label: item })), { value: columns[0], required: true })
  switch (state.operation) {
    case 'separar_por_delimitador':
      column()
      textControl(fields, 'Delimitador', 'delimitador', { value: '-', required: true })
      textControl(fields, 'Máximo de divisiones (0 = sin límite)', 'max_divisiones', { value: 0, type: 'number', min: 0, max: 100 })
      textControl(fields, 'Nombres de columnas, separados por coma', 'nombres_texto', { placeholder: 'Código, fabricante' })
      checkboxControl(fields, 'Conservar la columna original', 'conservar_original', true, true)
      checkboxControl(fields, 'Tratar las partes vacías como nulas', 'vacios_como_nulos')
      if (!(state.parameters.conservar_original ?? true)) checkboxControl(fields, 'Confirmo eliminar la columna original', 'confirmar')
      break
    case 'convertir_tipo':
      column()
      selectControl(fields, 'Tipo destino', 'tipo_destino', ['Texto', 'Número entero', 'Número decimal', 'Fecha', 'Fecha y hora', 'Detección automática'].map((value) => ({ value, label: value })))
      textControl(fields, 'Formato de fecha (opcional)', 'formato_fecha', { placeholder: '%d/%m/%Y' })
      selectControl(fields, 'Separador decimal', 'separador_decimal', [{ value: '.', label: 'Punto' }, { value: ',', label: 'Coma' }])
      selectControl(fields, 'Separador de miles', 'separador_miles', [
        { value: ',', label: 'Coma' }, { value: '.', label: 'Punto' }, { value: ' ', label: 'Espacio' },
        { value: "'", label: 'Apóstrofo' }, { value: '__none__', label: 'Ninguno' },
      ])
      break
    case 'concatenar_columnas':
      multiColumnControl(fields, 'Columnas a concatenar', columns, 'columnas', true)
      textControl(fields, 'Nombre de la nueva columna', 'nombre_nueva', { placeholder: 'Nombre completo', required: true })
      textControl(fields, 'Separador', 'separador', { value: ' ' })
      checkboxControl(fields, 'Omitir valores vacíos', 'omitir_vacios', true)
      checkboxControl(fields, 'Sobrescribir si ya existe', 'sobrescribir', false, true)
      if (state.parameters.sobrescribir) checkboxControl(fields, 'Confirmo sobrescribir la columna existente', 'confirmar')
      break
    case 'eliminar_duplicados':
      multiColumnControl(fields, 'Columnas clave (vacío = todas)', columns)
      selectControl(fields, 'Tratamiento', 'conservar', [
        { value: 'first', label: 'Conservar primera aparición' },
        { value: 'last', label: 'Conservar última aparición' },
        { value: 'none', label: 'Eliminar todas las repeticiones' },
      ])
      checkboxControl(fields, 'Confirmo eliminar las filas duplicadas', 'confirmar')
      break
    case 'limpiar_espacios':
      multiColumnControl(fields, 'Columnas de texto (vacío = todas)', columns)
      checkboxControl(fields, 'Normalizar espacios repetidos', 'normalizar_repetidos', true)
      break
    case 'eliminar_filas_vacias':
      checkboxControl(fields, 'Confirmo eliminar las filas vacías', 'confirmar')
      break
    case 'eliminar_columnas_vacias':
      checkboxControl(fields, 'Confirmo eliminar las columnas vacías', 'confirmar')
      break
    case 'reemplazar_valores':
      multiColumnControl(fields, 'Columnas', columns, 'columnas', true)
      textControl(fields, 'Valor que se reemplazará', 'valor_anterior', { required: true })
      textControl(fields, 'Valor nuevo', 'valor_nuevo', { required: true })
      break
    case 'eliminar_columnas':
      multiColumnControl(fields, 'Columnas a eliminar', columns, 'columnas', true)
      checkboxControl(fields, 'Confirmo eliminar las columnas seleccionadas', 'confirmar')
      break
    case 'renombrar_columna':
      column()
      textControl(fields, 'Nuevo nombre', 'nuevo_nombre', { placeholder: 'Nuevo nombre', required: true })
      checkboxControl(fields, 'Reemplazar una columna existente con ese nombre', 'sobrescribir', false, true)
      if (state.parameters.sobrescribir) checkboxControl(fields, 'Confirmo reemplazar la columna existente', 'confirmar')
      break
    case 'gestionar_nulos': {
      multiColumnControl(fields, 'Columnas', columns, 'columnas', true)
      const strategy = selectControl(fields, 'Acción', 'estrategia', [
        { value: 'eliminar_filas', label: 'Eliminar filas con nulos' },
        { value: 'rellenar', label: 'Rellenar con un valor' },
        { value: 'adelante', label: 'Rellenar hacia adelante' },
        { value: 'atras', label: 'Rellenar hacia atrás' },
      ], { value: 'eliminar_filas', rerenderOnChange: true })
      if (strategy.value === 'rellenar') textControl(fields, 'Valor de relleno', 'valor_relleno', { required: true })
      if (strategy.value === 'eliminar_filas') checkboxControl(fields, 'Confirmo eliminar las filas que contengan nulos', 'confirmar')
      break
    }
  }
  return fields
}

function queryEditor(container, page = state.page, { preserveSearchFocus = false } = {}) {
  const source = state.source
  if (!source) return
  const searchInput = preserveSearchFocus ? container.querySelector('[name="editor-search"]') : null
  const cursor = searchInput?.selectionStart ?? null
  state.queryController?.abort()
  window.clearTimeout(state.queryTimer)
  const current = state
  current.page = page
  current.editor = null
  current.tableBusy = true
  current.tableError = ''
  render(container)
  if (searchInput) {
    const updated = container.querySelector('[name="editor-search"]')
    updated?.focus()
    if (cursor !== null) {
      try { updated?.setSelectionRange(cursor, cursor) } catch { /* Input search puede no exponer selección. */ }
    }
  }
  const controller = new AbortController()
  current.queryController = controller
  const load = async () => {
    try {
      const params = new URLSearchParams({ search: current.search, page: String(current.page), page_size: String(PAGE_SIZE) })
      const result = await requestApi(`/api/v1/data/editor/${encodeURIComponent(source.dataset_id)}?${params}`, {
        token: current.accessToken,
        signal: controller.signal,
      })
      if (state !== current || controller.signal.aborted) return
      current.editor = result
    } catch (error) {
      if (state === current && !controller.signal.aborted) current.tableError = error instanceof Error ? error.message : 'No se pudo consultar la copia de trabajo.'
    } finally {
      if (state === current && !controller.signal.aborted) {
        current.tableBusy = false
        render(container)
      }
    }
  }
  current.queryTimer = window.setTimeout(() => { void load() }, current.search ? 250 : 0)
}

async function uploadSource(container, event) {
  event.preventDefault()
  const current = state
  current.error = ''
  if (!current.file) {
    current.error = 'Selecciona un archivo CSV o Excel para continuar.'
    render(container)
    return
  }
  if (current.file.size > 20 * 1024 * 1024) {
    current.error = 'El archivo supera el límite de 20 MB.'
    render(container)
    return
  }
  current.busy = true
  render(container)
  try {
    const source = await uploadFile('/api/v1/data/preview', current.file, { company_id: getActiveCompanyId(),
      header_row: current.headerRow,
      ...(current.sheet ? { sheet: current.sheet } : {}),
    }, current.accessToken)
    if (state !== current) {
      await deleteDataset(source.dataset_id, current.accessToken)
      return
    }
    const oldDatasetId = current.source?.dataset_id
    current.source = source
    current.sheet = source.selected_sheet ?? ''
    current.headerRow = source.header_row
    current.search = ''
    current.page = 1
    current.parameters = {}
    current.tableError = ''
    if (oldDatasetId && oldDatasetId !== source.dataset_id) void deleteDataset(oldDatasetId, current.accessToken)
    queryEditor(container, 1)
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo preparar el archivo.'
  } finally {
    if (state === current) {
      current.busy = false
      render(container)
    }
  }
}

function prepareOperationParameters(columns) {
  const payload = { ...state.parameters }
  if (['separar_por_delimitador', 'convertir_tipo', 'renombrar_columna'].includes(state.operation)) payload.columna ??= columns[0] ?? ''
  if (state.operation === 'separar_por_delimitador') {
    const names = String(payload.nombres_texto ?? '').split(',').map((name) => name.trim()).filter(Boolean)
    payload.nombres = names.length ? names : null
  }
  if (state.operation === 'eliminar_duplicados' && payload.conservar === 'none') payload.conservar = false
  if (state.operation === 'convertir_tipo' && payload.separador_miles === '__none__') payload.separador_miles = null
  delete payload.nombres_texto
  return payload
}

function readOperationParameters(form, current) {
  const parameters = { ...current.parameters }
  for (const control of form.elements) {
    if (!control.name || control.name === 'operation') continue
    if (control.type === 'checkbox') parameters[control.name] = control.checked
    else if (control.multiple) parameters[control.name] = Array.from(control.selectedOptions, (option) => option.value)
    else if (control.type === 'number') parameters[control.name] = control.value === '' ? null : Number(control.value)
    else parameters[control.name] = control.value
  }
  return parameters
}

async function applyOperation(container, event, columns) {
  event.preventDefault()
  const current = state
  const form = event.currentTarget
  if (!current.source || !current.editor) return
  if (!form.reportValidity()) return
  current.parameters = readOperationParameters(form, current)
  current.busy = true
  current.error = ''
  render(container)
  try {
    const result = await requestApi(`/api/v1/data/editor/${encodeURIComponent(current.source.dataset_id)}/operations`, {
      method: 'POST',
      token: current.accessToken,
      body: {
        operation: current.operation,
        parameters: prepareOperationParameters(columns),
        expected_version: current.editor.version,
      },
    })
    if (state !== current) return
    current.editor = result
    current.parameters = {}
    current.search = ''
    current.page = 1
    current.tableError = ''
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo aplicar la transformación.'
  } finally {
    if (state === current) {
      current.busy = false
      render(container)
    }
  }
}

async function versionedAction(container, action, confirmMessage = '') {
  const current = state
  if (!current.source || !current.editor || current.busy) return
  if (confirmMessage && !window.confirm(confirmMessage)) return
  current.busy = true
  current.error = ''
  render(container)
  try {
    const path = `/api/v1/data/editor/${encodeURIComponent(current.source.dataset_id)}/${action}`
    const result = await requestApi(path, {
      method: 'POST',
      token: current.accessToken,
      body: { expected_version: current.editor.version },
    })
    if (state !== current) return
    current.editor = result
    current.search = ''
    current.page = 1
    current.parameters = {}
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo actualizar la copia.'
  } finally {
    if (state === current) {
      current.busy = false
      render(container)
    }
  }
}

async function exportEdited(container) {
  const current = state
  if (!current.source || current.exportBusy) return
  current.exportBusy = true
  current.error = ''
  render(container)
  try {
    await downloadFile('/api/v1/data/export', {
      method: 'POST', token: current.accessToken,
      body: { dataset_id: current.source.dataset_id, search: '' },
      filename: 'datos_editados.csv',
    })
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo exportar la copia editada.'
  } finally {
    if (state === current) {
      current.exportBusy = false
      render(container)
    }
  }
}

async function clearSource(container) {
  const current = state
  const datasetId = current.source?.dataset_id
  const token = current.accessToken
  current.queryController?.abort()
  window.clearTimeout(current.queryTimer)
  state = emptyState()
  state.accessToken = token
  render(container)
  await deleteDataset(datasetId, token)
}

function renderUpload(container) {
  const current = state
  const card = element('section', 'data-native-card')
  const title = element('div', 'data-native-card-heading')
  title.append(element('span', 'data-native-icon', '⇧'), element('div'))
  title.lastChild.append(element('h2', '', 'Archivo de trabajo'), element('p', '', 'Carga una copia temporal; el archivo original nunca se modifica.'))
  const form = document.createElement('form')
  form.className = 'editor-native-upload'
  const fileLabel = element('label', `data-native-file${current.file ? ' data-native-file--selected' : ''}`)
  const input = textInput({ name: 'file', type: 'file' })
  input.accept = '.csv,.xlsx,.xlsm'
  input.className = 'data-native-file-input'
  input.disabled = current.busy
  input.addEventListener('change', () => {
    const oldId = state.source?.dataset_id
    const token = state.accessToken
    state.queryController?.abort()
    window.clearTimeout(state.queryTimer)
    state = emptyState()
    state.accessToken = token
    state.file = input.files?.[0] ?? null
    render(container)
    void deleteDataset(oldId, token)
  })
  fileLabel.append(element('span', 'data-native-file-mark', '▤'))
  const fileCopy = element('span', 'data-native-file-copy')
  fileCopy.append(element('strong', '', current.file?.name ?? 'Selecciona un archivo CSV o Excel'), element('small', '', 'Máximo 20 MB · CSV, XLSX o XLSM'))
  fileLabel.append(fileCopy, element('span', 'data-native-file-action', 'Examinar'), input)
  form.append(fileLabel)
  const row = element('div', 'data-native-options')
  const sheet = selectInput('sheet', current.source?.sheets ?? [], current.sheet ?? '', { placeholder: 'Primera hoja / CSV' })
  sheet.disabled = !current.source?.sheets.length || current.busy
  sheet.addEventListener('change', () => { state.sheet = sheet.value })
  row.append(field('Hoja Excel', sheet))
  const header = textInput({ name: 'header-row', value: current.headerRow, type: 'number', min: 1, max: 50, required: true })
  header.disabled = current.busy
  header.addEventListener('input', () => { state.headerRow = Math.max(1, Math.min(50, Number(header.value) || 1)) })
  row.append(field('Fila de encabezado', header))
  const actions = element('div', 'data-native-actions')
  if (current.file) actions.append(button('Limpiar', 'data-native-button data-native-button--subtle', () => { void clearSource(container) }, { disabled: current.busy }))
  actions.append(button(current.busy ? 'Preparando…' : current.source ? 'Actualizar copia' : 'Cargar para editar', 'data-native-button', null, { type: 'submit', disabled: !current.file || current.busy }))
  row.append(actions)
  form.append(row)
  form.addEventListener('submit', (event) => { void uploadSource(container, event) })
  card.append(title, form, element('p', 'data-native-privacy', '✓  La edición usa la fuente activa y permanece disponible hasta limpiar la fuente en Datos Lineal. Se conserva en memoria del backend y se pierde si este se reinicia.'))
  if (current.error) card.append(feedback('error', current.error))
  container.append(card)
}

function renderEditor(container) {
  const current = state
  if (!current.source) {
    const empty = element('section', 'data-native-empty')
    empty.append(element('span', 'data-native-empty-icon', '✎'), element('h2', '', 'Sin copia de trabajo'), element('p', '', 'Carga un archivo para aplicar transformaciones al motor Pandas en una sesión aislada.'))
    container.append(empty)
    return
  }
  const editor = current.editor
  const columns = editor?.columns ?? current.source.columns ?? []
  const summary = element('section', 'data-native-card')
  const head = element('div', 'data-native-preview-heading')
  const title = element('div')
  title.append(element('span', 'data-native-kicker', 'COPIA DE TRABAJO'), element('h2', '', current.source.filename))
  const stats = element('div', 'data-native-stats')
  stats.append(element('span', '', `${(editor?.total_rows ?? current.source.rows).toLocaleString('es')} filas`), element('span', '', `${columns.length} columnas`))
  head.append(title, stats)
  summary.append(head)
  summary.append(feedback(editor?.changes_pending ? 'success' : 'info', editor?.changes_pending
    ? 'Cambios pendientes en la copia; el archivo original permanece intacto.'
    : 'Copia de trabajo lista; todavía no hay transformaciones aplicadas.'))
  const actions = element('div', 'editor-native-actions')
  actions.append(button('Deshacer última operación', 'data-native-button data-native-button--subtle', () => { void versionedAction(container, 'undo') }, { disabled: !editor?.can_undo || current.busy }))
  actions.append(button('Restaurar original', 'data-native-button data-native-button--subtle', () => { void versionedAction(container, 'reset', '¿Descartar todos los cambios y restaurar la copia desde el archivo original?') }, { disabled: !editor?.changes_pending || current.busy }))
  actions.append(button(current.exportBusy ? 'Preparando…' : 'Descargar CSV editado', 'data-native-button data-native-button--outline', () => { void exportEdited(container) }, { disabled: current.exportBusy || current.busy }))
  summary.append(actions)
  container.append(summary)
  if (!editor) {
    container.append(feedback('info', 'Consultando el estado de la copia…'))
    return
  }

  const operationCard = element('section', 'data-native-card')
  operationCard.append(element('div', 'data-native-card-heading', ''))
  operationCard.firstChild.append(element('div'))
  operationCard.firstChild.firstChild.append(element('span', 'data-native-kicker', 'TRANSFORMACIONES PANDAS'), element('h2', '', 'Herramientas de edición'))
  const operationForm = document.createElement('form')
  const operationSelect = selectInput('operation', operations.map(([value, label]) => ({ value, label })), current.operation)
  operationSelect.disabled = current.busy || !columns.length
  operationSelect.addEventListener('change', () => {
    state.operation = operationSelect.value
    state.parameters = {}
    render(container)
  })
  operationForm.append(field('Operación', operationSelect, 'editor-native-field'))
  operationForm.append(element('p', 'editor-native-description', operations.find(([value]) => value === current.operation)?.[2] ?? ''))
  if (new Set(columns).size !== columns.length) {
    operationForm.append(feedback('error', 'Hay encabezados repetidos. Corrige el archivo y vuelve a cargarlo para evitar editar una columna ambigua.'))
  } else if (columns.length) {
    operationForm.append(operationFields(columns))
  } else {
    operationForm.append(feedback('error', 'No hay columnas disponibles para transformar.'))
  }
  operationForm.append(button(current.busy ? 'Aplicando…' : 'Aplicar a la copia', 'data-native-button', null, { type: 'submit', disabled: current.busy || !columns.length || new Set(columns).size !== columns.length }))
  operationForm.addEventListener('submit', (event) => { void applyOperation(container, event, columns) })
  operationCard.append(operationForm)
  if (editor.last_summary) operationCard.append(feedback('success', editor.last_summary))
  if (current.error) operationCard.append(feedback('error', current.error))
  container.append(operationCard)

  const tableCard = element('section', 'data-native-card')
  const tableHeader = element('div', 'data-native-preview-heading')
  tableHeader.append(element('div'), element('span', '', `Total filtrado: ${(editor.total_rows ?? 0).toLocaleString('es')}`))
  tableHeader.firstChild.append(element('span', 'data-native-kicker', 'VISTA PAGINADA'), element('h2', '', 'Hoja de trabajo'))
  tableCard.append(tableHeader)
  const toolbar = element('div', 'data-native-toolbar')
  const search = textInput({ name: 'editor-search', value: current.search, type: 'search', placeholder: 'Buscar en todas las columnas…', maxLength: 200 })
  search.addEventListener('input', () => {
    state.search = search.value.slice(0, 200)
    state.page = 1
    state.tableError = ''
    queryEditor(container, 1, { preserveSearchFocus: true })
  })
  const searchLabel = element('label', 'data-native-search')
  searchLabel.append(element('span', '', '⌕'), search)
  toolbar.append(searchLabel)
  tableCard.append(toolbar)
  if (current.tableError) tableCard.append(feedback('error', current.tableError))
  if (current.tableBusy) tableCard.append(feedback('info', 'Consultando copia…'))
  tableCard.append(dataTable(columns, editor.rows ?? [], { emptyText: 'No hay filas para mostrar.' }))
  const pageControls = element('div', 'data-native-pagination')
  pageControls.append(element('span', '', `${(editor.total_rows ?? 0).toLocaleString('es')} filas coincidentes`))
  const pages = element('div', 'data-native-pagination-controls')
  pages.append(button('‹', 'data-native-page-button', () => queryEditor(container, Math.max(1, current.page - 1)), { disabled: current.busy || current.tableBusy || current.page <= 1, ariaLabel: 'Página anterior' }))
  pages.append(element('span', '', `Página ${current.page} de ${Math.max(editor.total_pages, 1)}`))
  pages.append(button('›', 'data-native-page-button', () => queryEditor(container, current.page + 1), { disabled: current.busy || current.tableBusy || current.page >= editor.total_pages, ariaLabel: 'Página siguiente' }))
  pageControls.append(pages)
  tableCard.append(pageControls)
  container.append(tableCard)

  const history = element('section', 'data-native-card editor-native-history')
  history.append(element('span', 'data-native-kicker', 'SESIÓN ACTUAL'), element('h2', '', 'Historial de transformaciones'))
  if (editor.history?.length) {
    const list = document.createElement('ol')
    for (const entry of [...editor.history].reverse()) {
      const item = document.createElement('li')
      const title = element('strong', '', entry.operacion)
      const columnsText = element('span', '', entry.columnas?.join(', ') || 'Sin columnas específicas')
      const time = element('small', '', new Date(entry.fecha).toLocaleString())
      item.append(title, columnsText, time, element('p', '', entry.resultado))
      list.append(item)
    }
    history.append(list)
  } else {
    history.append(element('p', '', 'Todavía no se han aplicado operaciones en esta sesión.'))
  }
  container.append(history)
}

function render(container) {
  container.replaceChildren()
  const heading = element('header', 'data-native-heading')
  heading.append(element('p', 'data-native-eyebrow', 'AREX 2.0 · PREPARACIÓN DE FUENTES'), element('h1', '', 'Edición de datos'), element('p', '', 'Prepara una copia temporal con el motor Python existente. Las transformaciones nunca modifican el archivo de origen.'))
  container.append(heading)
  renderUpload(container)
  renderEditor(container)
}

export function renderDataEditor(container, accessToken) {
  bindAgent('edicion-datos', () => ({ source: state.source, dataset_version: state.editor?.version }), {
    'dataset-updated': result => {
      if (state.source?.dataset_id === result.dataset_id) {
        Object.assign(state.source, result)
        queryEditor(container)
      }
    }
  })
  state.accessToken = accessToken
  render(container)
}

export function disposeDataEditor() {
  unbindAgent()
  const previous = state
  state = emptyState()
  previous.queryController?.abort()
  window.clearTimeout(previous.queryTimer)
  if (previous.source?.dataset_id !== getActiveDataset()?.dataset_id) void deleteDataset(previous.source?.dataset_id, previous.accessToken)
}
