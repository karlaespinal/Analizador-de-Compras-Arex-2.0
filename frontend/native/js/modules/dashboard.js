import { getActiveCompanyId } from '../services/active-company.js'
import { bindAgent, unbindAgent, dashboardDestination } from '../services/agent.js'
import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { getDashboardDataset } from '../services/active-dataset.js'
import { requestApi } from '../services/api-client.js'
import { renderPredictive } from './predictive.js'
import { createDashboardIntelligence } from './dashboard-intelligence.js'

const dashboardTabs = [
  ['resumen', 'Resumen'], ['ventas', 'Ventas'], ['inventario', 'Inventario'],
  ['compras', 'Compras'], ['proveedores', 'Proveedores'], ['finanzas', 'Finanzas'], ['vendedores', 'Vendedores'],
]
const metricLabels = {
  skus: 'Artículos analizados', stock_total: 'Stock total', valor_inventario: 'Valor estimado del inventario',
  inventory_value: 'Valor estimado del inventario', rotura: 'Artículos en rotura', bajo_minimo: 'Artículos bajo mínimo',
  sobrestock: 'Artículos en sobrestock', sugerido_unidades: 'Unidades sugeridas', suggested_units: 'Unidades sugeridas',
  sugerido_valor: 'Valor estimado de compra', suggested_value: 'Valor estimado de compra',
  suggested_purchase_value: 'Valor estimado de compra', items_to_buy: 'Artículos que requieren compra',
  average_lead_time_days: 'Lead time promedio (días)', historical_months: 'Meses de histórico disponibles',
  ventas_12_periodos: 'Ventas acumuladas · últimos 12 meses', promedio_mensual: 'Promedio mensual',
  mayor_venta: 'Mayor venta mensual', menor_venta: 'Menor venta mensual',
  pronostico_proximo_mes: 'Pronóstico · próximo mes', demanda_60_dias: 'Demanda proyectada · 60 días',
  demanda_90_dias: 'Demanda proyectada · 90 días', variacion_pronostico: 'Variación vs. promedio histórico',
  tendencia_general: 'Tendencia general', precision_wape: 'WAPE · validación temporal',
  variacion_ultimo_periodo: 'Variación M.1 vs. M.2', mae_validacion: 'MAE · validación temporal',
  forecast_bias: 'Forecast Bias · validación temporal', variacion_total: 'Variación acumulada histórica',
  desviacion_estandar: 'Desviación estándar mensual', coeficiente_variacion: 'Coeficiente de variación',
}
const chartColors = ['#1e6f80', '#3a98aa', '#73b7b2', '#e7aa4a', '#b95d5d', '#6776a6', '#73a36e']
const metricStyles = {
  skus: { icon: '📦', tone: 'blue' }, stock_total: { icon: '🧺', tone: 'teal' },
  valor_inventario: { icon: '💰', tone: 'cyan' }, inventory_value: { icon: '💰', tone: 'cyan' },
  rotura: { icon: '🚨', tone: 'rose' }, bajo_minimo: { icon: '⚠️', tone: 'amber' },
  sobrestock: { icon: '📈', tone: 'violet' }, sugerido_unidades: { icon: '🛒', tone: 'green' },
  suggested_units: { icon: '🛒', tone: 'green' }, sugerido_valor: { icon: '🧾', tone: 'cyan' },
  suggested_value: { icon: '🧾', tone: 'cyan' }, suggested_purchase_value: { icon: '🧾', tone: 'cyan' },
  items_to_buy: { icon: '🛍️', tone: 'rose' }, average_lead_time_days: { icon: '⏱️', tone: 'violet' },
  historical_months: { icon: '🗓️', tone: 'blue' }, ventas_12_periodos: { icon: '📦', tone: 'blue' },
  promedio_mensual: { icon: '📊', tone: 'teal' }, mayor_venta: { icon: '⬆️', tone: 'green' },
  menor_venta: { icon: '⬇️', tone: 'amber' }, pronostico_proximo_mes: { icon: '🔮', tone: 'violet' },
  demanda_60_dias: { icon: '🗓️', tone: 'cyan' }, demanda_90_dias: { icon: '📅', tone: 'blue' },
  variacion_pronostico: { icon: '↕️', tone: 'rose' }, tendencia_general: { icon: '📈', tone: 'green' },
  precision_wape: { icon: '🎯', tone: 'teal' }, variacion_ultimo_periodo: { icon: '↔️', tone: 'amber' },
  variacion_total: { icon: '📉', tone: 'rose' }, desviacion_estandar: { icon: '📐', tone: 'cyan' },
  coeficiente_variacion: { icon: '〰️', tone: 'violet' },
}

function emptyForecastState() {
  return {
    level: 'codigo', query: '', selected: null, suggestions: [], result: null, maximized: false,
    method: 'auto', window: 12, horizon: 3, loading: false, searching: false, error: '', searchError: '',
    interpretation: '', interpretationLoading: false, interpretationError: '',
    searchGeneration: 0, analysisGeneration: 0, interpretationGeneration: 0,
    timer: null, host: null, sourceKey: '',
  }
}

function emptyState() {
  return {
    accessToken: '', activeTab: 'resumen', result: null, sourceKey: '', loading: false, error: '', generation: 0,
    granularity: 'Mensual', includeTransit: false, preferenceDataset: '', forecast: emptyForecastState(),
    sourceMode: 'traditional',
  }
}

let state = emptyState()
let publishedDashboard = null

function savePreferences(datasetId) {
  if (!datasetId) return
  try {
    window.sessionStorage.setItem(`arex-dashboard:${datasetId}`, JSON.stringify({
      granularity: state.granularity,
      includeTransit: state.includeTransit,
    }))
  } catch { /* La vista sigue operativa si el navegador restringe el almacenamiento de sesión. */ }
}

function restorePreferences(datasetId) {
  state.preferenceDataset = datasetId ?? ''
  if (!datasetId) return
  try {
    const saved = JSON.parse(window.sessionStorage.getItem(`arex-dashboard:${datasetId}`) ?? 'null')
    if (['Diaria', 'Mensual', 'Anual'].includes(saved?.granularity)) state.granularity = saved.granularity
    if (typeof saved?.includeTransit === 'boolean') state.includeTransit = saved.includeTransit
  } catch { /* Se mantienen los valores predeterminados ante preferencias inválidas. */ }
}

function sourceKey(source) {
  return source ? JSON.stringify([source.dataset_id, source.mapping ?? {}, state.granularity, state.includeTransit]) : ''
}

function formatNumber(value) {
  const number = Number(value)
  return Number.isFinite(number) ? number.toLocaleString('es-ES', { maximumFractionDigits: 2 }) : '—'
}

function formatCompactInventoryValue(value) {
  const number = Number(value)
  if (!Number.isFinite(number) || Math.abs(number) < 1000) return formatNumber(value)

  const magnitude = Math.abs(number)
  const [threshold, suffix] = magnitude >= 1_000_000_000
    ? [1_000_000_000, 'B']
    : magnitude >= 1_000_000
      ? [1_000_000, 'M']
      : [1000, 'K']
  const compact = (number / threshold).toLocaleString('en-US', { maximumFractionDigits: 1 })
  return `${compact}${suffix}`
}

function isMoneyMetric(key) {
  return /valor|value/i.test(key)
}

function chartTotal(data) {
  return data.reduce((total, point) => {
    const value = Number(point.value)
    return total + (Number.isFinite(value) ? Math.abs(value) : 0)
  }, 0)
}

function formatPercentage(value, total) {
  const number = Number(value)
  const percentage = total > 0 && Number.isFinite(number) ? Math.abs(number) / total * 100 : 0
  return `${percentage.toLocaleString('es-ES', { maximumFractionDigits: 1 })}% del total mostrado`
}

function metricCard(key, value, currency) {
  const label = metricLabels[key] ?? key.replaceAll('_', ' ')
  const isInventoryValue = ['valor_inventario', 'inventory_value'].includes(key)
  const formatted = typeof value === 'string'
    ? value
    : isInventoryValue ? formatCompactInventoryValue(value) : formatNumber(value)
  const percentageKeys = ['variacion_pronostico', 'precision_wape', 'variacion_ultimo_periodo', 'variacion_total']
  const suffix = percentageKeys.includes(key) && Number.isFinite(Number(value)) ? '%' : ''
  const amount = `${formatted}${suffix}${isMoneyMetric(key) && currency ? ` ${currency}` : ''}`
  const style = metricStyles[key] ?? { icon: '📊', tone: 'blue' }
  const card = element('article', `dashboard-native-metric dashboard-native-metric--${style.tone}`)
  const heading = element('div', 'dashboard-native-metric-heading')
  const icon = element('span', 'dashboard-native-metric-icon', style.icon)
  icon.setAttribute('aria-hidden', 'true')
  heading.append(element('span', '', label), icon)
  card.append(heading, element('strong', '', amount))
  return card
}

function svgNode(tag, attrs = {}) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag)
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, String(value))
  return node
}

function chartLegend(data, chart) {
  const legend = element('div', 'dashboard-native-chart-legend')
  const total = chartTotal(data)
  data.forEach((point, index) => {
    const row = element('div', 'dashboard-native-legend-row')
    const mark = element('span', 'dashboard-native-legend-mark')
    const value = element('span', 'dashboard-native-chart-value')
    mark.style.backgroundColor = chartColors[index % chartColors.length]
    value.append(element('strong', '', formatNumber(point.value)), element('small', '', formatPercentage(point.value, total)))
    row.append(mark, element('span', '', chart.type === 'grouped-bar' ? `${point.series}: ${point.label}` : point.label), value)
    legend.append(row)
  })
  return legend
}

function renderDonut(data, title) {
  const wrapper = element('div', 'dashboard-native-donut-wrap')
  const svg = svgNode('svg', { viewBox: '0 0 140 140', role: 'img', 'aria-label': title })
  const total = data.reduce((sum, point) => sum + Math.max(0, Number(point.value) || 0), 0)
  svg.append(svgNode('circle', { cx: 70, cy: 70, r: 48, fill: 'none', stroke: 'var(--surface-soft)', 'stroke-width': 20 }))
  let offset = 0
  const circumference = 2 * Math.PI * 48
  data.forEach((point, index) => {
    const value = Math.max(0, Number(point.value) || 0)
    if (!total || !value) return
    const length = circumference * value / total
    const segment = svgNode('circle', {
      cx: 70, cy: 70, r: 48, fill: 'none', stroke: chartColors[index % chartColors.length],
      'stroke-width': 20, 'stroke-dasharray': `${length} ${circumference - length}`,
      'stroke-dashoffset': -offset, transform: 'rotate(-90 70 70)',
    })
    const label = svgNode('title')
    label.textContent = `${point.label}: ${formatNumber(value)}`
    segment.append(label)
    svg.append(segment)
    offset += length
  })
  const center = svgNode('text', { x: 70, y: 74, 'text-anchor': 'middle', class: 'dashboard-native-donut-total' })
  center.textContent = formatNumber(total)
  svg.append(center)
  wrapper.append(svg, chartLegend(data, { type: 'donut' }))
  return wrapper
}

function renderBar(data, title, grouped = false) {
  const wrapper = element('div', 'dashboard-native-bars')
  const values = data.map((point) => Math.abs(Number(point.value) || 0))
  const total = chartTotal(data)
  const max = Math.max(1, ...values)
  data.forEach((point, index) => {
    const label = grouped ? `${point.series}: ${point.label}` : point.label
    const row = element('div', 'dashboard-native-bar-row')
    const track = element('span', 'dashboard-native-bar-track')
    const fill = element('span', 'dashboard-native-bar-fill')
    fill.style.width = `${Math.max(0, Math.abs(Number(point.value) || 0) / max * 100)}%`
    fill.style.backgroundColor = chartColors[index % chartColors.length]
    track.append(fill)
    const value = element('span', 'dashboard-native-chart-value')
    value.append(element('strong', '', formatNumber(point.value)), element('small', '', formatPercentage(point.value, total)))
    row.append(element('span', 'dashboard-native-bar-label', label), track, value)
    row.title = `${label}: ${formatNumber(point.value)}`
    wrapper.append(row)
  })
  return wrapper
}

function renderLine(data, title) {
  const wrapper = element('div', 'dashboard-native-line-wrap')
  const svg = svgNode('svg', { viewBox: '0 0 800 220', role: 'img', 'aria-label': title, preserveAspectRatio: 'none' })
  const values = data.map((point) => Number(point.value) || 0)
  const total = chartTotal(data)
  const min = Math.min(0, ...values)
  const max = Math.max(1, ...values)
  const range = max - min || 1
  const points = data.map((point, index) => {
    const x = data.length <= 1 ? 400 : 12 + index * 776 / (data.length - 1)
    const y = 195 - (Number(point.value) - min) / range * 170
    return { x, y, point }
  })
  for (const y of [25, 80, 135, 195]) svg.append(svgNode('line', { x1: 8, x2: 792, y1: y, y2: y, class: 'dashboard-native-gridline' }))
  if (points.length) {
    svg.append(svgNode('polyline', { points: points.map(({ x, y }) => `${x},${y}`).join(' '), class: 'dashboard-native-line' }))
    for (const { x, y, point } of points) {
      const circle = svgNode('circle', { cx: x, cy: y, r: points.length > 200 ? 1.5 : 3.5, class: 'dashboard-native-line-point' })
      const label = svgNode('title')
      label.textContent = `${point.label}: ${formatNumber(point.value)}\n${formatPercentage(point.value, total)}`
      circle.append(label)
      svg.append(circle)
    }
  }
  const labels = element('div', 'dashboard-native-line-labels')
  labels.append(element('span', '', data[0]?.label ?? ''), element('span', '', data.length > 1 ? data[data.length - 1].label : ''))
  wrapper.append(svg, labels)
  const latest = data.at(-1)
  if (latest) {
    const summary = element('div', 'dashboard-native-line-summary')
    summary.append(element('span', '', `Último periodo · ${latest.label}`))
    const value = element('span', 'dashboard-native-chart-value')
    value.append(element('strong', '', formatNumber(latest.value)), element('small', '', formatPercentage(latest.value, total)))
    summary.append(value)
    wrapper.append(summary)
  }
  return wrapper
}

function focusRequestedChart(node, key) {
  if (state.focusChart !== key) return
  const current = state
  requestAnimationFrame(() => {
    if (state !== current || !node.isConnected || state.focusChart !== key) return
    state.focusChart = null
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    node.scrollIntoView({ block: 'center', behavior: reduce ? 'instant' : 'smooth' })
    node.classList.add('dashboard-agent-focus')
    window.setTimeout(() => node.classList.remove('dashboard-agent-focus'), 3500)
  })
}

function renderChart(key, chart) {
  const card = element('article', 'data-native-card dashboard-native-chart-card')
  focusRequestedChart(card, key)
  const heading = element('div', 'dashboard-native-chart-heading')
  const title = chart.title ?? key
  const titleContent = element('div')
  titleContent.append(element('span', 'data-native-kicker', 'ANÁLISIS'), element('h3', '', title))
  const toggle = button('Maximizar', 'data-native-button data-native-button--outline dashboard-native-chart-toggle', () => {
    const maximized = card.classList.toggle('dashboard-native-chart-card--maximized')
    toggle.textContent = maximized ? 'Minimizar' : 'Maximizar'
    toggle.setAttribute('aria-expanded', String(maximized))
    toggle.setAttribute('aria-label', `${maximized ? 'Minimizar' : 'Maximizar'} gráfico: ${title}`)
  }, { ariaLabel: `Maximizar gráfico: ${title}` })
  toggle.setAttribute('aria-expanded', 'false')
  heading.append(titleContent, toggle)
  card.append(heading)
  if (chart.type === 'donut') card.append(renderDonut(chart.data ?? [], title))
  else if (chart.type === 'line') card.append(renderLine(chart.data ?? [], title))
  else card.append(renderBar(chart.data ?? [], title, chart.type === 'grouped-bar'))
  if (chart.truncated_points) card.append(element('p', 'dashboard-native-chart-note', `Se muestran los ${chart.data.length.toLocaleString('es')} periodos más recientes; ${chart.truncated_points.toLocaleString('es')} anteriores se omitieron para limitar el tamaño de respuesta.`))
  if (chart.currency) card.append(element('p', 'dashboard-native-chart-note', `Moneda: ${chart.currency}`))
  return card
}

function selectForecastItem(forecast, item) {
  forecast.searchGeneration += 1
  forecast.searching = false
  if (forecast.timer) window.clearTimeout(forecast.timer)
  forecast.selected = item
  forecast.query = item.label
  forecast.suggestions = []
  forecast.result = null
  if (forecast.level === 'codigo') void runForecastAnalysis(forecast, state.container)
  else render(state.container)
}

function renderForecastSuggestions(target, forecast) {
  target.replaceChildren()
  if (forecast.searching) {
    target.append(feedback('info', 'Buscando coincidencias en la fuente…'))
    return
  }
  if (forecast.searchError) {
    target.append(feedback('error', forecast.searchError))
    return
  }
  if (!forecast.suggestions.length && forecast.query.trim().length >= 2
    && forecast.selected?.label !== forecast.query.trim()) {
    target.append(feedback('info', 'No se encontraron coincidencias.'))
    return
  }
  forecast.suggestions.forEach((item) => {
    const option = button(item.label, 'dashboard-native-forecast-option', () => {
      selectForecastItem(forecast, item)
    })
    option.setAttribute('role', 'option')
    option.setAttribute('aria-selected', String(forecast.selected?.value === item.value))
    target.append(option)
  })
}

async function searchForecastOptions(forecast, query) {
  if (query.trim().length < 2) {
    forecast.searching = false
    forecast.suggestions = []
    forecast.searchError = ''
    if (forecast.suggestionHost?.isConnected) renderForecastSuggestions(forecast.suggestionHost, forecast)
    return
  }
  const generation = ++forecast.searchGeneration
  forecast.searching = true
  forecast.searchError = ''
  if (forecast.suggestionHost?.isConnected) renderForecastSuggestions(forecast.suggestionHost, forecast)
  try {
    const result = await requestApi('/api/v1/dashboard/forecast/search', {
      method: 'POST',
      token: state.accessToken,
      body: {
        dataset_id: state.source?.dataset_id,
        mapping: state.source?.mapping ?? {},
        level: forecast.level,
        query: query.trim(),
        limit: 10,
      },
    })
    if (state.forecast !== forecast || generation !== forecast.searchGeneration) return
    forecast.suggestions = result.results ?? []
    const [match] = forecast.suggestions
    if (forecast.level === 'codigo' && forecast.suggestions.length === 1
      && match.value.toLowerCase() === query.trim().toLowerCase()) {
      selectForecastItem(forecast, match)
    }
  } catch (error) {
    if (state.forecast !== forecast || generation !== forecast.searchGeneration) return
    forecast.suggestions = []
    forecast.searchError = error instanceof Error ? error.message : 'No se pudo buscar en la fuente.'
  } finally {
    if (state.forecast === forecast && generation === forecast.searchGeneration) {
      forecast.searching = false
      if (forecast.suggestionHost?.isConnected) renderForecastSuggestions(forecast.suggestionHost, forecast)
    }
  }
}

async function runForecastAnalysis(forecast, container) {
  if (!forecast.selected?.value || forecast.loading) return
  const generation = ++forecast.analysisGeneration
  forecast.interpretationGeneration += 1
  forecast.interpretationLoading = false
  forecast.loading = true
  forecast.error = ''
  forecast.interpretation = ''
  forecast.interpretationError = ''
  render(container)
  try {
    const result = await requestApi('/api/v1/dashboard/forecast', {
      method: 'POST',
      token: state.accessToken,
      body: {
        dataset_id: state.source?.dataset_id,
        mapping: state.source?.mapping ?? {},
        level: forecast.level,
        selection: forecast.selected.value,
        method: forecast.method,
        window: Number(forecast.window),
        horizon: Number(forecast.horizon),
      },
    })
    if (state.forecast !== forecast || generation !== forecast.analysisGeneration) return
    forecast.result = result
  } catch (error) {
    if (state.forecast === forecast && generation === forecast.analysisGeneration) {
      forecast.error = error instanceof Error ? error.message : 'No se pudo calcular el pronóstico.'
    }
  } finally {
    if (state.forecast === forecast && generation === forecast.analysisGeneration) {
      forecast.loading = false
      render(container)
    }
  }
}

async function runForecastInterpretation(forecast, container) {
  if (!forecast.selected?.value || forecast.interpretationLoading) return
  const generation = ++forecast.interpretationGeneration
  forecast.interpretationLoading = true
  forecast.interpretationError = ''
  render(container)
  try {
    const response = await requestApi('/api/v1/dashboard/forecast/interpretation', {
      method: 'POST',
      token: state.accessToken,
      body: {
        dataset_id: state.source?.dataset_id,
        mapping: state.source?.mapping ?? {},
        level: forecast.level,
        selection: forecast.selected.value,
        method: forecast.method,
        window: Number(forecast.window),
        horizon: Number(forecast.horizon),
      },
    })
    if (state.forecast !== forecast || generation !== forecast.interpretationGeneration) return
    forecast.interpretation = response.interpretation ?? ''
  } catch (error) {
    if (state.forecast === forecast && generation === forecast.interpretationGeneration) {
      forecast.interpretationError = error instanceof Error ? error.message : 'AREX no pudo interpretar este análisis.'
    }
  } finally {
    if (state.forecast === forecast && generation === forecast.interpretationGeneration) {
      forecast.interpretationLoading = false
      render(container)
    }
  }
}

function forecastNumber(value) {
  if (value === null || value === undefined || value === '') return '—'
  const number = Number(value)
  return Number.isFinite(number)
    ? number.toLocaleString('es-ES', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    : '—'
}

function renderForecastChart(result) {
  const card = element('div', 'dashboard-native-forecast-chart-card')
  const historical = result.history ?? []
  const forecast = result.forecast ?? []
  const isMonthlySeries = String(result.history_source ?? '').toLocaleLowerCase('es').includes('columnas m')
    || historical.some((point) => /^m\.?\s*\d+$/i.test(String(point.period ?? '')))
  const futureLabels = ['Próximo mes', 'Mes +2', 'Mes +3']
  const displayPeriod = (point, index) => isMonthlySeries
    ? futureLabels[index] ?? `Periodo +${index + 1}`
    : point.period
  const plottedForecast = forecast.map((point, index) => ({ ...point, displayPeriod: displayPeriod(point, index) }))
  const points = [...historical, ...plottedForecast]
  const isNumeric = (value) => value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value))
  const values = [
    ...points.filter((point) => isNumeric(point.value)).map((point) => Number(point.value)),
    ...plottedForecast.flatMap((point) => [point.lower, point.upper]).filter(isNumeric).map(Number),
  ]
  if (!values.length) {
    card.append(feedback('info', 'No hay valores numéricos para representar; no se generaron estimaciones.'))
    return card
  }

  const viewWidth = 1000
  const plotLeft = 82
  const plotRight = 988
  const plotTop = 24
  const plotBottom = 302
  const rawMin = Math.min(0, ...values)
  const rawMax = Math.max(0, ...values)
  const rawRange = rawMax - rawMin
  const padding = rawRange === 0 ? 0.5 : rawRange * 0.08
  const min = rawMin < 0 ? rawMin - padding : 0
  const max = rawMax + padding || 1
  const range = max - min || 1
  const xPosition = (index) => points.length <= 1
    ? (plotLeft + plotRight) / 2
    : plotLeft + index * (plotRight - plotLeft) / (points.length - 1)
  const yPosition = (value) => plotBottom - (Number(value) - min) / range * (plotBottom - plotTop)
  const coordinates = points.map((point, index) => isNumeric(point.value)
    ? { x: xPosition(index), y: yPosition(point.value), point, index }
    : null)
  const svg = svgNode('svg', {
    viewBox: `0 0 ${viewWidth} 370`, role: 'img',
    'aria-label': 'Ventas históricas y pronóstico en unidades', preserveAspectRatio: 'xMidYMid meet',
  })

  for (let tick = 0; tick <= 4; tick += 1) {
    const value = min + range * tick / 4
    const y = yPosition(value)
    svg.append(svgNode('line', { x1: plotLeft, x2: plotRight, y1: y, y2: y, class: 'dashboard-native-forecast-gridline' }))
    const tickLabel = svgNode('text', { x: plotLeft - 12, y: y + 5, class: 'dashboard-native-forecast-y-tick', 'text-anchor': 'end' })
    tickLabel.textContent = formatNumber(value)
    svg.append(tickLabel)
  }
  const axisLabel = svgNode('text', {
    x: 20, y: (plotTop + plotBottom) / 2, class: 'dashboard-native-forecast-axis-label',
    'text-anchor': 'middle', transform: `rotate(-90 20 ${(plotTop + plotBottom) / 2})`,
  })
  axisLabel.textContent = 'Unidades'
  svg.append(axisLabel)

  const rangePoints = plottedForecast.map((point, index) => {
    if (!isNumeric(point.lower) || !isNumeric(point.upper)) return null
    const x = xPosition(historical.length + index)
    return { upper: `${x},${yPosition(point.upper)}`, lower: `${x},${yPosition(point.lower)}` }
  })
  if (rangePoints.length > 1 && rangePoints.every(Boolean)) {
    const polygon = [
      ...rangePoints.map((point) => point.upper),
      ...rangePoints.slice().reverse().map((point) => point.lower),
    ].join(' ')
    svg.append(svgNode('polygon', { points: polygon, class: 'dashboard-native-forecast-band' }))
  } else if (rangePoints.length === 1 && rangePoints[0]) {
    const [upperX, upperY] = rangePoints[0].upper.split(',').map(Number)
    const [lowerX, lowerY] = rangePoints[0].lower.split(',').map(Number)
    const halfWidth = 7
    svg.append(svgNode('polygon', {
      points: `${upperX - halfWidth},${upperY} ${upperX + halfWidth},${upperY} ${lowerX + halfWidth},${lowerY} ${lowerX - halfWidth},${lowerY}`,
      class: 'dashboard-native-forecast-band',
    }))
  }

  const drawSegments = (series, className, initialPoint = null) => {
    let segment = []
    const draw = () => {
      if (segment.length > 1) svg.append(svgNode('polyline', {
        points: segment.map(({ x, y }) => `${x},${y}`).join(' '), class: className,
      }))
      segment = []
    }
    series.forEach((point, index) => {
      if (!point) {
        draw()
        return
      }
      if (index === 0 && initialPoint) segment.push(initialPoint)
      segment.push(point)
    })
    draw()
  }
  const historicalCoordinates = coordinates.slice(0, historical.length)
  const forecastCoordinates = coordinates.slice(historical.length)
  drawSegments(historicalCoordinates, 'dashboard-native-forecast-line--real')
  const lastHistorical = historicalCoordinates.filter(Boolean).at(-1) ?? null
  drawSegments(forecastCoordinates, 'dashboard-native-forecast-line--estimated', lastHistorical)

  if (plottedForecast.length && historical.length) {
    const dividerX = (xPosition(historical.length - 1) + xPosition(historical.length)) / 2
    svg.append(svgNode('line', {
      x1: dividerX, x2: dividerX, y1: plotTop, y2: plotBottom,
      class: 'dashboard-native-forecast-divider',
    }))
  }

  coordinates.forEach((point) => {
    if (!point) return
    const isEstimate = point.index >= historical.length
    const marker = isEstimate
      ? svgNode('polygon', {
        points: `${point.x},${point.y - 6} ${point.x + 6},${point.y} ${point.x},${point.y + 6} ${point.x - 6},${point.y}`,
        class: 'dashboard-native-forecast-point dashboard-native-forecast-point--estimated',
      })
      : svgNode('circle', {
        cx: point.x, cy: point.y, r: 4,
        class: 'dashboard-native-forecast-point dashboard-native-forecast-point--real',
      })
    const tooltip = svgNode('title')
    const period = isEstimate ? point.point.displayPeriod : point.point.period
    const interval = isEstimate && isNumeric(point.point.lower) && isNumeric(point.point.upper)
      ? ` · intervalo ${forecastNumber(point.point.lower)}–${forecastNumber(point.point.upper)}`
      : ''
    tooltip.textContent = `${period}: ${forecastNumber(point.point.value)} unidades${interval}`
    marker.append(tooltip)
    svg.append(marker)
  })

  points.forEach((point, index) => {
    if (points.length > 10 && index % Math.ceil(points.length / 8) && index !== points.length - 1) return
    const isEstimate = index >= historical.length
    const text = svgNode('text', {
      x: xPosition(index), y: isEstimate ? 326 : 338,
      class: `dashboard-native-forecast-x-tick${isEstimate ? ' dashboard-native-forecast-x-tick--estimated' : ''}`,
      'text-anchor': 'middle',
    })
    const label = isEstimate ? point.displayPeriod : point.period
    if (isEstimate && isMonthlySeries) {
      const [first, ...rest] = String(label).split(' ')
      const firstLine = svgNode('tspan', { x: xPosition(index), dy: 0 })
      firstLine.textContent = first
      const secondLine = svgNode('tspan', { x: xPosition(index), dy: 15 })
      secondLine.textContent = rest.join(' ')
      text.append(firstLine, secondLine)
    } else {
      text.textContent = String(label ?? '')
    }
    svg.append(text)
  })
  card.append(svg)
  return card
}

function forecastLegendItem(tone, label) {
  const item = element('span', 'dashboard-native-forecast-legend-item')
  item.append(element('i', `dashboard-native-forecast-legend-mark dashboard-native-forecast-legend-mark--${tone}`), element('span', '', label))
  return item
}

function renderForecastKpis(result) {
  const definitions = [
    ['ventas_12_periodos', 'Ventas acumuladas · últimos 12 meses', 'Suma de 12 meses completos de ventas, incluidos los meses con venta cero.'],
    ['promedio_mensual', 'Promedio mensual', 'Promedio aritmético de los períodos históricos reales disponibles.'],
    ['mayor_venta', 'Mayor venta mensual', 'Máximo observado en el histórico real.'],
    ['menor_venta', 'Menor venta mensual', 'Mínimo observado en el histórico real.'],
    ['pronostico_proximo_mes', 'Pronóstico · próximo mes', 'Primera estimación del método seleccionado.'],
    ['demanda_60_dias', 'Demanda proyectada · 60 días', 'Suma de las dos primeras estimaciones disponibles.'],
    ['demanda_90_dias', 'Demanda proyectada · 90 días', 'Suma de las tres primeras estimaciones disponibles.'],
    ['variacion_pronostico', 'Variación vs. promedio histórico', '((Pronóstico próximo mes / promedio histórico) − 1) × 100.'],
    ['variacion_ultimo_periodo', 'Variación M.1 vs. M.2', 'Variación porcentual del período más reciente respecto al anterior.'],
    ['tendencia_general', 'Tendencia general', 'Dirección entre el primer y el último período histórico disponible.'],
    ['mae_validacion', 'MAE · validación temporal', 'Error absoluto medio medido con períodos anteriores al dato pronosticado.'],
    ['precision_wape', 'WAPE · validación temporal', 'Error porcentual absoluto ponderado de la validación temporal.'],
    ['forecast_bias', 'Forecast Bias · validación temporal', 'Diferencia porcentual acumulada entre pronósticos y valores reales.'],
  ]
  const grid = element('div', 'dashboard-native-metrics dashboard-native-forecast-kpis')
  definitions.forEach(([key, label, help]) => {
    const value = result.kpis?.[key]
    const isPercent = ['variacion_pronostico', 'variacion_ultimo_periodo', 'precision_wape', 'forecast_bias'].includes(key)
    const formatted = key === 'tendencia_general'
      ? (value || '—')
      : value === null || value === undefined
        ? '—'
        : isPercent
          ? `${Number(value).toLocaleString('es-ES', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`
          : forecastNumber(value)
    const card = metricCard(key, formatted)
    card.title = help
    card.setAttribute('aria-label', `${label}. ${help}`)
    grid.append(card)
  })
  return grid
}

function renderForecastResult(result, forecast, container) {
  const wrapper = element('div', 'dashboard-native-forecast-results')
  const historical = result.history ?? []
  const projected = result.forecast ?? []
  const isMonthlySeries = String(result.history_source ?? '').toLocaleLowerCase('es').includes('columnas m')
    || historical.some((point) => /^m\.?\s*\d+$/i.test(String(point.period ?? '')))
  const futureLabels = ['Próximo mes', 'Segundo mes', 'Tercer mes']
  const forecastPeriod = (point, index) => isMonthlySeries
    ? futureLabels[index] ?? `Periodo +${index + 1}`
    : point.period

  const heading = element('div', 'dashboard-native-forecast-result-heading')
  heading.append(element('h3', '', result.selection))
  const groupSummary = result.level === 'codigo' ? 'Un producto' : `${Number(result.product_count).toLocaleString('es')} códigos incluidos`
  heading.append(element('p', '', `${groupSummary} · ${result.history_source} · ${historical.length} periodos`))
  wrapper.append(heading)

  if (result.forecast_error) wrapper.append(feedback('warning', result.forecast_error))
  if (result.warnings?.length) {
    const warnings = element('ul', 'dashboard-native-forecast-warnings')
    result.warnings.forEach((warning) => warnings.append(element('li', '', warning)))
    wrapper.append(warnings)
  }

  wrapper.append(renderForecastKpis(result))
  wrapper.append(renderForecastChart(result))
  const legend = element('div', 'dashboard-native-forecast-legend')
  legend.append(
    forecastLegendItem('real', 'Ventas reales'),
    forecastLegendItem('estimated', 'Pronóstico · estimación'),
  )
  wrapper.append(legend)

  const tableRecords = historical.map((point) => ({
    Periodo: point.period,
    'Ventas históricas': forecastNumber(point.value),
    Pronóstico: '—',
  }))
  projected.forEach((point, index) => tableRecords.push({
    Periodo: forecastPeriod(point, index),
    'Ventas históricas': '—',
    Pronóstico: forecastNumber(point.value),
  }))
  const table = element('div', 'dashboard-native-forecast-table')
  table.append(dataTable(
    ['Periodo', 'Ventas históricas', 'Pronóstico'], tableRecords,
    { className: 'native-data-table dashboard-native-forecast-data-table' },
  ))
  wrapper.append(table)

  const details = document.createElement('details')
  details.className = 'dashboard-native-forecast-details'
  details.append(element('summary', '', 'Ver métricas, evaluación de modelos y análisis AREX'))
  const additional = element('div', 'dashboard-native-forecast-details-content')
  const descriptive = element('div', 'dashboard-native-metrics dashboard-native-forecast-statistics')
  for (const key of ['variacion_ultimo_periodo', 'variacion_total', 'desviacion_estandar', 'coeficiente_variacion']) {
    const value = result.statistics?.[key]
    if (value !== null && value !== undefined) descriptive.append(metricCard(key, value))
  }
  if (descriptive.childElementCount) additional.append(descriptive)

  const modelSummary = element('div', 'dashboard-native-forecast-model-summary')
  const automatic = result.automatic_method_label
    ? `Automático: ${result.automatic_method_label} (${result.selection_criterion ?? 'error temporal'}).`
    : result.automatic_reason ?? 'Sin evidencia suficiente para declarar un ganador automático.'
  const fallback = forecast.method === 'auto' && !result.automatic_method_label
  modelSummary.append(
    element('strong', '', `${fallback ? 'Método de respaldo utilizado' : 'Método utilizado'}: ${result.selected_method_label ?? 'No disponible'}`),
    element('span', '', automatic),
  )
  if (result.model_parameters?.ponderaciones_porcentaje) {
    modelSummary.append(element('p', '', `Pesos WMA (antiguo → reciente): ${result.model_parameters.ponderaciones_porcentaje.map((weight) => `${weight}%`).join(' · ')}`))
  }
  additional.append(modelSummary)

  const methodRecords = (result.methods ?? []).map((method) => ({
    Método: method.metodo,
    Estado: method.disponible ? 'Evaluado' : `No disponible · ${method.motivo ?? 'sin datos suficientes'}`,
    Validaciones: method.validaciones,
    MAE: method.mae === null ? '—' : forecastNumber(method.mae),
    WAPE: method.wape === null ? '—' : `${forecastNumber(method.wape)}%`,
    'Forecast Bias': method.bias === null ? '—' : `${forecastNumber(method.bias)}%`,
  }))
  if (methodRecords.length) {
    const comparison = element('div', 'dashboard-native-forecast-comparison')
    comparison.append(element('h4', '', 'Comparación temporal de métodos'), dataTable(
      ['Método', 'MAE', 'WAPE', 'Forecast Bias', 'Validaciones', 'Estado'], methodRecords,
    ))
    additional.append(comparison)
  }

  const insight = element('div', 'dashboard-native-forecast-insight')
  const interpretation = forecast.interpretation || result.interpretation
  const sourceLabel = forecast.interpretation ? 'ASISTENTE AREX' : 'ANÁLISIS ESTADÍSTICO AREX · CÁLCULO'
  insight.append(element('span', 'data-native-kicker', sourceLabel), element('p', '', interpretation))
  const interpretButton = button(
    forecast.interpretationLoading ? 'Consultando AREX…' : 'Explicar con AREX',
    'data-native-button data-native-button--outline dashboard-native-forecast-interpret',
    () => { void runForecastInterpretation(forecast, container) },
    { disabled: forecast.interpretationLoading },
  )
  insight.append(interpretButton)
  if (forecast.interpretationError) insight.append(feedback('warning', forecast.interpretationError))
  additional.append(insight)
  details.append(additional)
  wrapper.append(details)
  return wrapper
}

function renderForecasting(panel) {
  const container = state.container
  const forecast = state.forecast
  const section = element('section', 'data-native-card dashboard-native-forecast')
  forecast.host = section
  const header = element('div', 'dashboard-native-chart-heading dashboard-native-forecast-header')
  const title = element('div')
  title.append(element('span', 'data-native-kicker', 'FORECASTING DE VENTAS'),
    element('h2', '', 'Pronóstico estadístico de ventas'))
  const toggle = button('', 'data-native-button data-native-button--outline dashboard-native-chart-toggle', () => {
    forecast.maximized = !forecast.maximized
    updateSize()
    if (!forecast.maximized) header.scrollIntoView({ block: 'nearest' })
  })
  function updateSize() {
    section.classList.toggle('dashboard-native-forecast--maximized', forecast.maximized)
    toggle.textContent = forecast.maximized ? 'Minimizar' : 'Maximizar'
    toggle.setAttribute('aria-expanded', String(forecast.maximized))
    toggle.setAttribute('aria-label', `${toggle.textContent} pronóstico estadístico de ventas`)
  }
  updateSize()
  header.append(title, toggle)
  section.append(header, element('p', 'dashboard-native-forecast-description', 'Pronóstico de demanda basado en comportamientos históricos reales. Los horizontes de 60 y 90 días se aproximan a dos y tres períodos mensuales.'))

  const controls = element('div', 'dashboard-native-forecast-controls')
  const level = selectInput('forecast-level', [
    { value: 'codigo', label: 'Código de producto' },
    { value: 'familia', label: 'Familia' },
    { value: 'marca', label: 'Marca' },
  ], forecast.level)
  level.addEventListener('change', () => {
    const next = emptyForecastState()
    next.level = level.value
    next.maximized = forecast.maximized
    next.method = forecast.method
    next.window = forecast.window
    next.horizon = forecast.horizon
    next.sourceKey = forecast.sourceKey
    state.forecast = next
    render(container)
  })
  controls.append(field('Nivel de análisis', level, 'dashboard-native-forecast-field'))

  const search = textInput({
    name: 'forecast-search', value: forecast.query, placeholder: 'Escribe al menos 2 caracteres',
    maxLength: 120, autocomplete: 'off',
  })
  search.setAttribute('aria-label', 'Buscar por código, descripción, familia o marca')
  search.setAttribute('aria-autocomplete', 'list')
  search.addEventListener('input', () => {
    forecast.query = search.value
    forecast.selected = null
    forecast.result = null
    forecast.error = ''
    forecast.interpretation = ''
    forecast.interpretationError = ''
    forecast.suggestions = []
    forecast.searchError = ''
    forecast.searching = forecast.query.trim().length >= 2
    forecast.searchGeneration += 1
    forecast.analysisGeneration += 1
    forecast.interpretationGeneration += 1
    forecast.loading = false
    forecast.interpretationLoading = false
    selectionLabel.textContent = 'Selecciona un resultado de búsqueda para iniciar el análisis.'
    analyze.disabled = true
    section.querySelector('.dashboard-native-forecast-results')?.remove()
    if (forecast.timer) window.clearTimeout(forecast.timer)
    renderForecastSuggestions(suggestions, forecast)
    forecast.timer = window.setTimeout(() => { void searchForecastOptions(forecast, forecast.query) }, 250)
  })
  controls.append(field('Buscar selección', search, 'dashboard-native-forecast-field dashboard-native-forecast-search-field'))

  const method = selectInput('forecast-method', [
    { value: 'auto', label: 'Automático · mejor validación' },
    { value: 'sma', label: 'Media móvil simple (SMA)' },
    { value: 'wma', label: 'Media móvil ponderada (WMA)' },
    { value: 'ses', label: 'Suavizamiento exponencial (SES)' },
    { value: 'holt', label: 'Holt amortiguado' },
    { value: 'holt_winters', label: 'Holt-Winters estacional' },
    { value: 'croston', label: 'Croston · demanda intermitente' },
    { value: 'sba', label: 'Croston SBA' },
  ], forecast.method)
  method.addEventListener('change', () => {
    forecast.method = method.value
    forecast.result = null
    forecast.interpretation = ''
    forecast.interpretationError = ''
    forecast.interpretationGeneration += 1
    forecast.interpretationLoading = false
    render(container)
  })
  controls.append(field('Método', method, 'dashboard-native-forecast-field'))

  const windowSize = selectInput('forecast-window', [
    { value: '3', label: '3 períodos' }, { value: '6', label: '6 períodos' }, { value: '12', label: '12 períodos' },
  ], String(forecast.window))
  windowSize.addEventListener('change', () => {
    forecast.window = Number(windowSize.value)
    forecast.result = null
    forecast.interpretation = ''
    forecast.interpretationError = ''
    forecast.interpretationGeneration += 1
    forecast.interpretationLoading = false
    render(container)
  })
  controls.append(field('Ventana SMA y WMA', windowSize, 'dashboard-native-forecast-field'))
  const horizon = selectInput('forecast-horizon', [
    { value: '1', label: '30 días · aprox. 1 mes' },
    { value: '2', label: '60 días · aprox. 2 meses' },
    { value: '3', label: '90 días · aprox. 3 meses' },
  ], String(forecast.horizon))
  horizon.addEventListener('change', () => {
    forecast.horizon = Number(horizon.value)
    forecast.result = null
    forecast.interpretation = ''
    forecast.interpretationError = ''
    forecast.interpretationGeneration += 1
    forecast.interpretationLoading = false
    render(container)
  })
  controls.append(field('Horizonte', horizon, 'dashboard-native-forecast-field'))
  section.append(controls)
  const methodDescriptions = {
    auto: 'Evalúa los métodos disponibles mediante validación temporal progresiva y selecciona el de menor WAPE cuando hay evidencia suficiente.',
    sma: `Media aritmética de los últimos ${forecast.window} períodos reales disponibles.`,
    wma: `Media ponderada de los últimos ${forecast.window} períodos disponibles, con mayor peso para los más recientes.`,
    ses: 'Suavizamiento exponencial simple; estima el nivel y pondera más los datos recientes. El parámetro alfa se estima con los datos disponibles.',
    holt: 'Modelo de Holt amortiguado: estima nivel y tendencia, reduciendo gradualmente la tendencia hacia el horizonte.',
    holt_winters: 'Modelo Holt-Winters: estima nivel, tendencia y estacionalidad anual; requiere al menos 24 períodos.',
    croston: 'Método de Croston para demanda intermitente; estima por separado el tamaño y el intervalo entre demandas.',
    sba: 'Corrección SBA de Croston para reducir el sesgo en demanda intermitente.',
  }
  section.append(element('p', 'dashboard-native-forecast-method-description', methodDescriptions[forecast.method]))
  const fittedParameters = forecast.result?.model_parameters
  if (fittedParameters) {
    const parameterLabels = { alpha: 'α', beta: 'β', gamma: 'γ', phi: 'φ', temporada: 'período estacional', intervalo: 'intervalo medio' }
    const parameterText = Object.entries(fittedParameters)
      .filter(([key, value]) => parameterLabels[key] && value !== null && value !== undefined && Number.isFinite(Number(value)))
      .map(([key, value]) => `${parameterLabels[key]} = ${Number(value).toFixed(3)}`)
    if (fittedParameters.ponderaciones_porcentaje) {
      parameterText.push(`pesos WMA antiguo → reciente = ${fittedParameters.ponderaciones_porcentaje.join('%, ')}%`)
    }
    if (parameterText.length) section.append(element('p', 'dashboard-native-forecast-method-description', `Parámetros estimados: ${parameterText.join(' · ')}.`))
  }
  section.append(element('p', 'dashboard-native-forecast-history-note', 'El histórico mensual se ordena de M.12 (más antiguo) a M.1 (más reciente). La ventana elegida se aplica a las medias móviles simple y ponderada.'))

  const suggestions = element('div', 'dashboard-native-forecast-suggestions')
  suggestions.setAttribute('role', 'listbox')
  search.setAttribute('aria-controls', 'forecast-suggestions')
  suggestions.id = 'forecast-suggestions'
  forecast.suggestionHost = suggestions
  section.append(suggestions)
  renderForecastSuggestions(suggestions, forecast)

  const selectionLabel = element('p', 'dashboard-native-forecast-selected')
  selectionLabel.textContent = forecast.selected ? `Selección: ${forecast.selected.label}` : 'Selecciona un resultado de búsqueda para iniciar el análisis.'
  section.append(selectionLabel)
  const analyze = button(forecast.loading ? 'Calculando…' : 'Generar pronóstico', 'data-native-button data-native-button--primary dashboard-native-forecast-run', () => {
    void runForecastAnalysis(forecast, container)
  }, { disabled: forecast.loading || !forecast.selected?.value })
  section.append(analyze)
  if (forecast.error) section.append(feedback('error', forecast.error))
  if (forecast.loading) section.append(feedback('info', 'Evaluando modelos con validación temporal…'))
  if (forecast.result) section.append(renderForecastResult(forecast.result, forecast, container))
  panel.append(section)
  if (forecast.result) focusRequestedChart(section.lastElementChild, '@forecast')
}

function renderTable(title, records) {
  if (!Array.isArray(records) || !records.length) return null
  const card = element('article', 'data-native-card dashboard-native-table-card')
  card.append(element('h3', '', title))
  const columns = Object.keys(records[0])
  card.append(dataTable(columns, records.slice(0, 100), { emptyText: 'Sin registros.' }))
  return card
}

function renderMissing(category, container) {
  const entries = category.unavailable ?? []
  if (!entries.length) return
  const details = element('details', 'dashboard-native-missing')
  details.append(element('summary', '', `Información no disponible (${entries.length})`))
  const list = element('ul')
  entries.forEach((item) => {
    const row = element('li')
    row.append(element('strong', '', `${item.item.replaceAll('_', ' ')}: `), document.createTextNode(item.reason))
    list.append(row)
  })
  details.append(list)
  container.append(details)
}

function renderCategory(container) {
  const current = state
  const result = current.result
  if (!result) {
    if (current.loading) container.append(feedback('info', 'Pandas está preparando los indicadores de la fuente…'))
    else if (current.error) container.append(feedback('error', current.error))
    else container.append(feedback('info', 'No hay una fuente activa. Carga o integra los datos desde Datos lineal; no se mostrarán datos de demostración.'))
    return
  }
  const category = result.categories?.[current.activeTab]
  if (!category) {
    container.append(feedback('error', 'El backend no devolvió esta categoría.'))
    return
  }
  if (current.activeTab === 'ventas' || current.activeTab === 'inventario') {
    const controls = element('div', 'dashboard-native-analysis-controls')
    if (current.activeTab === 'ventas') {
      const granularity = selectInput('granularity', ['Diaria', 'Mensual', 'Anual'], current.granularity)
      granularity.addEventListener('change', () => {
        state.granularity = granularity.value
        savePreferences(current.source?.dataset_id)
        void refreshAnalysis(current.container, getDashboardDataset())
      })
      controls.append(granularity)
    } else {
      const label = element('label', 'dashboard-native-transit-toggle')
      const checkbox = document.createElement('input')
      checkbox.type = 'checkbox'
      checkbox.checked = current.includeTransit
      checkbox.addEventListener('change', () => {
        state.includeTransit = checkbox.checked
        savePreferences(current.source?.dataset_id)
        void refreshAnalysis(current.container, getDashboardDataset())
      })
      label.append(checkbox, element('span', '', 'Incluir stock en tránsito'))
      controls.append(label)
    }
    container.append(controls)
  }
  if (!category.available && !category.unavailable?.length) {
    container.append(feedback('info', 'No hay indicadores suficientes para esta fuente.'))
    if (current.activeTab !== 'ventas') return
  }
  const metrics = element('div', 'dashboard-native-metrics')
  for (const [key, value] of Object.entries(category.kpis ?? {})) {
    if (value !== null && value !== undefined) metrics.append(metricCard(key, value, result.currency))
  }
  if (metrics.childElementCount) container.append(metrics)
  if (current.activeTab === 'vendedores') {
    container.append(feedback('info', 'El módulo Vendedores conserva sus fuentes y mapeos independientes. Sus registros no se combinan con inventario si no existe una relación configurada.'))
  }
  const charts = Object.entries(category.charts ?? {}).filter(([, chart]) => chart.available && chart.data?.length)
  if (charts.length) {
    const grid = element('div', 'dashboard-native-chart-grid')
    charts.forEach(([key, chart]) => grid.append(renderChart(key, chart)))
    container.append(grid)
  }
  const tableTitles = { attention: 'Artículos que requieren atención', suggestions: 'Sugerencias de compra proyectadas', low_rotation: 'Artículos de menor rotación' }
  for (const [key, records] of Object.entries(category.tables ?? {})) {
    const table = renderTable(tableTitles[key] ?? key.replaceAll('_', ' '), records)
    if (table) container.append(table)
  }
  renderMissing(category, container)
  if (current.activeTab === 'ventas') renderForecasting(container)
}

function render(container) {
  state.container = container
  container.replaceChildren()
  const header = element('header', 'data-native-heading dashboard-native-heading')
  const titleRow = element('div', 'dashboard-native-title-row')
  titleRow.append(element('h1', '', 'Centro de análisis'))
  if (state.source && state.sourceMode === 'traditional') {
    titleRow.append(button(state.loading ? 'Actualizando…' : 'Actualizar análisis', 'data-native-button data-native-button--outline', () => { void refreshAnalysis(container, getDashboardDataset()) }, { disabled: state.loading }))
  }
  header.append(titleRow, element('p', '', 'Transformamos tus datos en conocimiento estratégico para impulsar mejores decisiones.'))
  container.append(header)
  const sourceMode = selectInput('dashboard-source-mode', [
    { value: 'traditional', label: 'Dataset de Datos Lineal / Excel' },
    { value: 'published', label: 'Modelo empresarial publicado' },
    { value: 'predictive', label: 'Forecasting · modelo publicado' },
  ], state.sourceMode ?? 'traditional')
  sourceMode.setAttribute('aria-label', 'Origen del análisis')
  sourceMode.addEventListener('change', () => {
    state.sourceMode = sourceMode.value
    if (state.sourceMode === 'traditional') {
      publishedDashboard?.dispose()
      publishedDashboard = null
      render(container)
      void refreshAnalysis(container, getDashboardDataset())
    } else {
      state.generation += 1
      state.loading = false
      state.sourceKey = ''
      state.result = null
      state.error = ''
      render(container)
    }
  })
  container.append(field('Origen del análisis', sourceMode, 'dashboard-native-source-mode'))
  if (state.sourceMode === 'predictive') {
    publishedDashboard?.dispose()
    publishedDashboard = null
    renderPredictive(container, state.accessToken, renderForecastChart)
    return
  }
  if (state.sourceMode === 'published') {
    const workspace = element('div', 'dashboard-intelligence-host')
    container.append(workspace)
    if (!publishedDashboard || publishedDashboard.isDisposed()) publishedDashboard = createDashboardIntelligence(state.accessToken)
    publishedDashboard.render(workspace)
    return
  }
  if (publishedDashboard) {
    publishedDashboard.dispose()
    publishedDashboard = null
  }
  if (state.salesMonths || Object.keys(state.agentFilters ?? {}).length) {
    if (state.salesMonths) container.append(button('Series de ventas · últimos ' + state.salesMonths + ' meses ×', 'data-native-button', () => {
      state.salesMonths = null
      void refreshAnalysis(container, getDashboardDataset())
    }))
    for (const [column, value] of Object.entries(state.agentFilters)) {
      container.append(button(column + ' · ' + value + ' ×', 'data-native-button', () => {
        delete state.agentFilters[column]
        void refreshAnalysis(container, getDashboardDataset())
      }))
    }
    container.append(button('Quitar filtros', 'data-native-button', () => {
      state.salesMonths = null
      state.agentFilters = {}
      void refreshAnalysis(container, getDashboardDataset())
    }))
  }
  const tabs = element('div', 'dashboard-native-tabs')
  tabs.setAttribute('role', 'tablist')
  tabs.setAttribute('aria-label', 'Categorías del centro de análisis')
  for (const [id, label] of dashboardTabs) {
    const active = state.activeTab === id
    const tab = button(label, `dashboard-native-tab${active ? ' dashboard-native-tab--active' : ''}`, () => {
      state.activeTab = id
      render(container)
    })
    tab.id = `dashboard-tab-${id}`
    tab.setAttribute('role', 'tab')
    tab.setAttribute('aria-selected', String(active))
    tab.setAttribute('aria-controls', 'dashboard-tab-panel')
    tab.tabIndex = active ? 0 : -1
    tab.addEventListener('keydown', (event) => {
      const index = dashboardTabs.findIndex(([tabId]) => tabId === id)
      let next
      if (event.key === 'ArrowRight') next = (index + 1) % dashboardTabs.length
      else if (event.key === 'ArrowLeft') next = (index - 1 + dashboardTabs.length) % dashboardTabs.length
      else if (event.key === 'Home') next = 0
      else if (event.key === 'End') next = dashboardTabs.length - 1
      else return
      event.preventDefault()
      state.activeTab = dashboardTabs[next][0]
      render(container)
      container.querySelector(`#dashboard-tab-${state.activeTab}`)?.focus()
    })
    tabs.append(tab)
  }
  container.append(tabs)
  const panel = element('section', 'dashboard-native-tab-panel')
  panel.id = 'dashboard-tab-panel'
  panel.setAttribute('role', 'tabpanel')
  panel.setAttribute('aria-labelledby', `dashboard-tab-${state.activeTab}`)
  panel.tabIndex = 0
  renderCategory(panel)
  container.append(panel)
}

async function refreshAnalysis(container, source) {
  const current = state
  if (!source?.dataset_id) {
    current.source = null
    current.result = null
    current.sourceKey = ''
    render(container)
    return
  }
  const key = sourceKey(source)
  if (current.loading && current.sourceKey === key) return
  const generation = ++current.generation
  current.source = source
  current.sourceKey = key
  current.result = null
  current.loading = true
  current.error = ''
  render(container)
  try {
    const result = await requestApi('/api/v1/dashboard/analysis', {
      method: 'POST',
      token: current.accessToken,
      body: {
        dataset_id: source.dataset_id,
        mapping: source.mapping ?? {},
        granularity: current.granularity,
        include_transit: current.includeTransit, filters: current.agentFilters ?? {}, sales_months: current.salesMonths,
      },
    })
    if (state !== current || generation !== current.generation) return
    current.result = result
  } catch (error) {
    if (state === current && generation === current.generation) current.error = error instanceof Error ? error.message : 'No se pudo analizar la fuente activa.'
  } finally {
    if (state === current && generation === current.generation) {
      current.loading = false
      render(container)
    }
  }
}

export function renderDashboard(container, accessToken) {
  bindAgent('dashboard', () => ({ source: getDashboardDataset(), tab: state.activeTab, granularity: state.granularity, include_transit: state.includeTransit, filters: state.agentFilters ?? {}, sales_months: state.salesMonths, selected: state.forecast.selected ? [state.forecast.selected.value] : [] }), {
    'dashboard-invalidated': () => {
      state.forecast = emptyForecastState()
      if (state.sourceMode === 'traditional') void refreshAnalysis(container, getDashboardDataset())
    }
  })
  if (state.accessToken && state.accessToken !== accessToken) {
    publishedDashboard?.dispose()
    publishedDashboard = null
    state = emptyState()
  }
  state.accessToken = accessToken
  const source = getDashboardDataset()
  const target = dashboardDestination()
  if (target?.saved && target.saved.company === getActiveCompanyId()) {
    publishedDashboard?.dispose()
    state.sourceMode = 'published'
    publishedDashboard = createDashboardIntelligence(accessToken, target.saved)
  }
  if (target?.forecast || target?.chart) state.sourceMode = 'traditional'
  if (target?.tab) state.activeTab = target.tab
  if (target) state.focusChart = target.forecast ? '@forecast' : target.chart
  if (target?.filters || state.source?.dataset_id !== source?.dataset_id) {
    state.salesMonths = target?.sales_months ?? null
    state.agentFilters = target?.filters ?? {}
    state.sourceKey = ''
    state.loading = false
  }
  if (state.preferenceDataset !== (source?.dataset_id ?? '')) restorePreferences(source?.dataset_id)
  if (target?.filters && ['Diaria', 'Mensual', 'Anual'].includes(target.granularity)) {
    state.granularity = target.granularity
    state.includeTransit = target.include_transit === true
  }
  const forecastSourceKey = source ? JSON.stringify([source.dataset_id, source.mapping ?? {}]) : ''
  if (state.forecast.sourceKey !== forecastSourceKey) {
    state.forecast = emptyForecastState()
    state.forecast.sourceKey = forecastSourceKey
  }
  if (target?.forecast) {
    const { level, selection, result, method, horizon, window } = target.forecast
    state.forecast = { ...emptyForecastState(), sourceKey: forecastSourceKey, level, query: selection,
      selected: { value: selection, label: selection }, result, method, horizon, window }
  }
  const key = sourceKey(source)
  if (state.sourceMode === 'traditional' && key !== state.sourceKey) {
    void refreshAnalysis(container, source)
    return
  }
  render(container)
}

export function disposeDashboard() {
  unbindAgent()
  publishedDashboard?.dispose()
  publishedDashboard = null
  state.generation += 1
  state = emptyState()
}

