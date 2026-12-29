import { button, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { getActiveDataset } from '../services/active-dataset.js'
import { getActiveCompanyId, setActiveCompanyId } from '../services/active-company.js'
import { getCompanyContext, loadCompanyContext } from '../services/company-context.js'
import { requestApi } from '../services/api-client.js'
import {
  APPEARANCE_FONTS,
  APPEARANCE_FONT_SIZES,
  DEFAULT_APPEARANCE,
  fontStack,
  getAppearanceDraft,
  preloadAppearanceFontPreviews,
  saveAppearancePreferences,
  setAppearanceDraft,
} from '../services/appearance.js'

const mappingFields = [
  ['codigo', 'Código', true], ['descripcion', 'Descripción'], ['similar', 'Código similar'], ['marca', 'Marca'],
  ['numero_interno', 'Número interno'], ['descripcion_en', 'Descripción en inglés'], ['stock', 'Stock actual', true],
  ['transito', 'Stock en tránsito'], ['compra', 'Compras abiertas'], ['pendiente_despacho', 'Pendiente de despacho'],
  ['minimo', 'Stock mínimo'], ['maximo', 'Stock máximo'], ['leadtime', 'Lead Time'], ['venta_prom', 'Venta promedio mensual'],
  ['prediccion', 'Predicción mensual'], ['costo', 'Costo unitario'], ['precio_venta', 'Precio de venta'],
  ['min_pedido_proveedor', 'Mínimo por proveedor'], ['multiplo_proveedor', 'Múltiplo del proveedor'],
  ['abc_sistema', 'Categoría ABC del sistema'], ['fecha_llegada', 'Fecha prevista de llegada'],
]
const projectedRoles = new Set(mappingFields.map(([role]) => role))
const DATABASE_MOTORS = [
  { value: 'PostgreSQL', port: '5432', extra: 'Opcional' },
  { value: 'SQL Server', port: '1433', extra: 'Driver ODBC' },
  { value: 'MySQL', port: '3306', extra: 'Opcional' },
  { value: 'Oracle', port: '1521', extra: 'Service name' },
]

function projectedMapping(mapping) {
  return Object.fromEntries(Object.entries(mapping ?? {}).filter(([role]) => projectedRoles.has(role)))
}

function defaultConfig() {
  return {
    agrupar: true, consolidar_equivalentes: false, usar_efectividad: true, efectividad_min: 50,
    usar_pendiente: true, usar_abc: true, abc_base: 'Unidades vendidas', abc_origen: 'Calculada por Arex',
    hist: 12, ventas_ultimo: null, ventas_actual: null, seguridad: 20, servicio: 95,
    leadtime: 7, min_pedido: 0, multiplo: 1, usar_maximo: true, transito_en_stock: false,
  }
}

function emptyState() {
  return {
    accessToken: '', initialized: false, loading: false, saving: false, companies: [], companyId: getActiveCompanyId() ?? '',
    source: null, datasetId: '', columns: [], mapping: {}, detectedMapping: {}, config: defaultConfig(), lastRun: null,
    error: '', notice: '', databaseConnections: [], databaseLoading: false, databaseBusy: false,
    databaseError: '', databaseNotice: '',
    appearanceSaving: false, appearanceError: '', appearanceNotice: '',
    connectionForm: { motor: 'PostgreSQL', host: '', port: '5432', database: '', username: '', password: '', extra: '' },
  }
}

let state = emptyState()
let arexProviderConfigToken = ''
let arexProviderConfig = null
let arexProviderConfigRequest = null
let arexProviderConfigRevision = 0
const arexAutonomyPanels = new Set()

if (typeof window !== 'undefined') {
  window.addEventListener('arex:active-company-changed', () => {
    for (const entry of [...arexAutonomyPanels]) {
      if (!entry.panel.isConnected) arexAutonomyPanels.delete(entry)
      else entry.refresh()
    }
  })
}

function loadArexProviderConfig(token, refresh = false) {
  if (token !== arexProviderConfigToken) {
    arexProviderConfigToken = token
    arexProviderConfig = null
    arexProviderConfigRequest = null
    arexProviderConfigRevision += 1
  }
  if (refresh) {
    arexProviderConfig = null
    arexProviderConfigRequest = null
    arexProviderConfigRevision += 1
  }
  if (arexProviderConfig) return Promise.resolve(arexProviderConfig)
  if (arexProviderConfigRequest) return arexProviderConfigRequest

  const revision = arexProviderConfigRevision
  const request = requestApi('/api/v1/arex/configuration', { token })
    .then((config) => {
      if (revision === arexProviderConfigRevision) {
        arexProviderConfig = config
        arexProviderConfigRequest = null
      }
      return config
    })
    .catch((error) => {
      if (revision === arexProviderConfigRevision) arexProviderConfigRequest = null
      throw error
    })
  arexProviderConfigRequest = request
  return request
}

function cacheArexProviderConfig(token, config) {
  arexProviderConfigToken = token
  arexProviderConfigRevision += 1
  arexProviderConfig = config
  arexProviderConfigRequest = null
}

function companyLabel(company) {
  return company.nombre_comercial || company.nombre || company.razon_social || company.id
}

function getMonthlyColumns(columns) {
  return columns.map((column) => {
    const match = String(column).toLowerCase().replace(/[.\s-]/g, '').match(/^(?:(?:ventas|venta)_?)?m_?(\d+)$/)
    return match && Number(match[1]) >= 1 && Number(match[1]) <= 24 ? { column, month: Number(match[1]) } : null
  }).filter(Boolean).sort((left, right) => right.month - left.month).map((item) => item.column)
}

async function loadCompanySettings(current, datasetId = getActiveDataset()?.dataset_id ?? '') {
  if (!current.companyId) return
  const source = getActiveDataset()
  if (source?.company_id && source.company_id !== current.companyId) datasetId = ''
  current.source = source
  current.datasetId = datasetId
  if (source?.dataset_id && source.dataset_id === datasetId) {
    current.columns = Array.isArray(source.columns) ? [...source.columns] : []
    current.detectedMapping = projectedMapping(source.mapping)
    if (!current.columns.length) {
      const metadata = await requestApi(`/api/v1/data/metadata/${encodeURIComponent(datasetId)}`, { token: current.accessToken })
      current.columns = metadata.columns ?? []
      current.detectedMapping = { ...projectedMapping(metadata.mapping), ...current.detectedMapping }
    }
  } else {
    current.columns = []
    current.detectedMapping = {}
  }

  const query = new URLSearchParams({ company_id: current.companyId })
  if (datasetId) query.set('dataset_id', datasetId)
  const settings = await requestApi(`/api/v1/projected/settings?${query}`, { token: current.accessToken })
  const monthly = getMonthlyColumns(current.columns)
  current.mapping = {
    ...current.detectedMapping,
    ...(settings.has_saved_mapping ? settings.mapping : {}),
  }
  current.config = {
    ...defaultConfig(),
    ...(settings.config ?? {}),
    ...(settings.config?.ventas_ultimo || !monthly.length ? {} : { ventas_ultimo: monthly[0] }),
    ...(settings.config?.ventas_actual || monthly.length < 2 ? {} : { ventas_actual: monthly.at(-1) }),
  }
  current.lastRun = settings.last_run ?? null
  current.notice = source?.notice ?? ''
}

async function initialize(container, current) {
  current.loading = true
  current.error = ''
  render(container)
  try {
    const companyContext = getCompanyContext()
    const result = companyContext.loaded
      ? companyContext
      : await loadCompanyContext(companyContext.userId, current.accessToken)
    if (state !== current) return
    if (result.error) throw new Error(result.error)
    current.companies = result.companies ?? []
    const selected = current.companies.find((company) => company.id === current.companyId)
      ?? current.companies[0]
    current.companyId = selected?.id ?? ''
    setActiveCompanyId(current.companyId)
    if (selected) await loadCompanySettings(current)
    else current.error = 'No hay empresas autorizadas para esta cuenta. Solicita acceso al administrador.'
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudieron cargar las configuraciones.'
  } finally {
    if (state === current) {
      current.loading = false
      current.initialized = true
      render(container)
    }
  }
  await loadDatabaseConnections(current, container)
}

async function loadDatabaseConnections(current, container) {
  current.databaseLoading = true
  current.databaseError = ''
  render(container)
  try {
    current.databaseConnections = await requestApi('/api/v1/related-tables/connections', { token: current.accessToken })
  } catch (error) {
    if (state === current) current.databaseError = error instanceof Error ? error.message : 'No se pudieron consultar las conexiones SQL.'
  } finally {
    if (state === current) {
      current.databaseLoading = false
      render(container)
    }
  }
}

async function connectDatabase(container, event) {
  event.preventDefault()
  const form = event.currentTarget
  if (!form.reportValidity() || state.databaseBusy) return
  const current = state
  const values = Object.fromEntries(new FormData(form).entries())
  const connection = { ...current.connectionForm, ...values, port: Number(values.port) }
  current.databaseBusy = true
  current.databaseError = ''
  current.databaseNotice = ''
  render(container)
  try {
    const connected = await requestApi('/api/v1/related-tables/connections', {
      method: 'POST', token: current.accessToken, body: { ...connection, company_id: getActiveCompanyId() },
    })
    current.databaseConnections = await requestApi('/api/v1/related-tables/connections', { token: current.accessToken })
    current.connectionForm = { ...current.connectionForm, password: '' }
    current.databaseNotice = `Conexión comprobada: ${connected.label}.`
  } catch (error) {
    if (state === current) current.databaseError = error instanceof Error ? error.message : 'No se pudo establecer la conexión SQL.'
  } finally {
    if (state === current) {
      current.databaseBusy = false
      render(container)
    }
  }
}

async function closeDatabaseConnection(container, connection) {
  const current = state
  if (current.databaseBusy) return
  current.databaseBusy = true
  current.databaseError = ''
  current.databaseNotice = ''
  render(container)
  try {
    await requestApi(`/api/v1/related-tables/connections/${encodeURIComponent(connection.connection_id)}`, {
      method: 'DELETE', token: current.accessToken,
    })
    current.databaseConnections = await requestApi('/api/v1/related-tables/connections', { token: current.accessToken })
    current.databaseNotice = `Conexión cerrada: ${connection.label}.`
  } catch (error) {
    if (state === current) current.databaseError = error instanceof Error ? error.message : 'No se pudo cerrar la conexión SQL.'
  } finally {
    if (state === current) {
      current.databaseBusy = false
      render(container)
    }
  }
}

async function changeCompany(container, companyId) {
  const current = state
  current.companyId = companyId
  setActiveCompanyId(companyId)
  current.loading = true
  current.error = ''
  render(container)
  try {
    await loadCompanySettings(current)
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudieron recuperar los ajustes de la empresa.'
  } finally {
    if (state === current) {
      current.loading = false
      render(container)
    }
  }
}

async function detectAutomatically(container) {
  const current = state
  if (!current.datasetId) return
  current.loading = true
  current.error = ''
  render(container)
  try {
    const metadata = await requestApi(`/api/v1/data/metadata/${encodeURIComponent(current.datasetId)}`, { token: current.accessToken })
    if (state !== current) return
    current.columns = metadata.columns ?? []
    current.detectedMapping = projectedMapping(metadata.mapping)
    current.mapping = { ...current.detectedMapping }
    const monthly = getMonthlyColumns(current.columns)
    current.config = {
      ...current.config,
      ventas_ultimo: monthly[0] ?? null,
      ventas_actual: monthly.at(-1) ?? null,
    }
    current.notice = 'Mapeo automático actualizado. Guarda los cambios para persistirlos.'
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudieron detectar las columnas.'
  } finally {
    if (state === current) {
      current.loading = false
      render(container)
    }
  }
}

async function saveSettings(container) {
  const current = state
  if (!current.companyId || current.saving) return
  current.saving = true
  current.error = ''
  current.notice = ''
  render(container)
  try {
    const saved = await requestApi('/api/v1/projected/settings', {
      method: 'PUT',
      token: current.accessToken,
      body: {
        company_id: current.companyId,
        dataset_id: current.datasetId || null,
        mapping: current.datasetId ? current.mapping : {},
        config: current.config,
      },
    })
    if (state !== current) return
    current.mapping = saved.mapping ?? current.mapping
    current.config = { ...defaultConfig(), ...(saved.config ?? {}) }
    current.lastRun = saved.last_run ?? current.lastRun
    current.notice = 'Mapeos y parámetros guardados para la empresa y fuente seleccionadas.'
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudieron guardar los ajustes.'
  } finally {
    if (state === current) {
      current.saving = false
      render(container)
    }
  }
}

function renderDatabaseConnections(current, container) {
  const section = element('section', 'data-native-card projected-settings-section projected-settings-database')
  section.append(
    element('p', 'data-native-eyebrow', 'CONEXIONES EXTERNAS'),
    element('h2', '', 'Conexión de base de datos'),
    element('p', 'projected-settings-source', 'Prueba y administra conexiones SQL temporales. Las credenciales no se guardan en el navegador.'),
  )

  const form = document.createElement('form')
  form.className = 'projected-settings-database-form'
  const motor = selectInput('motor', DATABASE_MOTORS.map((item) => ({ value: item.value, label: item.value })), current.connectionForm.motor)
  motor.disabled = current.databaseBusy
  motor.addEventListener('change', () => {
    const selected = DATABASE_MOTORS.find((item) => item.value === motor.value)
    current.connectionForm = { ...current.connectionForm, motor: motor.value, port: selected?.port ?? current.connectionForm.port }
    render(container)
  })
  form.append(field('Motor', motor, 'native-field'))
  const fields = [
    ['host', 'Servidor / IP', 'text', 'db.empresa.com', true, 253],
    ['port', 'Puerto', 'number', '', true, undefined],
    ['database', 'Base de datos', 'text', '', true, 128],
    ['username', 'Usuario', 'text', '', true, 128],
    ['password', 'Contraseña', 'password', '', false, 512],
    ['extra', DATABASE_MOTORS.find((item) => item.value === current.connectionForm.motor)?.extra ?? 'Opcional', 'text', 'Opcional', false, 128],
  ]
  for (const [name, label, type, placeholder, required, maxLength] of fields) {
    const input = textInput({
      name, value: current.connectionForm[name], type, placeholder, required, maxLength,
      min: name === 'port' ? 1 : undefined, max: name === 'port' ? 65535 : undefined,
      autocomplete: name === 'username' ? 'username' : name === 'password' ? 'new-password' : undefined,
    })
    input.disabled = current.databaseBusy
    input.addEventListener('input', () => { current.connectionForm[name] = input.value })
    form.append(field(label, input, 'native-field'))
  }
  form.append(button(current.databaseBusy ? 'Conectando…' : 'Probar y conectar', 'data-native-button', null, {
    type: 'submit', disabled: current.databaseBusy,
  }))
  form.addEventListener('submit', (event) => { void connectDatabase(container, event) })
  section.append(form, element('p', 'data-native-privacy', 'Host y puerto deben estar autorizados por AREX_DB_ENDPOINT_ALLOWLIST.'))

  const actions = element('div', 'projected-settings-database-actions')
  actions.append(button('Actualizar conexiones', 'data-native-button data-native-button--outline', () => {
    void loadDatabaseConnections(current, container)
  }, { disabled: current.databaseBusy || current.databaseLoading }))
  if (current.databaseLoading) actions.append(feedback('info', 'Consultando conexiones SQL temporales…'))
  else if (current.databaseConnections.length) {
    const list = element('div', 'projected-settings-connection-list')
    for (const connection of current.databaseConnections) {
      const item = element('article', 'projected-settings-connection-item')
      const copy = element('div')
      copy.append(element('strong', '', connection.label), element('span', '', 'Conexión temporal activa'))
      item.append(copy, button('Cerrar conexión', 'data-native-button data-native-button--subtle', () => {
        void closeDatabaseConnection(container, connection)
      }, { disabled: current.databaseBusy }))
      list.append(item)
    }
    actions.append(list)
  } else {
    actions.append(element('p', 'projected-settings-source', 'No hay conexiones SQL temporales abiertas.'))
  }
  if (current.databaseError) actions.append(feedback('error', current.databaseError))
  if (current.databaseNotice) actions.append(feedback('success', current.databaseNotice))
  section.append(actions)
  return section
}

function renderMapping(current, container) {
  const section = element('section', 'data-native-card projected-settings-section')
  section.append(element('p', 'data-native-eyebrow', 'MAPEO PARA ANÁLISIS DE PROYECTADO'), element('h2', '', 'Asigna las columnas reales de la fuente'))
  if (!current.datasetId) {
    section.append(feedback('info', 'Carga una fuente en Datos Lineal para detectar y asignar sus columnas. Puedes guardar parámetros generales sin una fuente activa.'))
    return section
  }
  const mappedCount = mappingFields.filter(([role]) => current.mapping[role]).length
  const requiredReady = Boolean(current.mapping.codigo && current.mapping.stock
    && (getMonthlyColumns(current.columns).length || current.mapping.venta_prom || current.mapping.prediccion))
  section.append(element('p', 'projected-settings-progress', `${mappedCount} de ${mappingFields.length} roles completados · ${Math.round(mappedCount * 100 / mappingFields.length)}%`))
  section.append(feedback(requiredReady ? 'success' : 'info', requiredReady
    ? 'Los campos obligatorios están disponibles: código, stock y una fuente de demanda.'
    : 'Para ejecutar Proyectado asigna Código y Stock actual, además de ventas históricas, promedio mensual o predicción.'))

  const monthly = getMonthlyColumns(current.columns)
  const grid = element('div', 'projected-settings-grid')
  const usedByOthers = (role) => new Set(Object.entries(current.mapping).filter(([assignedRole, column]) => assignedRole !== role && column).map(([, column]) => column))
  for (const [role, label, required] of mappingFields) {
    const used = usedByOthers(role)
    const options = current.columns.filter((column) => !used.has(column) || column === current.mapping[role])
    const select = selectInput(role, [
      { value: '', label: 'Sin asignar' },
      ...options.map((column) => ({ value: column, label: column })),
    ], current.mapping[role] ?? '')
    select.disabled = current.loading || current.saving
    select.addEventListener('change', () => {
      current.mapping = { ...current.mapping, [role]: select.value || null }
      current.notice = 'Hay cambios de mapeo sin guardar.'
      render(container)
    })
    grid.append(field(`${label}${required ? ' · obligatorio' : ''}`, select, 'native-field'))
  }
  section.append(grid)

  const periodGrid = element('div', 'projected-settings-grid projected-settings-periods')
  const salesColumns = (label, key) => {
    const otherKey = key === 'ventas_ultimo' ? 'ventas_actual' : 'ventas_ultimo'
    const options = monthly.filter((column) => (!usedByOthers(key).has(column) || column === current.config[key])
      && column !== current.config[otherKey])
    const select = selectInput(key, [{ value: '', label: 'Detección automática' }, ...options.map((column) => ({ value: column, label: column }))], current.config[key] ?? '')
    select.addEventListener('change', () => {
      current.config = { ...current.config, [key]: select.value || null }
      current.notice = 'Hay cambios de configuración sin guardar.'
      render(container)
    })
    periodGrid.append(field(label, select, 'native-field'))
  }
  salesColumns('Último mes histórico · M.12', 'ventas_ultimo')
  salesColumns('Mes actual · M.1', 'ventas_actual')
  section.append(periodGrid, element('p', 'data-native-privacy', `Histórico disponible: ${monthly.length || 0} columnas, ordenadas desde el mes más antiguo al actual. Se admite 3, 6, 12, 18 o 24 meses.`))
  return section
}

function renderParameters(current, container) {
  const section = element('section', 'data-native-card projected-settings-section')
  section.append(element('p', 'data-native-eyebrow', 'PARÁMETROS DE ANÁLISIS DE PROYECTADO'), element('h2', '', 'Reglas del motor de compra'))
  const grid = element('div', 'projected-settings-grid')
  const selectSetting = (label, key, values, suffix = '') => {
    const select = selectInput(key, values.map((value) => ({ value: String(value), label: `${value}${suffix}` })), String(current.config[key]))
    select.disabled = current.saving
    select.addEventListener('change', () => {
      current.config = { ...current.config, [key]: key === 'hist' ? Number(select.value) : select.value }
      current.notice = 'Hay cambios de configuración sin guardar.'
      render(container)
    })
    grid.append(field(label, select, 'native-field'))
  }
  const numberSetting = (label, key, min, max, step = 1) => {
    const input = textInput({ name: key, value: current.config[key], type: 'number', min, max })
    input.step = String(step)
    input.disabled = current.saving
    input.addEventListener('change', () => {
      const value = Number(input.value)
      if (!Number.isFinite(value) || value < min || value > max) return
      current.config = { ...current.config, [key]: value }
      current.notice = 'Hay cambios de configuración sin guardar.'
      render(container)
    })
    grid.append(field(label, input, 'native-field'))
  }
  selectSetting('Histórico de ventas', 'hist', [3, 6, 12, 18, 24], ' meses')
  numberSetting('Lead Time predeterminado (días)', 'leadtime', 0, 365)
  numberSetting('Factor de seguridad (%)', 'seguridad', 0, 100)
  numberSetting('Nivel de servicio (%)', 'servicio', 80, 99)
  numberSetting('Efectividad mínima (%)', 'efectividad_min', 0, 100)
  numberSetting('Mínimo global de pedido', 'min_pedido', 0, 1_000_000_000)
  numberSetting('Múltiplo global de compra', 'multiplo', 1, 1_000_000_000)
  selectSetting('Base ABC', 'abc_base', ['Unidades vendidas', 'Rentabilidad'])
  selectSetting('Origen de categoría ABC', 'abc_origen', ['Calculada por Arex', 'Sistema'])
  section.append(grid)

  const flags = element('div', 'projected-settings-checks')
  for (const [key, label] of [
    ['agrupar', 'Agrupar códigos repetidos'], ['consolidar_equivalentes', 'Consolidar códigos equivalentes'],
    ['usar_efectividad', 'Evaluar efectividad mínima'], ['usar_pendiente', 'Considerar pendiente de despacho'],
    ['transito_en_stock', 'Considerar tránsito como parte del stock'], ['usar_abc', 'Calcular ABC'],
    ['usar_maximo', 'Limitar por stock máximo'],
  ]) {
    const checkbox = document.createElement('input')
    checkbox.type = 'checkbox'
    checkbox.checked = Boolean(current.config[key])
    checkbox.disabled = current.saving
    checkbox.addEventListener('change', () => {
      current.config = { ...current.config, [key]: checkbox.checked }
      current.notice = 'Hay cambios de configuración sin guardar.'
      render(container)
    })
    flags.append(field(label, checkbox, 'projected-settings-flag'))
  }
  section.append(flags)
  return section
}

async function persistAppearance(current, container, value, message) {
  if (current.appearanceSaving) return
  current.appearanceSaving = true
  current.appearanceError = ''
  current.appearanceNotice = ''
  render(container)
  try {
    await saveAppearancePreferences(current.accessToken, value)
    if (state === current) current.appearanceNotice = message
  } catch (error) {
    if (state === current) current.appearanceError = error instanceof Error
      ? error.message
      : 'No se pudieron guardar las preferencias de apariencia.'
  } finally {
    if (state === current) {
      current.appearanceSaving = false
      render(container)
    }
  }
}

function renderAppearanceSettings(current, container) {
  preloadAppearanceFontPreviews()
  const appearance = getAppearanceDraft()
  const section = element('section', 'data-native-card appearance-settings')
  section.append(
    element('p', 'data-native-eyebrow', 'PREFERENCIAS PERSONALES'),
    element('h2', '', 'Apariencia y accesibilidad'),
    element('p', 'appearance-description', 'Personaliza la lectura de AREX. Los cambios se reflejan al instante y se guardan en tu perfil.'),
  )

  const fontSection = element('div', 'appearance-font-section')
  fontSection.append(element('h3', '', 'Tipografía'), element('p', 'appearance-help', 'Selecciona la fuente que prefieres. Si no está disponible en línea, se usará la alternativa local.'))
  const fontGrid = element('div', 'appearance-font-grid')
  APPEARANCE_FONTS.forEach((fontName) => {
    const option = document.createElement('button')
    option.type = 'button'
    option.disabled = current.appearanceSaving
    option.className = `appearance-font-option${appearance.font_family === fontName ? ' appearance-font-option--selected' : ''}`
    option.setAttribute('role', 'radio')
    option.setAttribute('aria-checked', String(appearance.font_family === fontName))
    option.style.fontFamily = fontStack(fontName)
    option.append(element('strong', '', fontName))
    if (fontName === 'Inter') option.append(element('small', 'appearance-font-recommended', 'Recomendada'))
    option.append(element('span', '', 'Aa Bb 123'))
    option.addEventListener('click', () => {
      setAppearanceDraft({ font_family: fontName })
      current.appearanceNotice = 'Vista previa actualizada. Guarda para conservar este cambio.'
      current.appearanceError = ''
      render(container)
    })
    fontGrid.append(option)
  })
  fontSection.append(fontGrid)
  section.append(fontSection)

  const sizeSection = element('div', 'appearance-size-section')
  sizeSection.append(element('h3', '', 'Tamaño del texto'))
  const sizeNames = ['Muy pequeño', 'Pequeño', 'Normal', 'Mediano', 'Grande', 'Muy grande', 'Extra grande']
  const selectedSizeIndex = Math.max(0, APPEARANCE_FONT_SIZES.indexOf(appearance.base_size_px))
  const sizeRow = element('div', 'appearance-size-row')
  const decrease = button('−', 'appearance-size-step', () => {
    const nextSize = APPEARANCE_FONT_SIZES[Math.max(0, APPEARANCE_FONT_SIZES.indexOf(getAppearanceDraft().base_size_px) - 1)]
    setAppearanceDraft({ base_size_px: nextSize })
    current.appearanceNotice = 'Vista previa actualizada. Guarda para conservar este cambio.'
    current.appearanceError = ''
    render(container)
  }, { ariaLabel: 'Disminuir tamaño de texto', disabled: current.appearanceSaving || selectedSizeIndex === 0 })
  const slider = document.createElement('input')
  slider.type = 'range'
  slider.min = '0'
  slider.max = String(APPEARANCE_FONT_SIZES.length - 1)
  slider.step = '1'
  slider.value = String(selectedSizeIndex)
  slider.disabled = current.appearanceSaving
  slider.setAttribute('aria-label', 'Tamaño base del texto')
  const sizeValue = element('output', 'appearance-size-value', `${appearance.base_size_px} px · ${sizeNames[selectedSizeIndex]}`)
  slider.addEventListener('input', () => {
    const size = APPEARANCE_FONT_SIZES[Number(slider.value)]
    setAppearanceDraft({ base_size_px: size })
    sizeValue.value = `${size} px · ${sizeNames[Number(slider.value)]}`
    sizeValue.textContent = sizeValue.value
    current.appearanceNotice = 'Vista previa actualizada. Guarda para conservar este cambio.'
    current.appearanceError = ''
  })
  const increase = button('+', 'appearance-size-step', () => {
    const nextSize = APPEARANCE_FONT_SIZES[Math.min(APPEARANCE_FONT_SIZES.length - 1, APPEARANCE_FONT_SIZES.indexOf(getAppearanceDraft().base_size_px) + 1)]
    setAppearanceDraft({ base_size_px: nextSize })
    current.appearanceNotice = 'Vista previa actualizada. Guarda para conservar este cambio.'
    current.appearanceError = ''
    render(container)
  }, { ariaLabel: 'Aumentar tamaño de texto', disabled: current.appearanceSaving || selectedSizeIndex === APPEARANCE_FONT_SIZES.length - 1 })
  sizeRow.append(decrease, slider, increase, sizeValue)
  sizeSection.append(sizeRow, element('p', 'appearance-help', 'La escala mantiene las proporciones de títulos, navegación, formularios, tablas, indicadores y gráficos.'))
  section.append(sizeSection)

  const advancedSection = element('section', 'advanced-analysis-settings')
  advancedSection.append(
    element('h3', '', 'Análisis Avanzado'),
    element('p', 'appearance-help', 'Elige si quieres mostrar estas áreas en el menú lateral. Esta preferencia solo cambia la navegación; no cambia tus permisos.'),
  )
  const advancedCheckbox = document.createElement('input')
  advancedCheckbox.type = 'checkbox'
  advancedCheckbox.checked = appearance.advanced_analysis_visible
  advancedCheckbox.disabled = current.appearanceSaving
  advancedCheckbox.setAttribute('aria-label', 'Mostrar Consolidación de Datos y módulos avanzados')
  advancedCheckbox.addEventListener('change', () => {
    setAppearanceDraft({ advanced_analysis_visible: advancedCheckbox.checked })
    current.appearanceNotice = 'Vista previa aplicada al menú. Guarda preferencias para conservarla en tu perfil.'
    current.appearanceError = ''
    render(container)
    window.dispatchEvent(new Event('arex:advanced-analysis-visibility-changed'))
  })
  const advancedToggle = element('label', 'advanced-analysis-toggle')
  advancedToggle.append(advancedCheckbox, element('span', '', 'Mostrar Consolidación de Datos y módulos avanzados'))
  advancedSection.append(advancedToggle)
  advancedSection.append(element(
    'p', 'advanced-analysis-modules',
    'Incluye: Vendedores, Edición de datos, Integración de datos, Análisis de ofertas y Presentaciones y reportes.',
  ))
  section.append(advancedSection)

  const preview = element('section', 'appearance-preview')
  preview.append(element('span', 'data-native-eyebrow', 'VISTA PREVIA'), element('h3', '', 'Lectura clara para tu trabajo diario'))
  preview.append(element('p', 'appearance-preview-subtitle', 'Resumen de actividad · Hoy'), element('p', 'appearance-preview-paragraph', 'AREX organiza los datos importantes y mantiene una jerarquía legible en cada módulo.'))
  const previewActions = element('div', 'appearance-preview-controls')
  previewActions.append(button('Acción de ejemplo', 'data-native-button data-native-button--primary', () => {}))
  const previewInput = textInput({ name: 'appearance-preview-input', value: 'Texto de ejemplo', autocomplete: 'off' })
  previewInput.setAttribute('aria-label', 'Campo de ejemplo')
  previewActions.append(field('Campo de entrada', previewInput, 'native-field'))
  preview.append(previewActions)

  const previewGrid = element('div', 'appearance-preview-grid')
  const previewTable = element('div', 'appearance-preview-table-wrap')
  const table = document.createElement('table')
  table.className = 'appearance-preview-table'
  const head = document.createElement('thead')
  const headingRow = document.createElement('tr')
  for (const label of ['Producto', 'Unidades']) {
    const cell = document.createElement('th')
    cell.textContent = label
    headingRow.append(cell)
  }
  head.append(headingRow)
  const body = document.createElement('tbody')
  const row = document.createElement('tr')
  for (const label of ['Producto A', '128']) {
    const cell = document.createElement('td')
    cell.textContent = label
    row.append(cell)
  }
  body.append(row)
  table.append(head, body)
  previewTable.append(table)
  const kpi = element('article', 'appearance-preview-kpi')
  kpi.append(element('span', '', 'VENTAS ACUMULADAS'), element('strong', '', '1.284,50'), element('small', '', 'Últimos 12 períodos'))
  previewGrid.append(previewTable, kpi)
  preview.append(previewGrid)
  section.append(preview)

  if (current.appearanceError) section.append(feedback('error', current.appearanceError))
  if (current.appearanceNotice) section.append(feedback('info', current.appearanceNotice))
  const actions = element('div', 'appearance-actions')
  actions.append(
    button(current.appearanceSaving ? 'Guardando…' : 'Guardar preferencias', 'data-native-button data-native-button--primary', () => {
      void persistAppearance(current, container, getAppearanceDraft(), 'Preferencias de apariencia guardadas en tu perfil.')
    }, { disabled: current.appearanceSaving }),
    button('Restablecer predeterminados', 'data-native-button data-native-button--outline', () => {
      setAppearanceDraft(DEFAULT_APPEARANCE)
      void persistAppearance(current, container, DEFAULT_APPEARANCE, 'Se guardaron los valores predeterminados.')
    }, { disabled: current.appearanceSaving }),
  )
  section.append(actions)
  return section
}

function render(container) {
  const current = state
  container.replaceChildren()
  const header = element('header', 'data-native-heading')
  header.append(element('p', 'data-native-eyebrow', 'AREX 2.0 · CONFIGURACIÓN DE ANÁLISIS'), element('h1', '', 'Configuraciones'), element('p', '', 'Personaliza la apariencia y ajusta parámetros de Proyectado y conexiones de bases de datos.'))
  container.append(header)
  container.append(renderArexProviders(current.accessToken))
  container.append(renderAppearanceSettings(current, container))

  const context = element('section', 'data-native-card projected-settings-context')
  const companySelect = selectInput('company', [
    { value: '', label: 'Selecciona una empresa' },
    ...current.companies.map((company) => ({ value: company.id, label: companyLabel(company) })),
  ], current.companyId)
  companySelect.disabled = current.loading || current.saving || !current.companies.length
  companySelect.addEventListener('change', () => { void changeCompany(container, companySelect.value) })
  context.append(field('Empresa activa', companySelect, 'native-field'))
  const source = current.source ?? getActiveDataset()
  const sourceMatchesCompany = !source?.company_id || source.company_id === current.companyId
  context.append(element('p', 'projected-settings-source', source?.dataset_id
    ? `Fuente: ${source.filename}${source.selected_sheet ? ` · Hoja ${source.selected_sheet}` : ''} · ${Number(source.rows ?? 0).toLocaleString('es')} registros · ${source.columns?.length ?? current.columns.length} columnas`
    : 'No hay una fuente activa; abre Datos Lineal para cargar un archivo.'))
  if (source?.dataset_id && !sourceMatchesCompany) context.append(feedback('info', 'La fuente activa está asociada con otra empresa. Selecciona o carga una fuente para esta empresa antes de configurar su mapeo.'))
  if (current.lastRun) {
    const when = current.lastRun.calculated_at ? new Date(current.lastRun.calculated_at).toLocaleString('es') : 'fecha no disponible'
    const summary = current.lastRun.summary ?? {}
    context.append(element('p', 'projected-settings-source', `Último cálculo registrado: ${when} · ${Number(summary.items_analyzed ?? 0).toLocaleString('es')} artículos · ${Number(summary.suggested_units ?? 0).toLocaleString('es')} unidades sugeridas.`))
  }
  if (source?.dataset_id && sourceMatchesCompany) context.append(button('Volver a detectar columnas', 'data-native-button data-native-button--outline', () => { void detectAutomatically(container) }, { disabled: current.loading || current.saving }))
  container.append(context)
  container.append(renderDatabaseConnections(current, container))

  if (current.error) container.append(feedback('error', current.error))
  if (current.notice) container.append(feedback('info', current.notice))
  if (current.loading && !current.initialized) {
    container.append(feedback('info', 'Cargando empresas, fuente y configuración…'))
    return
  }
  container.append(renderMapping(current, container), renderParameters(current, container))
  const actions = element('div', 'projected-settings-actions')
  actions.append(button(current.saving ? 'Guardando…' : 'Guardar configuración', 'data-native-button', () => { void saveSettings(container) }, { disabled: current.loading || current.saving || !current.companyId }))
  container.append(actions)
}

export function renderConfigurations(container, accessToken) {
  if (state.accessToken && state.accessToken !== accessToken) state = emptyState()
  state.accessToken = accessToken
  const activeSource = getActiveDataset()
  const sourceId = activeSource && (!activeSource.company_id || !state.companyId || activeSource.company_id === state.companyId)
    ? activeSource.dataset_id
    : ''
  if (state.initialized && sourceId !== state.datasetId && !state.loading) {
    state.loading = true
    void loadCompanySettings(state).catch((error) => { if (state.accessToken === accessToken) state.error = error.message })
      .finally(() => { if (state.accessToken === accessToken) { state.loading = false; render(container) } })
  }
  render(container)
  if (!state.initialized && !state.loading) void initialize(container, state)
}

export function disposeConfigurations() {
  state = emptyState()
}

function renderAgentCapabilities(token) {
  const section = element('section', 'arex-gemini-body arex-capabilities')
  const company = getActiveCompanyId()
  const api = '/api/v1/arex/configuration/capabilities' + (company ? '?company_id=' + encodeURIComponent(company) : '')
  const groups = [
    ['Proyectado', 'M3 5h18v14H3z M3 10h18 M9 10v9 M3 14.5h18', [
      ['query', 'Consultar artículos'], ['add', 'Agregar artículos'], ['edit', 'Editar artículos'],
      ['bulk', 'Aplicar cambios masivos'], ['delete', 'Eliminar artículos'],
    ]],
    ['Dashboard y voz', 'M3 4v16h18 M7 16v-4 M12 16V7 M17 16v-6', [
      ['navigate', 'Navegar automáticamente'], ['filters', 'Aplicar y quitar filtros'],
      ['forecast', 'Ejecutar pronósticos de ventas'], ['voice', 'Operar por voz'],
    ]],
    ['Seguridad y registro', 'M12 3 4 6v5q0 6 8 10 8-4 8-10V6z M8.5 12l2.5 2.5 4.5-5', [
      ['confirm_all', 'Confirmar todas las modificaciones', 'Obligatorio en pantalla para cada propuesta.'],
      ['history', 'Registrar historial de operaciones', 'Conserva los cambios y las consultas de AREX.'],
    ]],
  ]
  const header = element('div', 'cap-header')
  const title = element('div')
  title.append(element('h3', '', 'Capacidades del agente'), element('p', '', company
    ? 'Empresa activa · Se respetan los permisos de cada usuario.' : 'Ámbito personal · Solo para tu cuenta.'))
  const badge = element('span', 'cap-badge', 'Consultando permisos…')
  header.append(title, badge)
  section.append(header)
  const status = element('span', 'cap-status')
  status.setAttribute('role', 'status')
  void requestApi(api, { token }).then(({ editable, options, revision, storage }) => {
    if (company !== getActiveCompanyId()) return
    if (!options || groups.some(([, , items]) => items.some(([key]) => typeof options[key] !== 'boolean'))) {
      throw new Error('La API no devolvió todas las capacidades. Actualiza el servidor.')
    }
    badge.dataset.storage = storage
    badge.textContent = storage === 'supabase' ? 'Supabase' : 'Memoria temporal'
    badge.title = storage === 'supabase' ? 'Se conserva al reiniciar.' : 'Se restablece al reiniciar el servidor.'
    const grid = element('div', 'cap-grid')
    const footer = element('div', 'cap-footer')
    const fields = new Map()
    options.confirm_all = true
    let saved = { ...options }
    const reset = button('Descartar cambios', 'data-native-button data-native-button--outline', () => {
      for (const [key, input] of fields) input.checked = options[key] = saved[key]
      refresh()
    })
    const save = button('Guardar capacidades', 'data-native-button cap-save', async () => {
      if (company !== getActiveCompanyId()) return
      grid.inert = true
      save.disabled = reset.disabled = true
      status.textContent = 'Guardando…'
      try {
        const suffix = (company ? '&' : '?') + 'revision=' + revision
        const result = await requestApi(api + suffix, { token, method: 'PUT', body: options })
        revision = result.revision
        saved = { ...result.options }
        refresh()
        status.textContent = storage === 'supabase' ? 'Capacidades actualizadas en Supabase.' : 'Capacidades actualizadas hasta reiniciar el servidor.'
        status.dataset.state = 'success'
      } catch (error) {
        refresh()
        status.textContent = error.message
        status.dataset.state = 'error'
      } finally { grid.inert = false }
    })
    function refresh() {
      const dirty = [...fields.keys()].filter(key => options[key] !== saved[key]).length
      save.disabled = !dirty
      reset.hidden = !dirty
      reset.disabled = !dirty
      status.dataset.state = dirty ? 'pending' : ''
      status.textContent = !editable ? 'Solo lectura · Contacta con el administrador para cambiar los permisos.'
        : dirty ? (dirty === 1 ? '1 cambio pendiente' : dirty + ' cambios pendientes')
          : storage === 'supabase' ? 'Los ajustes se conservan al reiniciar.' : 'Los ajustes se restablecen al reiniciar el servidor.'
      for (const group of grid.children) {
        const inputs = group.querySelectorAll('input')
        group.querySelector('small').textContent = group.querySelectorAll('input:checked').length + ' de ' + inputs.length
      }
    }
    for (const [heading, path, items] of groups) {
      const group = element('section', 'cap-group')
      const head = element('div', 'cap-group-title')
      const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
      icon.setAttribute('viewBox', '0 0 24 24')
      icon.setAttribute('aria-hidden', 'true')
      const stroke = document.createElementNS(icon.namespaceURI, 'path')
      stroke.setAttribute('d', path)
      icon.append(stroke)
      head.append(icon, element('h4', '', heading), element('small'))
      group.append(head)
      for (const [name, label, note] of items) {
        const row = element('label', 'cap-option')
        const copy = element('span', '', label)
        if (note) copy.append(element('span', 'cap-note', note))
        const input = document.createElement('input')
        input.type = 'checkbox'
        input.setAttribute('role', 'switch')
        input.setAttribute('aria-label', label)
        input.checked = name === "confirm_all" || options[name]
        input.disabled = name === "confirm_all" || !editable
        input.addEventListener('change', () => { options[name] = input.checked; refresh() })
        fields.set(name, input)
        row.append(copy, input)
        group.append(row)
      }
      grid.append(group)
    }
    footer.append(status)
    if (editable) footer.append(reset, save)
    section.append(grid, footer)
    refresh()
    const history = element('details')
    history.append(element('summary', '', 'Mi historial de operaciones'))
    const list = element('ol')
    history.append(list)
    history.addEventListener('toggle', async () => {
      if (!history.open || company !== getActiveCompanyId()) return
      list.textContent = 'Consultando…'
      try {
        const events = await requestApi('/api/v1/arex/history' + (company ? '?company_id=' + encodeURIComponent(company) : ''), { token })
        if (company !== getActiveCompanyId()) return
        list.replaceChildren()
        if (!events.length) list.textContent = 'Sin operaciones registradas.'
        for (const item of events) {
          const states = { applied: 'Aplicada', completed: 'Completada', failed: 'Fallida', pending: 'Pendiente',
            cancelled: 'Cancelada', expired: 'Vencida', evicted: 'Retirada' }
          const label = [new Date(item.at).toLocaleString('es'), (item.tool || item.operation).replaceAll('_', ' '),
            states[item.status] ?? item.status]
          if (item.rows != null) label.push(item.rows + ' filas')
          const row = element('li', '', label.join(' · '))
          if (item.instruction) row.append(element('p', '', item.instruction))
          list.append(row)
        }
      } catch (error) { list.textContent = error.message }
    })
    section.append(history)
  }).catch(error => {
    badge.textContent = 'Sin conexión'
    status.dataset.state = 'error'
    section.append(status)
    status.textContent = error.status === 404
      ? 'La API conectada no incluye la ruta de capacidades. Actualiza o reinicia el servidor FastAPI.'
      : error.message
  })
  return section
}

function renderArexProviders(token) {
  const card = element('section', 'data-native-card arex-gemini-settings')
  const panel = element('div', 'arex-gemini-accordion')
  const body = element('div', 'arex-gemini-body')
  const status = element('p', 'arex-gemini-status', 'Consultando proveedores…')
  const connections = element('div')
  const preferences = element('div')
  const autonomyPanel = element('section', 'arex-autonomy')
  const api = '/api/v1/arex/configuration'
  const names = { gemini: 'Google Gemini', openai: 'OpenAI', claude: 'Claude (Anthropic)' }
  const options = Object.entries(names).map(([value, label]) => ({ value, label }))
  const provider = selectInput('arex-key-provider', [{ value: 'auto', label: 'Detectar por la clave' }, ...options], 'auto')
  provider.setAttribute('aria-label', 'Proveedor de la nueva clave')
  const providerField = field('Proveedor de la nueva clave', provider)
  providerField.firstElementChild.hidden = true
  const key = textInput({ name: 'arex-api-key', type: 'password', placeholder: 'Pega aquí tu API Key',
    autocomplete: 'new-password', maxLength: 512 })
  key.spellcheck = false
  key.setAttribute('aria-label', 'API Key de AREX')
  const wrap = element('div', 'arex-gemini-key-wrap')
  wrap.append(key)
  const hint = element('p', 'projected-settings-source')
  function preview() {
    const value = key.value.trim()
    const detected = value.startsWith('sk-ant-') ? 'claude' : value.startsWith('sk-') ? 'openai'
      : /^(AIza|AQ\.)/.test(value) ? 'gemini' : ''
    hint.textContent = detected ? 'Formato detectado · ' + names[detected]
      : 'La prueba solo se envía al proveedor detectado o seleccionado.'
  }
  key.addEventListener('input', preview)
  preview()

  let autonomyRevision = 0
  let autonomyState = null
  let consentPending = false
  let autonomyConfig = null

  function paintAutonomy(config, authorization, companyId) {
    autonomyPanel.replaceChildren(
      element('h3', '', 'Autonomía del asistente'),
      element('p', 'arex-autonomy-description', 'AREX prioriza las herramientas locales y usa el proveedor personal solo para interpretar solicitudes semánticas abiertas. Los cálculos y consultas se ejecutan en el backend.'),
    )
    const currentProvider = config.providers?.[config.provider]
    const currentModel = currentProvider?.model || config.model || 'Modelo no seleccionado'
    autonomyPanel.append(element('p', 'arex-autonomy-provider',
      `Proveedor: ${currentProvider?.label || names[config.provider] || config.provider} · Modelo: ${currentModel}`))
    autonomyPanel.append(element('p', 'arex-autonomy-key-state', authorization?.personal_key_configured
      ? 'API Key personal disponible en esta sesión del servidor; no se guarda en la autorización.'
      : 'API Key personal no disponible. Configúrala y pruébala antes de autorizar.'))
    const details = document.createElement('details')
    details.append(element('summary', '', 'Revisar el alcance de la autorización'))
    details.append(element('p', '', 'La planificación autorizada se limita a consultas semánticas: puede enviar tu pregunta, metadatos de esquema y el contexto analítico estructurado de esta conversación (medidas, dimensiones, filtros y períodos).'))
    details.append(element('p', '', 'No se envían filas, valores de celdas, API Keys ni audio por esta autorización. La autorización de planificación no habilita transcripción de voz, escrituras, transformaciones destructivas, publicación ni administración.'))
    autonomyPanel.append(details)

    const autonomyStatus = element('p', 'arex-gemini-status')
    autonomyStatus.setAttribute('role', 'status')
    const enabled = document.createElement('input')
    enabled.type = 'checkbox'
    enabled.checked = authorization?.authorized === true || consentPending
    enabled.setAttribute('role', 'switch')
    enabled.setAttribute('aria-label', 'Activar planificación inteligente')
    enabled.disabled = !authorization?.gate_enabled
      || (!authorization?.personal_key_configured && !authorization?.authorized)
    const enabledLabel = element('label', 'arex-autonomy-toggle')
    enabledLabel.append(enabled, element('span', '', 'Activar planificación inteligente'))
    autonomyPanel.append(enabledLabel)

    if (!authorization?.gate_enabled) {
      autonomyStatus.textContent = 'F6 está desactivado; la planificación semántica solo se habilita en el perfil local de desarrollo.'
      autonomyStatus.dataset.state = 'info'
      consentPending = false
    } else if (authorization?.status === 'authorized') {
      autonomyStatus.textContent = authorization.personal_key_configured
        ? `Autorización vigente desde ${authorization.granted_at || 'la fecha registrada'} para ${authorization.provider} · ${authorization.model}.`
        : 'La autorización está guardada, pero debes configurar de nuevo tu API Key personal en esta sesión del servidor.'
      autonomyStatus.dataset.state = authorization.personal_key_configured ? 'success' : 'info'
      consentPending = false
    } else if (authorization?.status === 'renew_consent') {
      autonomyStatus.textContent = 'Cambió el proveedor, modelo o alcance autorizado. Revisa y acepta de nuevo las condiciones vigentes.'
      autonomyStatus.dataset.state = 'info'
    } else {
      autonomyStatus.textContent = authorization?.personal_key_configured
        ? 'Planificación inteligente desactivada. Actívala para revisar y aceptar el alcance una sola vez.'
        : 'Primero configura y valida una API Key personal para el proveedor seleccionado.'
      autonomyStatus.dataset.state = 'info'
    }
    autonomyPanel.append(autonomyStatus)

    let consent = null
    let save = null
    if (consentPending && authorization?.authorized !== true) {
      consent = document.createElement('input')
      consent.type = 'checkbox'
      consent.checked = false
      consent.setAttribute('aria-label', 'Acepto el alcance de planificación de AREX')
      const consentLabel = element('label', 'arex-autonomy-consent')
      consentLabel.append(consent, element('span', '', 'Autorizo permanentemente este alcance para esta empresa, proveedor y modelo, hasta que lo revoque o cambien las condiciones.'))
      save = button('Guardar autorización', 'data-native-button data-native-button--outline', () => {
        if (!consent.checked || !authorization?.personal_key_configured) return
        void saveAutonomy(config, companyId, true, true)
      })
      save.disabled = !consent.checked || !authorization?.personal_key_configured || !authorization?.gate_enabled
      consent.addEventListener('change', () => {
        save.disabled = !consent.checked || !authorization?.personal_key_configured || !authorization?.gate_enabled
      })
      autonomyPanel.append(consentLabel, save)
    }

    enabled.addEventListener('change', () => {
      if (enabled.checked) {
        if (authorization?.authorized) return
        consentPending = true
        paintAutonomy(config, authorization, companyId)
      } else if (authorization?.authorized) {
        if (window.confirm('¿Revocar ahora la autorización persistente de planificación para esta empresa?')) {
          void saveAutonomy(config, companyId, false, false)
        } else {
          paintAutonomy(config, authorization, companyId)
        }
      } else {
        consentPending = false
        paintAutonomy(config, authorization, companyId)
      }
    })
    if (authorization?.authorized) {
      autonomyPanel.append(button('Revocar autorización', 'data-native-button data-native-button--outline', () => {
        if (window.confirm('¿Revocar ahora la autorización persistente de planificación para esta empresa?')) {
          void saveAutonomy(config, companyId, false, false)
        }
      }))
    }
  }

  async function renderAutonomy(config) {
    const revision = ++autonomyRevision
    const companyId = getActiveCompanyId()
    if (!companyId) {
      autonomyPanel.replaceChildren(element('h3', '', 'Autonomía del asistente'),
        element('p', 'arex-gemini-status', 'Selecciona una empresa activa para consultar o configurar su autorización.'))
      return
    }
    autonomyPanel.replaceChildren(element('h3', '', 'Autonomía del asistente'),
      element('p', 'arex-gemini-status', 'Consultando autorización de esta empresa…'))
    try {
      const authorization = await requestApi(`${api}/autonomy?company_id=${encodeURIComponent(companyId)}`, { token })
      if (revision !== autonomyRevision) return
      autonomyState = authorization
      consentPending = false
      paintAutonomy(config, authorization, companyId)
    } catch (error) {
      if (revision !== autonomyRevision) return
      autonomyPanel.replaceChildren(element('h3', '', 'Autonomía del asistente'),
        element('p', 'arex-gemini-status', error.message || 'No se pudo consultar la autorización de AREX.'))
    }
  }

  arexAutonomyPanels.add({
    panel: autonomyPanel,
    refresh: () => { if (autonomyConfig) void renderAutonomy(autonomyConfig) },
  })

  async function saveAutonomy(config, companyId, enabled, explicitConsent) {
    autonomyPanel.inert = true
    try {
      const authorization = await requestApi(`${api}/autonomy`, {
        method: 'PUT', token,
        body: { company_id: companyId, enabled, explicit_consent: explicitConsent, consent_version: 'arex-planning-v1' },
      })
      autonomyState = authorization
      consentPending = false
      window.dispatchEvent(new Event('arex:gemini-config-changed'))
      paintAutonomy(config, authorization, companyId)
    } catch (error) {
      consentPending = enabled
      paintAutonomy(config, autonomyState, companyId)
      const message = element('p', 'arex-gemini-status', error.message || 'No se pudo actualizar la autorización de AREX.')
      message.dataset.state = 'error'
      autonomyPanel.append(message)
    } finally {
      autonomyPanel.inert = false
    }
  }

  function show(config) {
    autonomyConfig = config
    const available = options.filter(o => config.providers[o.value].configured)
    connections.replaceChildren()
    for (const { value } of options) {
      const info = config.providers[value]
      if (info.user_key) {
        const row = element('div', 'arex-gemini-actions')
        row.append(button('Quitar clave de ' + info.label, 'data-native-button data-native-button--outline',
          () => update('/session-key?provider=' + value, 'DELETE')))
        connections.append(row)
      }
    }
    preferences.replaceChildren()
    if (!available.length) {
      void renderAutonomy(config)
      return
    }
    const primary = selectInput('arex-provider', available, config.provider,
      config.configured ? {} : { placeholder: 'Selecciona un proveedor' })
    const model = selectInput('arex-model', [], '')
    const fallback = selectInput('arex-fallback', [{ value: '', label: 'Desactivado' }, ...available], config.fallback || '')
    const voice = selectInput('arex-voice', [{ value: '', label: 'Usar el principal si admite audio' },
      ...available.filter(o => o.value !== 'claude')], config.voice || '')
    function sync() {
      const selected = config.providers[primary.value]
      model.replaceChildren(...(selected?.models ?? []).map(name => new Option(name, name)))
      model.value = selected?.model ?? ''
      for (const option of fallback.options) option.disabled = !!option.value && option.value === primary.value
      if (fallback.value === primary.value) fallback.value = ''
      save.disabled = !primary.value
      voice.options[0].textContent = primary.value === 'claude' ? 'Sin transcripción' : 'Usar el principal'
    }
    const save = button('Aplicar selección', 'data-native-button data-native-button--outline', () => {
      if (primary.value) update('/preferences', 'POST', {
        provider: primary.value, model: model.value || null, fallback: fallback.value || null, voice: voice.value || null,
      })
    })
    primary.addEventListener('change', sync)
    sync()
    preferences.append(field('Proveedor principal', primary), field('Modelo', model), field('Respaldo automático', fallback),
      field('Transcripción de voz', voice),
      element('p', 'projected-settings-source', 'El consentimiento de planificación se limita al proveedor principal y no autoriza el respaldo automático ni el envío de audio. La transcripción de voz mantiene su configuración y controles separados. Claude necesita Gemini u OpenAI para transcribir.'),
      save)
    void renderAutonomy(config)
  }

  async function update(path = '', method = 'GET', payload) {
    body.inert = true
    status.dataset.state = 'info'
    status.textContent = path === '/test' ? 'Validando la clave…' : 'Consultando configuración…'
    try {
      const result = path
        ? await requestApi(api + path, { method, token, body: payload })
        : await loadArexProviderConfig(token)
      if (result.ok === false) throw new Error(result.detail)
      if (path) {
        key.value = ''
        key.type = 'password'
        preview()
        window.dispatchEvent(new Event('arex:gemini-config-changed'))
      }
      const config = result.providers ? result : await loadArexProviderConfig(token, Boolean(path))
      if (result.providers) cacheArexProviderConfig(token, config)
      show(config)
      status.textContent = [result.detail, config.configured ? 'Activo · ' + config.label : 'Selecciona un proveedor configurado.'].filter(Boolean).join(' ')
      status.dataset.state = config.configured ? 'success' : 'info'
    } catch (error) {
      status.textContent = error.message || 'No se pudo configurar AREX.'
      status.dataset.state = 'error'
    } finally {
      body.inert = false
    }
  }
  const check = button('Guardar y probar API Key', 'data-native-button data-native-button--outline', () => {
    if (!key.value.trim()) return key.focus()
    const api_key = key.value.trim()
    key.value = ''
    preview()
    update('/test', 'POST', { provider: provider.value, api_key })
  })
  body.append(status, connections, preferences, providerField, wrap, hint, check, autonomyPanel,
    element('p', 'projected-settings-source', 'Las claves personales y preferencias se guardan en la memoria del servidor para tu usuario hasta que se reinicie.'))
  panel.append(element('div', 'arex-gemini-heading', 'Agente AREX · Proveedores de IA'), body)
  card.append(panel, renderAgentCapabilities(token))
  if (arexProviderConfigToken === token && arexProviderConfig) {
    show(arexProviderConfig)
    status.textContent = arexProviderConfig.configured
      ? 'Activo · ' + arexProviderConfig.label
      : 'Selecciona un proveedor configurado.'
    status.dataset.state = arexProviderConfig.configured ? 'success' : 'info'
  } else {
    void update()
  }
  return card
}
