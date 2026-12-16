export interface HealthResponse {
  status: string
  service: string
  version: string
}

export interface DataPreviewResponse {
  dataset_id: string
  filename: string
  rows: number
  columns: string[]
  mapping: Record<string, string | null>
  preview: Array<Record<string, unknown>>
  sheets: string[]
  selected_sheet: string | null
  header_row: number
  preview_limit: number
}

export interface DataQueryResponse {
  records: Array<Record<string, unknown>>
  total_rows: number
  page: number
  page_size: number
  total_pages: number
  search: string
}

export type DataEditOperation =
  | 'separar_por_delimitador'
  | 'convertir_tipo'
  | 'concatenar_columnas'
  | 'eliminar_duplicados'
  | 'limpiar_espacios'
  | 'eliminar_filas_vacias'
  | 'eliminar_columnas_vacias'
  | 'reemplazar_valores'
  | 'eliminar_columnas'
  | 'renombrar_columna'
  | 'gestionar_nulos'

export interface DataEditorResponse {
  dataset_id: string
  filename: string
  rows: Array<Record<string, unknown>>
  columns: string[]
  total_rows: number
  page: number
  page_size: number
  total_pages: number
  search: string
  original_rows: number
  history: Array<{
    fecha: string
    operacion: string
    columnas: string[]
    filas_afectadas: number
    resultado: string
  }>
  can_undo: boolean
  changes_pending: boolean
  version: number
  last_summary: string | null
}

export interface DashboardSummaryResponse {
  filename: string
  rows: number
  columns: string[]
  mapping: Record<string, string | null>
  summary: Record<string, number>
  stock_distribution: Record<string, number>
  sheets: string[]
  selected_sheet: string | null
  header_row: number
}

export interface RelatedConnection {
  connection_id: string
  motor: string
  label: string
}

export interface LiveAnalysisRequest {
  source_type: 'dataset' | 'sql'
  dataset_id?: string
  connection_id?: string
  schema?: string | null
  table?: string
  date_column?: string
  article_column?: string
  quantity_column?: string
  umbral_pico: number
  ventana_dias: 7 | 14 | 30 | 60 | 90
  dias_cobertura: number
}

export interface LiveAnalysisResponse {
  source: string
  source_type: 'dataset' | 'sql'
  source_rows: number
  more_rows_available: boolean
  columns: string[]
  fields: { date: string; article: string; quantity: string }
  summary: {
    filas_ventas: number
    articulos: number
    unidades: number
    ultima_venta: string
    periodo_dias: number
    picos: number
    baja_rotacion: number
  }
  daily_series: Array<{ date: string; units: number }>
  trends: Array<Record<string, unknown>>
  low_rotation: Array<Record<string, unknown>>
  peaks: Array<Record<string, unknown>>
  purchase_zone: Array<Record<string, unknown>>
  signature: string
  limits: { sql_rows: number; result_rows: number; chart_days: number }
}

export interface ProjectedConfig {
  agrupar: boolean
  consolidar_equivalentes: boolean
  usar_efectividad: boolean
  efectividad_min: number
  usar_pendiente: boolean
  usar_abc: boolean
  abc_base: 'Unidades vendidas' | 'Rentabilidad'
  abc_origen: 'Calculada por Arex' | 'Sistema'
  hist: 3 | 6 | 12 | 18 | 24
  ventas_ultimo: string | null
  ventas_actual: string | null
  seguridad: number
  servicio: number
  leadtime: number
  usar_maximo: boolean
  transito_en_stock: boolean
}

export interface ProjectedRequest {
  source_type: 'dataset' | 'sql'
  dataset_id?: string
  connection_id?: string
  schema?: string | null
  table?: string
  mapping: Record<string, string | null>
  config: ProjectedConfig
}

export interface ProjectedSqlInspection {
  table: string
  schema: string | null
  columns: string[]
  mapping: Record<string, string | null>
}

export interface ProjectedCalculationResponse {
  result_id: string
  source: string
  source_type: 'dataset' | 'sql'
  source_rows: number
  more_rows_available: boolean
  columns: string[]
  summary: {
    items_analyzed: number
    items_to_buy: number
    suggested_units: number
    low_effectiveness: number
  }
  warnings: string[]
}

export interface ProjectedQueryResponse {
  records: Array<Record<string, unknown>>
  columns: string[]
  total_rows: number
  page: number
  page_size: number
  total_pages: number
  search: string
  only_purchase: boolean
  filter_options: { marca: string[]; categoria_abc: string[]; familia: string[] }
}

export type SellersBlock = 'comercial' | 'proveedores'

export interface SellersField {
  key: string
  label: string
  type: string
  level: string
}

export interface SellersMappingResponse {
  block: SellersBlock
  mapping: Record<string, string | null>
  fields: SellersField[]
}

export interface SellersAnalyzeRequest {
  block: SellersBlock
  source_type: 'dataset' | 'sql'
  dataset_id?: string
  connection_id?: string
  schema?: string | null
  table?: string
  mapping: Record<string, string | null>
  historical_units_m12?: string | null
  historical_units_m1?: string | null
  historical_sales_m12?: string | null
  historical_sales_m1?: string | null
}

export interface SellersAnalysisResponse {
  block: SellersBlock
  source_type: 'dataset' | 'sql'
  source: string
  rows: number
  more_rows_available: boolean
  columns: string[]
  mapping: Record<string, string | null>
  validation: {
    faltantes_obligatorios: string[]
    columnas_ausentes: string[]
    conflictos_columnas: Array<{ columna: string; campos: string[] }>
    tipos_invalidos: Array<{ campo: string; esperado: string; columna: string }>
    porcentaje_nulos: Record<string, number | null>
  }
  indicators: Array<{ indicador: string; habilitado: boolean; motivo: string }>
  warnings: string[]
  commercial?: {
    metrics: {
      units_total: number | null
      units_average: number | null
      units_coverage: number
      sales_total: number | null
      sales_average: number | null
      sales_coverage: number
    }
    monthly: Array<{ month: string; units: number | null; net_sales: number | null }>
    ranking: Array<Record<string, unknown>>
  }
  suppliers?: {
    metrics: {
      purchases_total: number | null
      units_total: number | null
      active_suppliers: number
    }
    ranking: Array<Record<string, unknown>>
  }
}

export type ReportDepth = 'Ejecutiva' | 'Analítica' | 'Detallada'

export type ReportTemplateId =
  | 'executive_board'
  | 'bi_study'
  | 'procurement_strategy'
  | 'inventory_intelligence'
  | 'strategic_research'

export type IntegrationMethod = 'left' | 'inner' | 'outer'
export type IntegrationDuplicatePolicy = 'all' | 'first' | 'last'

export interface IntegrationSource {
  source_id: string
  filename: string
  sheets: string[]
  sheet: string | null
  header_row: number
  rows: number
  columns: string[]
  preview: Array<Record<string, unknown>>
}

export interface IntegrationSession {
  integration_id: string
  sources: IntegrationSource[]
}

export interface IntegrationConnector {
  principal_column: string
  source_column: string
}

export interface IntegrationSourceConfig {
  source_id: string
  connectors: IntegrationConnector[]
  columns: string[]
  duplicate_policy: IntegrationDuplicatePolicy
}

export interface IntegrationOperationRequest {
  principal_source_id: string
  method: IntegrationMethod
  normalize: boolean
  sources: IntegrationSourceConfig[]
}

export interface IntegrationDiagnostic {
  source_id: string
  archivo: string
  coincidencias_principal: number
  sin_coincidencia_principal: number
  sin_coincidencia_secundaria: number
  porcentaje_coincidencia: number
  grupos_duplicados: number
  celdas_conector_vacias: number
  filas_estimadas: number
  tipos_incompatibles: Array<Record<string, string>>
}

export interface IntegrationAnalysisResponse {
  diagnostics: IntegrationDiagnostic[]
}

export interface IntegrationResultResponse {
  rows: number
  columns: string[]
  page: number
  page_size: number
  total_pages: number
  records: Array<Record<string, unknown>>
  filename: string
  method: IntegrationMethod
}

export interface ExecutiveReportRequest {
  dataset_id: string
  company: string
  project: string
  responsible: string
  objective: string
  depth: ReportDepth
  template_id: ReportTemplateId
  include_annexes: boolean
}

export interface RelatedRelation {
  id: string
  esq_o: string | null
  tab_o: string
  cols_o: string[]
  esq_d: string | null
  tab_d: string
  cols_d: string[]
  origen: 'declarada' | 'manual' | 'sugerida'
  card: 'N:1' | '1:1' | 'N:N'
  nombre: string
}

export interface RelatedCatalog {
  connection_id: string
  motor: string
  label: string
  schema: string | null
  schemas: string[]
  tables: Array<{ name: string; kind: 'table' | 'view' }>
  relations: RelatedRelation[]
  foreign_key_error: string | null
  table_count: number
  declared_count: number
  manual_count: number
}

export interface RelatedColumn {
  Columna: string
  'Tipo de dato': string
  'Acepta nulos': boolean | null
  'Clave primaria': boolean
}

export interface RelatedRowsResponse {
  table: string
  schema: string | null
  records: Array<Record<string, unknown>>
  columns: string[]
  total_rows: number
  page: number
  page_size: number
  total_pages: number
  search: string
}

export interface RelatedJoinPreviewResponse {
  table: string
  records: Array<Record<string, unknown>>
  columns: string[]
  preview_limit: number
  total_rows: number
  base_rows: number
  sql: string
  row_limit: number
}

const configuredBaseUrl = import.meta.env.VITE_API_BASE_URL || ''
const apiBaseUrl = configuredBaseUrl.replace(/\/$/, '')

export interface ArexChatMessage {
  role: 'user' | 'assistant'
  content: string
}

async function requestRelatedTables<T>(
  path: string,
  accessToken: string,
  options: { method?: 'GET' | 'POST' | 'PATCH' | 'DELETE'; body?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  const response = await fetch(`${apiBaseUrl}${path}`, {
    method: options.method ?? 'GET',
    headers: {
      Accept: 'application/json',
      Authorization: `Bearer ${accessToken}`,
      ...(options.body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    ...(options.body === undefined ? {} : { body: JSON.stringify(options.body) }),
    signal: options.signal,
  })

  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: unknown }
    const message = typeof body.detail === 'string' ? body.detail : `La API respondió con estado ${response.status}.`
    throw new Error(message)
  }

  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

export async function streamArexChat(
  message: string,
  history: ArexChatMessage[],
  accessToken: string,
  onText: (text: string) => void,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(`${apiBaseUrl}/api/v1/arex/chat/stream`, {
    method: 'POST',
    headers: {
      Accept: 'text/event-stream',
      Authorization: `Bearer ${accessToken}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ message, history: history.slice(-8) }),
    signal,
  })

  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: unknown }
    const detail = typeof body.detail === 'string' ? body.detail : `La API respondió con estado ${response.status}.`
    throw new Error(detail)
  }
  if (!response.body) throw new Error('El navegador no pudo abrir el flujo de respuesta de Arex.')

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let completed = false

  const consumeEvent = (event: string) => {
    const data = event.split(/\r?\n/).find((line) => line.startsWith('data: '))?.slice(6)
    if (!data) return
    let payload: { text?: unknown; error?: unknown; done?: unknown }
    try {
      payload = JSON.parse(data) as typeof payload
    } catch {
      throw new Error('Arex devolvió un fragmento de respuesta no válido.')
    }
    if (typeof payload.error === 'string') throw new Error(payload.error)
    if (typeof payload.text === 'string') onText(payload.text)
    if (payload.done === true) completed = true
  }

  try {
    while (true) {
      const { value, done } = await reader.read()
      buffer += decoder.decode(value, { stream: !done })
      const events = buffer.split(/\r?\n\r?\n/)
      buffer = events.pop() ?? ''
      events.forEach(consumeEvent)
      if (done) break
    }
    if (buffer.trim()) consumeEvent(buffer)
  } finally {
    reader.releaseLock()
  }

  if (!completed) throw new Error('La respuesta de Arex se interrumpió antes de completarse.')
}

export function listRelatedConnections(accessToken: string): Promise<RelatedConnection[]> {
  return requestRelatedTables('/api/v1/related-tables/connections', accessToken)
}

export function connectRelatedDatabase(
  accessToken: string,
  connection: { motor: string; host: string; port: number; database: string; username: string; password: string; extra: string },
): Promise<RelatedConnection> {
  return requestRelatedTables('/api/v1/related-tables/connections', accessToken, { method: 'POST', body: connection })
}

export function closeRelatedConnection(connectionId: string, accessToken: string): Promise<void> {
  return requestRelatedTables(`/api/v1/related-tables/connections/${encodeURIComponent(connectionId)}`, accessToken, { method: 'DELETE' })
}

export function getRelatedCatalog(
  connectionId: string,
  accessToken: string,
  schema: string,
  signal?: AbortSignal,
): Promise<RelatedCatalog> {
  const query = schema ? `?schema=${encodeURIComponent(schema)}` : ''
  return requestRelatedTables(
    `/api/v1/related-tables/connections/${encodeURIComponent(connectionId)}/catalog${query}`,
    accessToken,
    { signal },
  )
}

export function refreshRelatedCatalog(
  connectionId: string,
  accessToken: string,
  schema: string,
): Promise<RelatedCatalog> {
  const query = schema ? `?schema=${encodeURIComponent(schema)}` : ''
  return requestRelatedTables(
    `/api/v1/related-tables/connections/${encodeURIComponent(connectionId)}/catalog/refresh${query}`,
    accessToken,
    { method: 'POST' },
  )
}

export async function getRelatedTableColumns(
  connectionId: string,
  accessToken: string,
  table: string,
  schema: string,
): Promise<RelatedColumn[]> {
  const query = schema ? `?schema=${encodeURIComponent(schema)}` : ''
  const result = await requestRelatedTables<{ columns: RelatedColumn[] }>(
    `/api/v1/related-tables/connections/${encodeURIComponent(connectionId)}/tables/${encodeURIComponent(table)}/columns${query}`,
    accessToken,
  )
  return result.columns
}

export function getRelatedTableRows(
  connectionId: string,
  accessToken: string,
  options: { schema: string; table: string; search: string; page: number; pageSize: number; columns: string[] },
  signal?: AbortSignal,
): Promise<RelatedRowsResponse> {
  return requestRelatedTables(
    `/api/v1/related-tables/connections/${encodeURIComponent(connectionId)}/tables/rows`,
    accessToken,
    {
      method: 'POST',
      body: {
        schema: options.schema || null,
        table: options.table,
        search: options.search,
        page: options.page,
        page_size: options.pageSize,
        columns: options.columns,
      },
      signal,
    },
  )
}

export function navigateRelatedTable(
  connectionId: string,
  accessToken: string,
  options: { schema: string; table: string; filters: Record<string, unknown> },
): Promise<{ table: string; filters: Record<string, unknown>; columns: string[]; records: Array<Record<string, unknown>>; limit: number }> {
  return requestRelatedTables(`/api/v1/related-tables/connections/${encodeURIComponent(connectionId)}/navigate`, accessToken, {
    method: 'POST',
    body: { schema: options.schema || null, table: options.table, filters: options.filters },
  })
}

export function getRelatedSuggestions(
  connectionId: string,
  accessToken: string,
  schema: string,
): Promise<RelatedRelation[]> {
  const query = schema ? `?schema=${encodeURIComponent(schema)}` : ''
  return requestRelatedTables(
    `/api/v1/related-tables/connections/${encodeURIComponent(connectionId)}/suggestions${query}`,
    accessToken,
    { method: 'POST' },
  )
}

export function createManualRelation(
  connectionId: string,
  accessToken: string,
  relation: {
    schema: string | null
    source_table: string
    source_columns: string[]
    target_table: string
    target_columns: string[]
    cardinality: string
    name: string
  },
): Promise<RelatedRelation> {
  return requestRelatedTables(
    `/api/v1/related-tables/connections/${encodeURIComponent(connectionId)}/manual-relations`,
    accessToken,
    { method: 'POST', body: relation },
  )
}

export function removeManualRelation(
  connectionId: string,
  accessToken: string,
  relationId: string,
  schema: string,
): Promise<void> {
  const query = schema ? `?schema=${encodeURIComponent(schema)}` : ''
  return requestRelatedTables(
    `/api/v1/related-tables/connections/${encodeURIComponent(connectionId)}/manual-relations/${encodeURIComponent(relationId)}${query}`,
    accessToken,
    { method: 'DELETE' },
  )
}

export function previewRelatedJoin(
  connectionId: string,
  accessToken: string,
  request: {
    schema: string | null
    table: string
    columns: string[]
    joins: Array<{ relation_id: string; join_type: 'left' | 'inner'; columns: string[]; aggregations: Record<string, string> }>
  },
): Promise<RelatedJoinPreviewResponse> {
  return requestRelatedTables(
    `/api/v1/related-tables/connections/${encodeURIComponent(connectionId)}/join-preview`,
    accessToken,
    { method: 'POST', body: request },
  )
}

export async function getApiHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const response = await fetch(`${apiBaseUrl}/api/v1/health`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
    signal,
  })

  if (!response.ok) {
    throw new Error(`La API respondió con estado ${response.status}.`)
  }

  return response.json() as Promise<HealthResponse>
}

export function analyzeLive(
  request: LiveAnalysisRequest,
  accessToken: string,
  signal?: AbortSignal,
): Promise<LiveAnalysisResponse> {
  return requestRelatedTables('/api/v1/live/analyze', accessToken, {
    method: 'POST',
    body: request,
    signal,
  })
}

export function inspectProjectedSql(
  accessToken: string,
  request: { connection_id: string; schema?: string | null; table: string },
  signal?: AbortSignal,
): Promise<ProjectedSqlInspection> {
  return requestRelatedTables('/api/v1/projected/inspect-sql', accessToken, {
    method: 'POST',
    body: request,
    signal,
  })
}

export function calculateProjected(
  request: ProjectedRequest,
  accessToken: string,
): Promise<ProjectedCalculationResponse> {
  return requestRelatedTables('/api/v1/projected/calculate', accessToken, {
    method: 'POST',
    body: request,
  })
}

export function queryProjectedResult(
  resultId: string,
  accessToken: string,
  options: { search: string; onlyPurchase: boolean; page: number; pageSize: number; filters?: { marca: string; categoria_abc: string; familia: string } },
  signal?: AbortSignal,
): Promise<ProjectedQueryResponse> {
  return requestRelatedTables(`/api/v1/projected/results/${encodeURIComponent(resultId)}/query`, accessToken, {
    method: 'POST',
    body: {
      search: options.search,
      only_purchase: options.onlyPurchase,
      page: options.page,
      page_size: options.pageSize,
      ...(options.filters ?? {}),
    },
    signal,
  })
}

export async function exportProjectedResult(
  resultId: string,
  accessToken: string,
  options: { format: 'csv' | 'xlsx'; search: string; onlyPurchase: boolean; filters?: { marca: string; categoria_abc: string; familia: string } },
): Promise<Blob> {
  const response = await fetch(`${apiBaseUrl}/api/v1/projected/results/${encodeURIComponent(resultId)}/export`, {
    method: 'POST',
    headers: {
      Accept: options.format === 'csv' ? 'text/csv' : 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      Authorization: `Bearer ${accessToken}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      format: options.format,
      search: options.search,
      only_purchase: options.onlyPurchase,
      ...(options.filters ?? {}),
    }),
  })

  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: unknown }
    const message = typeof body.detail === 'string' ? body.detail : `La API respondió con estado ${response.status}.`
    throw new Error(message)
  }

  return response.blob()
}

export function deleteProjectedResult(resultId: string, accessToken: string): Promise<void> {
  return requestRelatedTables(`/api/v1/projected/results/${encodeURIComponent(resultId)}`, accessToken, {
    method: 'DELETE',
  })
}

export function suggestSellersMapping(
  block: SellersBlock,
  columns: string[],
  accessToken: string,
): Promise<SellersMappingResponse> {
  return requestRelatedTables('/api/v1/sellers/mapping', accessToken, {
    method: 'POST',
    body: { block, columns },
  })
}

export function analyzeSellers(
  request: SellersAnalyzeRequest,
  accessToken: string,
): Promise<SellersAnalysisResponse> {
  return requestRelatedTables('/api/v1/sellers/analyze', accessToken, {
    method: 'POST',
    body: request,
  })
}

export async function generateExecutiveReport(
  request: ExecutiveReportRequest,
  accessToken: string,
): Promise<Blob> {
  const response = await fetch(`${apiBaseUrl}/api/v1/reports/pdf`, {
    method: 'POST',
    headers: {
      Accept: 'application/pdf',
      Authorization: `Bearer ${accessToken}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(request),
  })

  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: unknown }
    const message = typeof body.detail === 'string' ? body.detail : `La API respondió con estado ${response.status}.`
    throw new Error(message)
  }

  return response.blob()
}

export async function createIntegrationSession(
  files: File[],
  accessToken: string,
): Promise<IntegrationSession> {
  const formData = new FormData()
  files.forEach((file) => formData.append('files', file))
  const response = await fetch(`${apiBaseUrl}/api/v1/integrations/sessions`, {
    method: 'POST',
    headers: {
      Accept: 'application/json',
      Authorization: `Bearer ${accessToken}`,
    },
    body: formData,
  })

  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: unknown }
    const message = typeof body.detail === 'string' ? body.detail : `La API respondió con estado ${response.status}.`
    throw new Error(message)
  }

  return response.json() as Promise<IntegrationSession>
}

export function getIntegrationSession(integrationId: string, accessToken: string): Promise<IntegrationSession> {
  return requestRelatedTables(`/api/v1/integrations/sessions/${encodeURIComponent(integrationId)}`, accessToken)
}

export function readIntegrationSource(
  integrationId: string,
  sourceId: string,
  accessToken: string,
  options: { sheet: string | null; headerRow: number },
): Promise<IntegrationSource> {
  return requestRelatedTables(
    `/api/v1/integrations/sessions/${encodeURIComponent(integrationId)}/sources/${encodeURIComponent(sourceId)}`,
    accessToken,
    { method: 'PATCH', body: { sheet: options.sheet, header_row: options.headerRow } },
  )
}

export function diagnoseIntegration(
  integrationId: string,
  request: IntegrationOperationRequest,
  accessToken: string,
): Promise<IntegrationAnalysisResponse> {
  return requestRelatedTables(
    `/api/v1/integrations/sessions/${encodeURIComponent(integrationId)}/diagnose`,
    accessToken,
    { method: 'POST', body: request },
  )
}

export function executeIntegration(
  integrationId: string,
  request: IntegrationOperationRequest,
  accessToken: string,
): Promise<IntegrationResultResponse> {
  return requestRelatedTables(
    `/api/v1/integrations/sessions/${encodeURIComponent(integrationId)}/execute`,
    accessToken,
    { method: 'POST', body: request },
  )
}

export function getIntegrationResultPage(
  integrationId: string,
  accessToken: string,
  options: { page: number; pageSize: number },
): Promise<IntegrationResultResponse> {
  const query = new URLSearchParams({ page: String(options.page), page_size: String(options.pageSize) })
  return requestRelatedTables(
    `/api/v1/integrations/sessions/${encodeURIComponent(integrationId)}/result?${query}`,
    accessToken,
  )
}

export async function exportIntegrationResult(
  integrationId: string,
  accessToken: string,
  fileFormat: 'csv' | 'xlsx',
): Promise<Blob> {
  const response = await fetch(
    `${apiBaseUrl}/api/v1/integrations/sessions/${encodeURIComponent(integrationId)}/export?format=${fileFormat}`,
    { headers: { Accept: fileFormat === 'csv' ? 'text/csv' : 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', Authorization: `Bearer ${accessToken}` } },
  )

  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: unknown }
    const message = typeof body.detail === 'string' ? body.detail : `La API respondió con estado ${response.status}.`
    throw new Error(message)
  }

  return response.blob()
}

export function deleteIntegrationSession(integrationId: string, accessToken: string): Promise<void> {
  return requestRelatedTables(`/api/v1/integrations/sessions/${encodeURIComponent(integrationId)}`, accessToken, {
    method: 'DELETE',
  })
}

export async function uploadDataPreview(
  file: File,
  accessToken: string,
  options: { sheet: string; headerRow: number },
): Promise<DataPreviewResponse> {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('header_row', String(options.headerRow))
  if (options.sheet) formData.append('sheet', options.sheet)

  const response = await fetch(`${apiBaseUrl}/api/v1/data/preview`, {
    method: 'POST',
    headers: {
      Accept: 'application/json',
      Authorization: `Bearer ${accessToken}`,
    },
    body: formData,
  })

  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: unknown }
    const message = typeof body.detail === 'string' ? body.detail : `La API respondió con estado ${response.status}.`
    throw new Error(message)
  }

  return response.json() as Promise<DataPreviewResponse>
}

export async function queryDataDataset(
  datasetId: string,
  accessToken: string,
  options: { search: string; page: number; pageSize: number },
  signal?: AbortSignal,
): Promise<DataQueryResponse> {
  const response = await fetch(`${apiBaseUrl}/api/v1/data/query`, {
    method: 'POST',
    headers: {
      Accept: 'application/json',
      Authorization: `Bearer ${accessToken}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      dataset_id: datasetId,
      search: options.search,
      page: options.page,
      page_size: options.pageSize,
    }),
    signal,
  })

  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: unknown }
    const message = typeof body.detail === 'string' ? body.detail : `La API respondió con estado ${response.status}.`
    throw new Error(message)
  }

  return response.json() as Promise<DataQueryResponse>
}

export async function exportDataDataset(
  datasetId: string,
  accessToken: string,
  search: string,
): Promise<Blob> {
  const response = await fetch(`${apiBaseUrl}/api/v1/data/export`, {
    method: 'POST',
    headers: {
      Accept: 'text/csv',
      Authorization: `Bearer ${accessToken}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ dataset_id: datasetId, search }),
  })

  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: unknown }
    const message = typeof body.detail === 'string' ? body.detail : `La API respondió con estado ${response.status}.`
    throw new Error(message)
  }

  return response.blob()
}

export async function deleteDataDataset(datasetId: string, accessToken: string): Promise<void> {
  const response = await fetch(`${apiBaseUrl}/api/v1/data/${encodeURIComponent(datasetId)}`, {
    method: 'DELETE',
    headers: { Authorization: `Bearer ${accessToken}` },
  })

  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: unknown }
    const message = typeof body.detail === 'string' ? body.detail : `La API respondió con estado ${response.status}.`
    throw new Error(message)
  }
}

async function requestDataEditor(
  path: string,
  accessToken: string,
  options: { method: 'GET' | 'POST'; body?: unknown; signal?: AbortSignal },
): Promise<DataEditorResponse> {
  const response = await fetch(`${apiBaseUrl}${path}`, {
    method: options.method,
    headers: {
      Accept: 'application/json',
      Authorization: `Bearer ${accessToken}`,
      ...(options.body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    ...(options.body === undefined ? {} : { body: JSON.stringify(options.body) }),
    signal: options.signal,
  })

  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: unknown }
    const message = typeof body.detail === 'string' ? body.detail : `La API respondió con estado ${response.status}.`
    throw new Error(message)
  }

  return response.json() as Promise<DataEditorResponse>
}

export function getDataEditorState(
  datasetId: string,
  accessToken: string,
  options: { search: string; page: number; pageSize: number },
  signal?: AbortSignal,
): Promise<DataEditorResponse> {
  const query = new URLSearchParams({
    search: options.search,
    page: String(options.page),
    page_size: String(options.pageSize),
  })
  return requestDataEditor(
    `/api/v1/data/editor/${encodeURIComponent(datasetId)}?${query.toString()}`,
    accessToken,
    { method: 'GET', signal },
  )
}

export function applyDataEditorOperation(
  datasetId: string,
  accessToken: string,
  operation: DataEditOperation,
  parameters: Record<string, unknown>,
  expectedVersion: number,
): Promise<DataEditorResponse> {
  return requestDataEditor(`/api/v1/data/editor/${encodeURIComponent(datasetId)}/operations`, accessToken, {
    method: 'POST',
    body: { operation, parameters, expected_version: expectedVersion },
  })
}

export function undoDataEditorOperation(
  datasetId: string,
  accessToken: string,
  expectedVersion: number,
): Promise<DataEditorResponse> {
  return requestDataEditor(`/api/v1/data/editor/${encodeURIComponent(datasetId)}/undo`, accessToken, {
    method: 'POST',
    body: { expected_version: expectedVersion },
  })
}

export function resetDataEditor(
  datasetId: string,
  accessToken: string,
  expectedVersion: number,
): Promise<DataEditorResponse> {
  return requestDataEditor(`/api/v1/data/editor/${encodeURIComponent(datasetId)}/reset`, accessToken, {
    method: 'POST',
    body: { expected_version: expectedVersion },
  })
}

export async function uploadDashboardSummary(
  file: File,
  accessToken: string,
  options: { sheet: string; headerRow: number },
): Promise<DashboardSummaryResponse> {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('header_row', String(options.headerRow))
  if (options.sheet) formData.append('sheet', options.sheet)

  const response = await fetch(`${apiBaseUrl}/api/v1/dashboard/summary`, {
    method: 'POST',
    headers: {
      Accept: 'application/json',
      Authorization: `Bearer ${accessToken}`,
    },
    body: formData,
  })

  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: unknown }
    const message = typeof body.detail === 'string' ? body.detail : `La API respondió con estado ${response.status}.`
    throw new Error(message)
  }

  return response.json() as Promise<DashboardSummaryResponse>
}
