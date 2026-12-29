import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'

const SUBTABS = [
  ['explorer', 'Explorador'],
  ['measures', 'Medidas'],
  ['indicators', 'Biblioteca de Indicadores'],
  ['dimensions', 'Dimensiones y jerarquías'],
  ['temporal', 'Inteligencia temporal'],
  ['saved', 'Consultas guardadas'],
  ['diagnostics', 'Diagnóstico'],
]

const OPERATORS = [
  ['eq', 'Es igual a'], ['ne', 'Es distinto de'], ['gt', 'Mayor que'], ['gte', 'Mayor o igual'],
  ['lt', 'Menor que'], ['lte', 'Menor o igual'], ['contains', 'Contiene'], ['in', 'Lista'],
  ['between', 'Entre'], ['is_null', 'Es nulo'], ['not_null', 'No es nulo'],
]

const TEMPORAL_OPERATIONS = [
  ['mtd', 'Mes a la fecha'], ['qtd', 'Trimestre calendario a la fecha'], ['fiscal_qtd', 'Trimestre fiscal a la fecha'], ['ytd', 'Año a la fecha'],
  ['fiscal_ytd', 'Año fiscal a la fecha'], ['previous_month', 'Mes anterior'],
  ['previous_quarter', 'Trimestre anterior'],
  ['last_n_days', 'Últimos N días'], ['last_n_months', 'Últimos N meses'],
]

function uid() {
  return globalThis.crypto?.randomUUID?.() ?? `semantic-${Date.now()}-${Math.random().toString(16).slice(2)}`
}

function checkbox(label, checked, onChange, value) {
  const wrapper = element('label', 'analytics-check')
  const input = document.createElement('input')
  input.type = 'checkbox'
  input.checked = checked
  input.value = value
  input.addEventListener('change', () => onChange(input.checked))
  wrapper.append(input, element('span', '', label))
  return wrapper
}

function renderMatrix(result, catalog, query, onDrillThrough) {
  const matrix = query.matrix
  if (!matrix?.column_dimension_id || !matrix.measure_id) return null
  const data = result.matrix
  if (!data) return feedback('warning', 'La matriz requiere una dimensión y medida incluidas y una consulta ejecutada.')
  const columnDimension = catalog.dimensions.find((item) => item.dimension_id === data.column_dimension_id)
  const rowDimensions = data.row_dimension_ids.map((id) => catalog.dimensions.find((item) => item.dimension_id === id)).filter(Boolean)
  if (!columnDimension) return feedback('warning', 'La dimensión de columnas de la matriz ya no está disponible.')
  const rowLabel = rowDimensions.length ? rowDimensions.map((item) => item.name).join(' · ') : 'Total'
  const columnLabelCounts = new Map()
  data.columns.forEach((item) => {
    const label = String(item.label ?? '(Nulo)')
    columnLabelCounts.set(label, (columnLabelCounts.get(label) ?? 0) + 1)
  })
  const columnTitle = (item) => {
    const label = String(item.label ?? '(Nulo)')
    return `${columnDimension.name}: ${label}${columnLabelCounts.get(label) > 1 ? ` · ${item.key ?? '(sin clave)'}` : ''}`
  }
  const rowLabels = data.rows.map((item) => rowDimensions.map((dimension) => String(item.labels?.[dimension.dimension_id] ?? '(Nulo)')).join(' · ') || 'Total')
  const rowLabelCounts = new Map()
  rowLabels.forEach((label) => rowLabelCounts.set(label, (rowLabelCounts.get(label) ?? 0) + 1))
  const valueColumns = data.columns.map(columnTitle)
  const columns = [rowLabel, ...valueColumns, 'Total']
  const rows = data.rows.map((item, index) => {
    let display = rowLabels[index]
    if (rowLabelCounts.get(display) > 1) {
      display += ` · ${rowDimensions.map((dimension) => item.keys?.[dimension.dimension_id] ?? '(sin clave)').join(' / ')}`
    }
    const row = { [rowLabel]: display }
    data.columns.forEach((column) => { row[columnTitle(column)] = item.cells?.[column.token] ?? null })
    row.Total = item.total
    return row
  })
  const totalsRow = { [rowLabel]: 'Total' }
  data.columns.forEach((column) => { totalsRow[columnTitle(column)] = data.column_totals?.[column.token] ?? null })
  totalsRow.Total = data.grand_total
  rows.push(totalsRow)
  const matrixView = element('section', 'analytics-matrix-view')
  matrixView.append(element('h4', '', 'Matriz analítica · totales recalculados en el backend'))
  if (data.truncated_columns) matrixView.append(feedback('warning', `Se omitieron ${data.truncated_columns} columnas adicionales; limita la cardinalidad o agrega filtros.`))
  matrixView.append(dataTable(columns, rows, { wrapperClassName: 'native-table-wrap analytics-result-table' }))
  const cells = element('div', 'analytics-drill-actions')
  let actionCount = 0
  for (const row of data.rows) {
    for (const column of data.columns) {
      if (actionCount >= 100) break
      const dimensionKeys = { ...(row.keys ?? {}), [columnDimension.dimension_id]: column.key }
      const label = `${rowDimensions.map((item) => row.labels?.[item.dimension_id] ?? '(Nulo)').join(' · ') || 'Total'} × ${column.label ?? '(Nulo)'}`
      cells.append(button(`Investigar ${label}`, 'data-native-button data-native-button--outline', () => onDrillThrough(data.measure_id, dimensionKeys), { type: 'button' }))
      actionCount += 1
    }
    if (actionCount >= 100) break
  }
  if (cells.childElementCount) matrixView.append(cells)
  if (data.total_rows * data.columns.length > actionCount) matrixView.append(feedback('info', `Se muestran acciones de detalle para ${actionCount} celdas; limita filas/columnas para investigar otras.`))
  return matrixView
}

function svgNode(name, attributes = {}, text = '') {
  const node = document.createElementNS('http://www.w3.org/2000/svg', name)
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, String(value))
  if (text !== '') node.textContent = String(text)
  return node
}

function percentageShare(value, total) {
  const denominator = Number(total)
  if (!Number.isFinite(denominator) || denominator === 0) return null
  const percentage = (value / denominator) * 100
  return Number.isFinite(percentage) ? `${percentage.toLocaleString('es-DO', { maximumFractionDigits: 1 })}%` : null
}

function appendExtrudedBar(svg, { x, y, width, height, color, negative = false }) {
  const depth = Math.min(7, Math.max(1.25, height * .32))
  const direction = negative ? -1 : 1
  const offset = depth * direction
  const sideX = negative ? x : x + width
  const body = svgNode('rect', {
    class: 'analytics-chart-bar analytics-chart-bar--body', x, y, width, height,
    fill: color, rx: Math.min(3, height / 2),
  })
  svg.append(body)
  const side = svgNode('polygon', {
    class: 'analytics-chart-bar-face analytics-chart-bar-face--side',
    points: `${sideX},${y} ${sideX + offset},${y - depth} ${sideX + offset},${y + height - depth} ${sideX},${y + height}`,
    fill: color, opacity: .58, 'aria-hidden': 'true',
  })
  const top = svgNode('polygon', {
    class: 'analytics-chart-bar-face analytics-chart-bar-face--top',
    points: `${x},${y} ${x + offset},${y - depth} ${x + width + offset},${y - depth} ${x + width},${y}`,
    fill: color, opacity: .78, 'aria-hidden': 'true',
  })
  svg.append(side, top)
  return {
    body,
    depth,
    labelX: negative ? x - depth - 6 : x + width + depth + 6,
    labelAnchor: negative ? 'end' : 'start',
  }
}

function renderKpi(result, catalog, visualization, query, onDrillThrough, busy) {
  const measure = catalog.measures.find((item) => item.measure_id === visualization.measure_id)
  if (!measure) return feedback('warning', 'Selecciona una medida disponible para la tarjeta KPI.')
  const current = result.totals?.[measure.name] ?? null
  const comparable = result.comparison?.totals?.[measure.name] ?? null
  const absolute = result.comparison?.absolute_change?.[measure.name] ?? null
  const percent = result.comparison?.percent_change?.[measure.name] ?? null
  const card = element('section', 'analytics-kpi-card')
  card.setAttribute('aria-label', `Indicador ${measure.name}`)
  card.append(element('h4', '', measure.name))
  card.append(element('strong', 'analytics-kpi-value', current === null ? 'No disponible' : `${current} ${measure.unit || measure.currency || ''}`.trim()))
  card.append(element('span', '', `Comparable: ${comparable === null ? 'No disponible' : comparable}`))
  card.append(element('span', '', `Variación: ${absolute === null ? 'No disponible' : absolute}${percent === null ? '' : ` (${percent}%)`}`))
  const asOf = result.comparison?.current_window?.end ?? result.plan?.time_window?.end
  if (asOf) card.append(element('small', '', `Fecha de corte: ${asOf}`))
  const direction = visualization.trend_direction ?? 'neutral'
  const changeNumber = percent === null ? null : Number(percent)
  const interpretation = changeNumber === null || !Number.isFinite(changeNumber) || direction === 'neutral'
    ? 'Interpretación empresarial: neutral o sin comparación disponible.'
    : ((direction === 'higher_better') === (changeNumber >= 0) ? 'Señal favorable según la dirección configurada.' : 'Señal desfavorable según la dirección configurada.')
  card.append(element('small', '', interpretation))
  card.append(button('Investigar resultado', 'data-native-button data-native-button--outline', () => onDrillThrough(measure.measure_id, {}), { disabled: busy, type: 'button' }))
  return card
}

function renderAnalyticalChart(result, catalog, query, onDrillThrough, busy) {
  const visualization = query.visualization ?? { type: 'table' }
  const type = visualization.type
  if (type === 'table' || type === 'matrix') return null
  if (type === 'kpi') return renderKpi(result, catalog, visualization, query, onDrillThrough, busy)
  const dimension = catalog.dimensions.find((item) => item.dimension_id === visualization.dimension_id)
  if (!dimension || !query.dimension_ids.includes(dimension.dimension_id)) return feedback('warning', 'Selecciona una dimensión incluida en la consulta para graficar.')
  const measureIds = ['grouped_bar', 'stacked_bar'].includes(type)
    ? query.measure_ids
    : [visualization.measure_id].filter(Boolean)
  const measures = measureIds.map((id) => catalog.measures.find((item) => item.measure_id === id)).filter(Boolean)
  if (!measures.length) return feedback('warning', 'Selecciona al menos una medida para el gráfico.')
  if (type === 'stacked_bar' && new Set(measures.map((item) => `${item.unit ?? ''}|${item.currency ?? ''}`)).size > 1) {
    return feedback('warning', 'Las medidas de unidades o monedas distintas no se pueden apilar.')
  }
  const records = (result.records ?? []).filter((item) => !item.row_type || item.row_type === 'detail').slice(0, 40)
  if (!records.length) return feedback('info', 'No hay grupos visibles para representar en el gráfico.')
  const chart = element('section', 'analytics-chart')
  chart.append(element('h4', '', `${type.replaceAll('_', ' ')} · ${dimension.name}`))
  if (['bar_horizontal', 'grouped_bar', 'stacked_bar', 'column'].includes(type)) {
    chart.append(element('p', 'analytics-chart-share-caption', type === 'stacked_bar'
      ? 'Porcentaje de participación dentro del total apilado mostrado.'
      : 'Porcentaje calculado sobre el total completo con los filtros activos.'))
  }
  const values = records.flatMap((record) => measures.map((measure) => Number(record[measure.name]))).filter(Number.isFinite)
  const maxAbs = Math.max(1, ...values.map((value) => Math.abs(value)))
  const colors = ['var(--accent)', 'var(--success)', 'var(--warning)', 'var(--danger)', 'var(--info)']
  const isHorizontal = ['bar_horizontal', 'grouped_bar', 'stacked_bar'].includes(type)
  const rowHeight = isHorizontal ? Math.min(42, 270 / Math.max(1, records.length)) : 42
  const chartHeight = isHorizontal ? Math.max(128, 60 + records.length * rowHeight) : 340
  const svg = svgNode('svg', {
    viewBox: `0 0 760 ${chartHeight}`, role: 'img', 'aria-label': `Gráfico ${type} por ${dimension.name}`,
  })
  if (isHorizontal) svg.style.height = `${Math.max(180, Math.min(380, Math.round(chartHeight * 0.8)))}px`
  const labelCounts = new Map()
  records.forEach((record) => {
    const value = String(record[dimension.name] ?? '(Nulo)')
    labelCounts.set(value, (labelCounts.get(value) ?? 0) + 1)
  })
  const label = (record) => {
    const value = String(record[dimension.name] ?? '(Nulo)')
    const key = record.dimension_keys?.[dimension.dimension_id]
    return `${value}${labelCounts.get(value) > 1 ? ` · ${key ?? '(sin clave)'}` : ''}`.slice(0, 30)
  }
  if (isHorizontal) {
    const top = 36
    const hasNegativeValues = values.some((value) => value < 0)
    const baseline = hasNegativeValues ? 470 : 250
    const negativeWidth = hasNegativeValues ? 180 : 0
    const positiveWidth = hasNegativeValues ? 180 : 400
    const plotStart = baseline - negativeWidth
    const plotEnd = baseline + positiveWidth
    for (let tick = 0; tick <= 4; tick += 1) {
      const x = plotStart + (plotEnd - plotStart) * tick / 4
      svg.append(svgNode('line', {
        x1: x, y1: top - 8, x2: x, y2: chartHeight - 16,
        stroke: 'currentColor', opacity: tick === (hasNegativeValues ? 2 : 0) ? .34 : .1,
      }))
    }
    records.forEach((record, rowIndex) => {
      const y = top + rowIndex * rowHeight
      svg.append(svgNode('text', { x: 8, y: y + rowHeight * .65, fill: 'currentColor', 'font-size': 11 }, label(record)))
      let stackX = baseline
      let negativeX = baseline
      measures.slice(0, 5).forEach((measure, seriesIndex) => {
        const value = Number(record[measure.name])
        if (!Number.isFinite(value)) return
        const width = Math.abs(value) / maxAbs * (value < 0 ? negativeWidth : positiveWidth)
        const x = type === 'stacked_bar' ? (value < 0 ? negativeX - width : stackX) : (value < 0 ? baseline - width : baseline)
        const barHeight = Math.max(3, rowHeight / Math.min(5, measures.length) - 2)
        const barY = y + seriesIndex * (rowHeight / Math.min(5, measures.length))
        const geometry = appendExtrudedBar(svg, {
          x, y: barY, width, height: barHeight, color: colors[seriesIndex % colors.length], negative: value < 0,
        })
        const share = percentageShare(value, result.totals?.[measure.name])
        geometry.body.append(svgNode('title', {}, `${measure.name}: ${value}${share ? ` · ${share} del total filtrado` : ''}`))
        const rect = geometry.body
        rect.setAttribute('role', 'button')
        rect.setAttribute('tabindex', '0')
        rect.setAttribute('aria-label', `Investigar ${label(record)} · ${measure.name} · ${share ?? 'porcentaje no disponible'}`)
        rect.addEventListener('click', () => onDrillThrough(measure.measure_id, record.dimension_keys ?? {}))
        if (type !== 'stacked_bar') {
          const percentage = svgNode('text', {
            class: 'analytics-chart-percentage', x: geometry.labelX,
            y: barY + barHeight * .8, 'text-anchor': geometry.labelAnchor,
            'data-measure-id': measure.measure_id, 'data-share': share ?? 'unavailable',
          }, share ?? 'N/D')
          const shareDescription = share
            ? `${share} del total filtrado de ${measure.name}`
            : `No se puede calcular la participación de ${measure.name}: falta un total distinto de cero.`
          percentage.setAttribute('aria-label', shareDescription)
          percentage.setAttribute('title', shareDescription)
          svg.append(percentage)
        }
        if (type === 'stacked_bar' && value >= 0) stackX += width
        if (type === 'stacked_bar' && value < 0) negativeX -= width
      })
      if (type === 'stacked_bar') {
        const rowValues = measures.map((measure) => Number(record[measure.name]))
        const totals = measures.map((measure) => Number(result.totals?.[measure.name]))
        const canCalculateShare = rowValues.every((value) => Number.isFinite(value) && value >= 0)
          && totals.every((value) => Number.isFinite(value) && value >= 0)
        const share = canCalculateShare
          ? percentageShare(rowValues.reduce((sum, value) => sum + value, 0), totals.reduce((sum, value) => sum + value, 0))
          : null
        const percentage = svgNode('text', {
          class: 'analytics-chart-percentage', x: stackX + 13, y: y + rowHeight * .65,
          'text-anchor': 'start', 'data-share': share ?? 'unavailable',
        }, share ?? 'N/D')
        const shareDescription = share
          ? `${share} de la suma total apilada de medidas compatibles`
          : 'No se puede calcular la participación apilada con estos valores y totales.'
        percentage.setAttribute('aria-label', shareDescription)
        percentage.setAttribute('title', shareDescription)
        svg.append(percentage)
      }
    })
  } else {
    const left = 55
    const top = 30
    const bottom = 285
    const plotWidth = 680
    const plotHeight = 245
    svg.append(svgNode('line', { x1: left, y1: bottom, x2: left + plotWidth, y2: bottom, stroke: 'currentColor', opacity: .35 }))
    const points = records.map((record, index) => {
      const value = Number(record[measures[0].name])
      return { x: left + (records.length === 1 ? plotWidth / 2 : index * plotWidth / (records.length - 1)), y: bottom - (Number.isFinite(value) ? value / maxAbs * plotHeight : 0), value, label: label(record) }
    })
    if (type === 'column') {
      const columnPlotWidth = plotWidth
      const width = Math.max(4, columnPlotWidth / records.length * .55)
      points.forEach((point, index) => {
        const x = left + (records.length === 1 ? columnPlotWidth / 2 : index * columnPlotWidth / (records.length - 1)) - width / 2
        const y = Math.min(point.y, bottom)
        const height = Math.max(1, Math.abs(bottom - point.y))
        const geometry = appendExtrudedBar(svg, { x, y, width, height, color: colors[0] })
        const share = percentageShare(point.value, result.totals?.[measures[0].name])
        const rect = geometry.body
        rect.setAttribute('role', 'button')
        rect.setAttribute('tabindex', '0')
        rect.setAttribute('aria-label', `Investigar ${point.label} · ${measures[0].name} · ${share ?? 'porcentaje no disponible'}`)
        rect.append(svgNode('title', {}, `${measures[0].name}: ${point.value}${share ? ` · ${share} del total filtrado` : ''}`))
        rect.addEventListener('click', () => onDrillThrough(measures[0].measure_id, records[index].dimension_keys ?? {}))
        const percentageY = point.value < 0 ? y + height + geometry.depth + 12 : y - geometry.depth - 6
        const percentage = svgNode('text', {
          class: 'analytics-chart-percentage', x: x + width / 2 + geometry.depth / 2,
          y: percentageY, 'text-anchor': 'middle', 'data-measure-id': measures[0].measure_id,
          'data-share': share ?? 'unavailable',
        }, share ?? 'N/D')
        const shareDescription = share
          ? `${share} del total filtrado de ${measures[0].name}`
          : `No se puede calcular la participación de ${measures[0].name}: falta un total distinto de cero.`
        percentage.setAttribute('aria-label', shareDescription)
        percentage.setAttribute('title', shareDescription)
        svg.append(percentage)
      })
    } else {
      const pathData = points.map((point, index) => `${index ? 'L' : 'M'} ${point.x} ${point.y}`).join(' ')
      if (type === 'area' && points.length) svg.append(svgNode('path', { d: `${pathData} L ${points.at(-1).x} ${bottom} L ${points[0].x} ${bottom} Z`, fill: colors[0], opacity: .2 }))
      svg.append(svgNode('path', { d: pathData, fill: 'none', stroke: colors[0], 'stroke-width': 3 }))
      points.forEach((point, index) => {
        const circle = svgNode('circle', { cx: point.x, cy: point.y, r: 5, fill: colors[0], role: 'button', tabindex: 0 })
        circle.setAttribute('aria-label', `Investigar ${point.label} · ${measures[0].name}`)
        circle.addEventListener('click', () => onDrillThrough(measures[0].measure_id, records[index].dimension_keys ?? {}))
        svg.append(circle)
      })
    }
    points.forEach((point) => svg.append(svgNode('text', { x: point.x, y: 310, fill: 'currentColor', 'font-size': 10, 'text-anchor': 'middle' }, point.label)))
  }
  const legend = element('div', 'analytics-chart-legend')
  measures.forEach((measure, index) => {
    const item = element('span', '', measure.name)
    item.style.setProperty('--analytics-series-color', colors[index % colors.length])
    legend.append(item)
  })
  chart.append(svg, legend)
  if (busy) chart.append(feedback('info', 'La consulta de detalle está procesándose.'))
  if (result.total_rows > records.length) chart.append(feedback('info', `El gráfico muestra ${records.length} grupos de la página consultada; los totales permanecen calculados por el backend.`))
  return chart
}

function renderIndicatorLibrary({ catalog, library, selectedId, mappings, preview, searchText, category, busy,
  onSelect, onSearch, onCategory, onMappingChange, onPreview, onConfigure }) {
  const pane = element('div', 'analytics-management analytics-indicator-library')
  pane.append(element('h3', '', 'Biblioteca de Indicadores'))
  pane.append(feedback('info', 'Plantillas versionadas con fórmulas y requisitos explícitos. Las sugerencias nunca se aplican sin confirmación; un indicador sin datos suficientes no genera resultados ficticios.'))
  if (!library) {
    pane.append(feedback('info', 'Cargando plantillas autorizadas…'))
    return pane
  }
  const search = textInput({ name: 'indicator-search', value: searchText, placeholder: 'Buscar por nombre, descripción o categoría', maxLength: 100 })
  const categorySelect = selectInput('indicator-category', [
    { value: '', label: 'Todas las categorías' },
    ...library.categories.map((value) => ({ value, label: value })),
  ], category)
  const controls = element('div', 'analytics-indicator-filters')
  controls.append(field('Buscar indicadores', search, 'consolidation-config-field'), field('Categoría', categorySelect, 'consolidation-config-field'))
  pane.append(controls)
  const list = element('div', 'analytics-indicator-grid')
  const measures = catalog.measures.filter((item) => item.active)
  const cards = []
  for (const template of library.templates) {
    const card = element('article', 'data-native-card analytics-indicator-card')
    const status = template.availability === 'available' ? 'Hay sugerencias compatibles · confirmar mapeos' :
      template.availability === 'configurable' ? 'Configurable · sin mapeo sugerido completo' : 'No disponible · aún no hay medidas activas'
    card.searchText = `${template.name} ${template.description} ${template.category}`.toLocaleLowerCase()
    card.categoryValue = template.category
    card.append(element('span', 'analytics-indicator-category', template.category),
      element('h4', '', template.name), element('p', '', template.description),
      feedback(template.availability === 'not_available' ? 'warning' : 'info', status),
      element('p', 'analytics-indicator-formula', `Fórmula: ${template.formula}`),
      element('p', 'analytics-indicator-meta', `Granularidad: ${template.grain} · Agregación: ${template.aggregation} · Unidad: ${template.unit}`),
      element('p', 'analytics-indicator-meta', `Contexto temporal: ${template.temporal_context}`),
      element('p', 'analytics-indicator-meta', `Nulos: ${template.null_policy} · División por cero: ${template.division_by_zero}`),
      ...template.quality_requirements.map((item) => feedback('warning', `Requisito de calidad: ${item}`)),
      ...template.limitations.map((item) => feedback('info', `Limitación: ${item}`)))
    card.append(button(selectedId === template.id ? 'Indicador seleccionado' : 'Configurar indicador', 'data-native-button data-native-button--outline', () => onSelect(template.id), { disabled: busy, type: 'button' }))
    if (selectedId === template.id) {
      const wizard = element('section', 'analytics-indicator-wizard')
      wizard.append(element('h4', '', 'Asistente de configuración'),
        element('p', '', 'Elige una medida semántica por campo requerido. Ninguna sugerencia se confirma automáticamente.'))
      const name = textInput({ name: 'indicator-name', value: preview?.request?.template_id === template.id ? preview.request.name ?? template.name : template.name, maxLength: 120 })
      wizard.append(field('Nombre de la nueva medida', name, 'consolidation-config-field'))
      for (const input of template.fields) {
        const suggestions = new Set(template.suggested_measure_ids?.[input.id] ?? [])
        const choices = [
          { value: '', label: `Selecciona: ${input.label}` },
          ...measures.map((measure) => ({
            value: measure.measure_id,
            label: `${suggestions.has(measure.measure_id) ? 'Sugerencia · ' : ''}${measure.name} · ${measure.unit || measure.currency || measure.aggregation_type}`,
          })),
        ]
        const mapping = selectInput(`indicator-map-${template.id}-${input.id}`, choices, mappings?.[input.id] ?? '')
        mapping.addEventListener('change', () => onMappingChange(template.id, input.id, mapping.value))
        wizard.append(field(`${input.label}${input.required ? ' · obligatorio' : ' · opcional'}`, mapping, 'consolidation-config-field'))
      }
      const currency = textInput({ name: `indicator-currency-${template.id}`, value: preview?.request?.template_id === template.id ? preview.request.currency ?? '' : '', placeholder: 'Moneda ISO opcional', maxLength: 8 })
      const unit = textInput({ name: `indicator-unit-${template.id}`, value: preview?.request?.template_id === template.id ? preview.request.unit ?? template.unit : template.unit, maxLength: 80 })
      wizard.append(field('Moneda (si aplica)', currency, 'consolidation-config-field'), field('Unidad de resultado', unit, 'consolidation-config-field'))
      const selectedMappings = mappings ?? {}
      const ready = template.fields.filter((item) => item.required).every((item) => Boolean(selectedMappings[item.id]))
      const request = () => ({ template_id: template.id, mappings: { ...selectedMappings }, name: name.value.trim() || template.name, currency: currency.value.trim() || null, unit: unit.value.trim() || template.unit })
      wizard.append(button('Previsualizar indicador', 'data-native-button data-native-button--outline', () => onPreview(request()), { disabled: busy || !ready, type: 'button' }))
      const previewMatches = preview?.request?.template_id === template.id
        && JSON.stringify(preview.request.mappings) === JSON.stringify(selectedMappings)
        && preview.request.name === (name.value.trim() || template.name)
        && (preview.request.currency ?? null) === (currency.value.trim() || null)
        && (preview.request.unit ?? template.unit) === (unit.value.trim() || template.unit)
      const saveButton = button('Guardar como medida', 'data-native-button', () => onConfigure(request()), { disabled: busy || !ready || !previewMatches || !preview?.valid, type: 'button' })
      for (const input of [name, currency, unit]) input.addEventListener('input', () => { saveButton.disabled = true })
      wizard.append(saveButton)
      if (previewMatches) {
        wizard.append(feedback('success', `Preview validado · ${preview.formula}`))
        if (preview.result) {
          wizard.append(feedback('info', `${preview.result.total_rows} grupos · resultado calculado en el backend.`))
          if (preview.result.totals) wizard.append(dataTable(Object.keys(preview.result.totals), [preview.result.totals], { wrapperClassName: 'native-table-wrap analytics-totals-table' }))
          if (preview.result.records?.length) wizard.append(dataTable(preview.result.columns, preview.result.records.slice(0, 20), { wrapperClassName: 'native-table-wrap analytics-result-table' }))
        } else wizard.append(feedback('info', (preview.diagnostics ?? []).join(' ')))
      }
      card.append(wizard)
    }
    cards.push(card)
    list.append(card)
  }
  const applyFilter = () => {
    const term = search.value.trim().toLocaleLowerCase()
    cards.forEach((card) => { card.hidden = Boolean((term && !card.searchText.includes(term)) || (categorySelect.value && card.categoryValue !== categorySelect.value)) })
    onSearch(search.value)
    onCategory(categorySelect.value)
  }
  search.addEventListener('input', () => {
    const term = search.value.trim().toLocaleLowerCase()
    cards.forEach((card) => { card.hidden = Boolean((term && !card.searchText.includes(term)) || (categorySelect.value && card.categoryValue !== categorySelect.value)) })
    onSearch(search.value)
  })
  categorySelect.addEventListener('change', applyFilter)
  applyFilter()
  pane.append(list)
  return pane
}

function renderDrillthrough({ detail, request, busy, onClose, onPage, onSearch, onColumns, onSort }) {
  if (!detail) return null
  const panel = element('section', 'analytics-drillthrough-panel data-native-card')
  panel.append(element('h3', '', `Investigar resultado · ${detail.measure_name}`),
    element('p', '', `Fórmula: ${detail.formula}`),
    element('p', '', `Dimensiones: ${JSON.stringify(detail.dimensions)} · Filtros: ${JSON.stringify(detail.filters)} · Período: ${JSON.stringify(detail.time_context ?? detail.rolling_window ?? 'sin filtro temporal')}`),
    ...detail.diagnostics.map((item) => feedback('info', item)),
    button('Volver al explorador', 'data-native-button data-native-button--outline', onClose, { disabled: busy, type: 'button' }))
  const search = textInput({ name: 'drillthrough-search', value: request.search ?? '', placeholder: 'Buscar en columnas visibles', maxLength: 100 })
  panel.append(field('Búsqueda', search, 'consolidation-config-field'), button('Aplicar búsqueda', 'data-native-button data-native-button--outline', () => onSearch(search.value), { disabled: busy, type: 'button' }))
  for (const component of detail.components) {
    const section = element('section', 'analytics-drillthrough-component')
    section.append(element('h4', '', `${component.source_name} · ${component.total_rows.toLocaleString('es-DO')} filas · ${component.traceability}`))
    if (component.columns_truncated) section.append(feedback('warning', 'El selector de columnas muestra solo las primeras 200 columnas disponibles.'))
    const selected = request.columns_by_source?.[component.source_id] ?? component.columns
    const columnFields = element('fieldset', 'analytics-choice-list analytics-drillthrough-columns')
    columnFields.append(element('legend', '', 'Columnas visibles (máximo 25)'))
    for (const column of component.available_columns ?? component.columns) {
      columnFields.append(checkbox(column, selected.includes(column), () => {
        const next = selected.includes(column) ? selected.filter((item) => item !== column) : [...selected, column]
        onColumns(component.source_id, next.slice(0, 25))
      }, column))
    }
    section.append(columnFields)
    const sortField = selectInput(`drill-sort-${component.source_id}`, [
      { value: '', label: 'Sin ordenamiento' },
      ...selected.map((column) => ({ value: column, label: column })),
    ], request.sort_by_by_source?.[component.source_id]?.[0]?.field ?? '')
    const sortDirection = selectInput(`drill-sort-direction-${component.source_id}`, [
      { value: 'asc', label: 'Ascendente' }, { value: 'desc', label: 'Descendente' },
    ], request.sort_by_by_source?.[component.source_id]?.[0]?.direction ?? 'asc')
    section.append(field('Ordenar por', sortField, 'consolidation-config-field'), field('Dirección', sortDirection, 'consolidation-config-field'))
    section.append(button('Aplicar orden', 'data-native-button data-native-button--outline', () => onSort(component.source_id, sortField.value, sortDirection.value), { disabled: busy, type: 'button' }))
    section.append(dataTable(component.columns, component.records, { wrapperClassName: 'native-table-wrap analytics-result-table' }))
    section.append(element('span', '', `Mostrando ${component.records.length} de ${component.total_rows} · página ${Math.floor(component.offset / component.limit) + 1}`))
    section.append(button('Anterior', 'data-native-button data-native-button--outline', () => onPage(Math.max(0, component.offset - component.limit)), { disabled: busy || component.offset <= 0, type: 'button' }))
    section.append(button('Siguiente', 'data-native-button data-native-button--outline', () => onPage(component.offset + component.limit), { disabled: busy || component.offset + component.limit >= component.total_rows, type: 'button' }))
    panel.append(section)
  }
  return panel
}

function renderExplorer({ sources, catalog, query, result, busy, onQueryChange, onRunQuery, onSaveQuery, onExport,
  drillthrough, drillthroughRequest, onDrillThrough, onDrillPage, onCloseDrillthrough, onDrillSearch, onDrillColumns, onDrillSort }) {
  const pane = element('div', 'analytics-workspace')
  const factTables = catalog.tables.filter((table) => table.classification === 'fact' || table.classification === 'transactional')
  const sourceOptions = sources.map((source) => ({ value: source.source_id, label: `${source.logical_name} · ${source.rows.toLocaleString('es-DO')} filas` }))
  const factOptions = [
    { value: '__all_facts__', label: 'Todos los hechos · agregar independientemente' },
    ...(factTables.length ? factTables.map((table) => ({ value: table.source_id, label: table.name })) : sourceOptions),
  ]
  const currentFact = query.fact_source_id || '__all_facts__'
  const controls = element('aside', 'data-native-card analytics-explorer-controls')
  controls.append(element('h3', '', 'Configurar consulta'))
  const fact = selectInput('analytics-fact', factOptions, currentFact, { placeholder: 'Tabla de hechos' })
  fact.addEventListener('change', () => onQueryChange({
    ...query, fact_source_id: fact.value === '__all_facts__' ? null : fact.value,
    measure_ids: [], dimension_ids: [], filters: [], sort_by: [], time_context: null, matrix: null,
    share_scope: null, share_measure_id: null,
    rolling_window: null, visualization: { type: 'table' },
    drill_context: null, include_subtotals: false, offset: 0,
  }))
  controls.append(field('Tabla de hechos / granularidad', fact, 'consolidation-config-field'))
  const measures = catalog.measures.filter((item) => item.active && (currentFact === '__all_facts__' || item.source_id === currentFact))
  const measureList = element('fieldset', 'analytics-choice-list')
  measureList.append(element('legend', '', 'Medidas'))
  for (const measure of measures) {
    const sourceName = sources.find((item) => item.source_id === measure.source_id)?.logical_name ?? 'fuente'
    measureList.append(checkbox(`${measure.name} · ${sourceName} · ${measure.unit || measure.currency || measure.aggregation_type}`, query.measure_ids.includes(measure.measure_id), (checked) => {
      const selected = new Set(query.measure_ids)
      if (checked) selected.add(measure.measure_id)
      else selected.delete(measure.measure_id)
      const matrix = query.matrix?.measure_id === measure.measure_id && !checked ? null : query.matrix
      onQueryChange({ ...query, measure_ids: [...selected], matrix,
        share_measure_id: selected.has(query.share_measure_id) ? query.share_measure_id : null })
    }, measure.measure_id))
  }
  controls.append(measureList)
  const dimensions = element('fieldset', 'analytics-choice-list')
  dimensions.append(element('legend', '', 'Dimensiones y nivel de agrupación'))
  for (const dimension of catalog.dimensions) {
    dimensions.append(checkbox(`${dimension.name} · ${sources.find((item) => item.source_id === dimension.source_id)?.logical_name ?? 'fuente'}`, query.dimension_ids.includes(dimension.dimension_id), (checked) => {
      const selected = new Set(query.dimension_ids)
      if (checked) selected.add(dimension.dimension_id)
      else selected.delete(dimension.dimension_id)
      const matrix = query.matrix?.column_dimension_id === dimension.dimension_id && !checked ? null : query.matrix
      const filters = query.filters.filter((filter) => filter.dimension_id !== dimension.dimension_id)
      const timeContext = query.time_context?.dimension_id === dimension.dimension_id ? null : query.time_context
      const rollingWindow = query.rolling_window?.dimension_id === dimension.dimension_id ? null : query.rolling_window
      onQueryChange({ ...query, dimension_ids: [...selected], matrix, filters, time_context: timeContext, rolling_window: rollingWindow })
    }, dimension.dimension_id))
  }
  controls.append(dimensions)
  if (query.measure_ids.length && !query.rolling_window) {
    const scope = selectInput('share_scope', [
      { value: '', label: 'Sin participación' },
      { value: 'general', label: 'Total general del período' },
      { value: 'filtered', label: 'Total filtrado' },
      { value: 'parent', label: 'Grupo padre' },
    ], query.share_scope ?? '')
    scope.addEventListener('change', () => onQueryChange({ ...query, share_scope: scope.value || null, offset: 0 }))
    controls.append(field('Participación porcentual', scope, 'consolidation-config-field'))
    if (query.share_scope) {
      const options = query.measure_ids.map(id => ({ value: id, label: measures.find(m => m.measure_id === id)?.name ?? id }))
      const amount = selectInput('share_measure_id', options, query.share_measure_id ?? query.measure_ids[0])
      amount.addEventListener('change', () => onQueryChange({ ...query, share_measure_id: amount.value }))
      controls.append(field('Medida de participación', amount, 'consolidation-config-field'))
      const help = {
        general: 'El denominador conserva el período y omite los filtros de dimensiones y la ruta de navegación.',
        filtered: 'El denominador conserva los filtros y abarca todas las páginas.',
        parent: 'El denominador conserva los filtros y agrupa por las dimensiones anteriores a la última.',
      }
      controls.append(element('small', 'consolidation-note', help[query.share_scope]))
    }
  }

  const subtotalToggle = checkbox('Incluir subtotales jerárquicos y total general', query.include_subtotals === true, (checked) => {
    onQueryChange({ ...query, include_subtotals: checked })
  }, 'analytics-subtotals')
  controls.append(subtotalToggle)

  if (catalog.hierarchies?.length) {
    const navigation = element('div', 'analytics-hierarchy-navigation')
    const activeDrill = query.drill_context
    if (activeDrill) {
      const hierarchy = catalog.hierarchies.find((item) => item.hierarchy_id === activeDrill.hierarchy_id)
      const dimension = catalog.dimensions.find((item) => item.dimension_id === hierarchy?.levels?.[activeDrill.level_index])
      navigation.append(feedback('info', `Navegación: ${hierarchy?.name ?? 'Jerarquía'} · nivel ${activeDrill.level_index + 1} (${dimension?.name ?? 'dimensión'})`))
      navigation.append(button('Subir nivel', 'data-native-button data-native-button--outline', () => {
        if (activeDrill.level_index === 0) {
          onQueryChange({ ...query, drill_context: null, dimension_ids: [], include_subtotals: false, matrix: null, visualization: { type: 'table' } })
          return
        }
        const levelIndex = activeDrill.level_index - 1
        const previousContext = { hierarchy_id: activeDrill.hierarchy_id, level_index: levelIndex, path: activeDrill.path.slice(0, levelIndex) }
        onQueryChange({ ...query, drill_context: previousContext, dimension_ids: [hierarchy.levels[levelIndex]], include_subtotals: false, matrix: null, visualization: { type: 'table' } })
        onRunQuery()
      }, { disabled: busy, type: 'button' }))
      navigation.append(button('Salir de la jerarquía', 'data-native-button data-native-button--outline', () => {
        onQueryChange({ ...query, drill_context: null, dimension_ids: [], include_subtotals: false, matrix: null, visualization: { type: 'table' } })
      }, { disabled: busy, type: 'button' }))
    } else {
      const hierarchy = selectInput('analytics-hierarchy', catalog.hierarchies.map((item) => ({ value: item.hierarchy_id, label: item.name })), '')
      navigation.append(field('Navegar jerarquía', hierarchy, 'consolidation-config-field'))
      navigation.append(button('Iniciar en el nivel superior', 'data-native-button data-native-button--outline', () => {
        const selected = catalog.hierarchies.find((item) => item.hierarchy_id === hierarchy.value)
        if (!selected?.levels?.length) return
        onQueryChange({ ...query, drill_context: { hierarchy_id: selected.hierarchy_id, level_index: 0, path: [] }, dimension_ids: [selected.levels[0]], include_subtotals: false, matrix: null, visualization: { type: 'table' } })
        onRunQuery()
      }, { disabled: busy || !catalog.hierarchies.length, type: 'button' }))
    }
    controls.append(navigation)
  }

  const filterForm = element('div', 'analytics-filter-form')
  const filterDimensions = catalog.dimensions.filter((item) => item.dimension_id !== query.time_context?.dimension_id)
  const filterDimension = selectInput('analytics-filter-dimension', filterDimensions.map((item) => ({ value: item.dimension_id, label: item.name })), query.filters[0]?.dimension_id ?? '')
  const filterOperator = selectInput('analytics-filter-operator', OPERATORS.map(([value, label]) => ({ value, label })), query.filters[0]?.operator ?? 'eq')
  const filterValue = textInput({ name: 'analytics-filter-value', value: query.filters[0]?.value ?? '', placeholder: 'Valor del filtro' })
  filterForm.append(field('Filtro opcional', filterDimension, 'consolidation-config-field'), field('Condición', filterOperator, 'consolidation-config-field'), field('Valor', filterValue, 'consolidation-config-field'))
  filterForm.append(button('Aplicar filtro a consulta', 'data-native-button data-native-button--outline', () => {
    let value = filterValue.value
    if (filterOperator.value === 'in' || filterOperator.value === 'between') {
      value = value.split(',').map((item) => item.trim()).filter(Boolean)
    }
    const filter = filterDimension.value ? { dimension_id: filterDimension.value, operator: filterOperator.value, value } : null
    const filters = query.filters.filter((item) => item.dimension_id !== filter?.dimension_id)
    onQueryChange({ ...query, filters: filter ? [...filters, filter] : filters, offset: 0 })
  }))
  controls.append(filterForm)

  if (query.filters.length) {
    const activeFilters = element('div', 'analytics-active-filters')
    activeFilters.append(element('strong', '', 'Filtros activos'))
    query.filters.forEach((filter, index) => {
      const dimension = catalog.dimensions.find((item) => item.dimension_id === filter.dimension_id)
      const chip = element('div', 'analytics-filter-chip')
      chip.append(element('span', '', `${dimension?.name ?? filter.dimension_id} ${filter.operator} ${JSON.stringify(filter.value)}`))
      chip.append(button('Quitar', 'data-native-button data-native-button--outline', () => {
        onQueryChange({ ...query, filters: query.filters.filter((_, position) => position !== index), offset: 0 })
      }, { type: 'button' }))
      activeFilters.append(chip)
    })
    controls.append(activeFilters)
  }

  const visualization = query.visualization ?? { type: 'table' }
  const visualizationType = selectInput('analytics-visualization-type', [
    { value: 'table', label: 'Tabla' }, { value: 'kpi', label: 'Tarjeta KPI' },
    { value: 'bar_horizontal', label: 'Barras horizontales' }, { value: 'column', label: 'Columnas' },
    { value: 'line', label: 'Líneas' }, { value: 'area', label: 'Áreas' },
    { value: 'grouped_bar', label: 'Barras agrupadas · varias medidas' },
    { value: 'stacked_bar', label: 'Barras apiladas · unidades compatibles' }, { value: 'matrix', label: 'Matriz' },
  ], visualization.type ?? 'table')
  const visualizationDimension = selectInput('analytics-visualization-dimension',
    query.dimension_ids.map((id) => catalog.dimensions.find((item) => item.dimension_id === id)).filter(Boolean).map((item) => ({ value: item.dimension_id, label: item.name })),
    visualization.dimension_id ?? query.dimension_ids[0] ?? '')
  const visualizationMeasure = selectInput('analytics-visualization-measure',
    query.measure_ids.map((id) => catalog.measures.find((item) => item.measure_id === id)).filter(Boolean).map((item) => ({ value: item.measure_id, label: item.name })),
    visualization.measure_id ?? query.measure_ids[0] ?? '')
  const trendDirection = selectInput('analytics-visualization-direction', [
    { value: 'neutral', label: 'No interpretar como mejora' },
    { value: 'higher_better', label: 'Aumento favorable (configurado)' },
    { value: 'lower_better', label: 'Disminución favorable (configurado)' },
  ], visualization.trend_direction ?? 'neutral')
  const updateVisualization = () => {
    const next = { type: visualizationType.value, dimension_id: visualizationDimension.value || null,
      measure_id: visualizationMeasure.value || null, trend_direction: trendDirection.value }
    let matrix = query.matrix
    if (next.type === 'matrix') matrix = {
      column_dimension_id: matrix?.column_dimension_id ?? next.dimension_id,
      measure_id: matrix?.measure_id ?? next.measure_id,
    }
    onQueryChange({ ...query, visualization: next, matrix })
  }
  visualizationType.addEventListener('change', updateVisualization)
  visualizationDimension.addEventListener('change', updateVisualization)
  visualizationMeasure.addEventListener('change', updateVisualization)
  trendDirection.addEventListener('change', updateVisualization)
  controls.append(
    field('Visualización', visualizationType, 'consolidation-config-field'),
    field('Categoría / dimensión', visualizationDimension, 'consolidation-config-field'),
    field('Medida del KPI o gráfico', visualizationMeasure, 'consolidation-config-field'),
    field('Interpretación del cambio', trendDirection, 'consolidation-config-field'),
  )

  if (result && query.dimension_ids.length && result.records.length) {
    const interactiveFilter = element('div', 'analytics-filter-form')
    const memberDimension = selectInput('analytics-member-dimension', query.dimension_ids.map((id) => catalog.dimensions.find((item) => item.dimension_id === id)).filter(Boolean).map((item) => ({ value: item.dimension_id, label: item.name })), visualization.dimension_id ?? query.dimension_ids[0])
    const membersForDimension = () => {
      const dimension = catalog.dimensions.find((item) => item.dimension_id === memberDimension.value)
      const rows = result.records.filter((record) => !record.row_type || record.row_type === 'detail')
      return rows.map((record, index) => ({
        value: String(index),
        label: `${record[dimension?.name] ?? '(Nulo)'} · clave ${record.dimension_keys?.[memberDimension.value] ?? '(Nulo)'}`,
      }))
    }
    const member = selectInput('analytics-member-value', membersForDimension(), '')
    memberDimension.addEventListener('change', () => member.replaceChildren(...membersForDimension().map((item) => {
      const option = document.createElement('option')
      option.value = item.value
      option.textContent = item.label
      return option
    })))
    interactiveFilter.append(field('Filtrar valor seleccionado', memberDimension, 'consolidation-config-field'), field('Miembro', member, 'consolidation-config-field'))
    interactiveFilter.append(button('Aplicar selección como filtro', 'data-native-button data-native-button--outline', () => {
      const record = result.records.filter((item) => !item.row_type || item.row_type === 'detail')[Number(member.value)]
      const dimension = catalog.dimensions.find((item) => item.dimension_id === memberDimension.value)
      const value = record?.dimension_keys?.[memberDimension.value]
      if (dimension && value !== undefined && value !== null) {
        onQueryChange({ ...query, filters: [...query.filters.filter((item) => item.dimension_id !== dimension.dimension_id), { dimension_id: dimension.dimension_id, operator: 'eq', value }], offset: 0 })
        onRunQuery()
      }
    }, { disabled: busy, type: 'button' }))
    controls.append(interactiveFilter)
  }

  const actions = element('div', 'consolidation-actions analytics-actions')
  actions.append(button(busy ? 'Consultando…' : 'Validar y ejecutar', 'data-native-button', () => onRunQuery(), { disabled: busy || !measures.length || !query.measure_ids.length }))
  const saveName = textInput({ name: 'analytics-query-name', placeholder: 'Nombre de la consulta', maxLength: 120 })
  actions.append(saveName, button('Guardar consulta', 'data-native-button data-native-button--outline', () => {
    if (saveName.value.trim()) onSaveQuery(saveName.value.trim(), query)
  }, { disabled: busy || !query.measure_ids.length }))
  controls.append(actions)
  pane.append(controls)

  const output = element('section', 'data-native-card analytics-query-result')
  output.append(element('h3', '', 'Resultado analítico'))
  if (!result) output.append(feedback('info', 'Selecciona medidas y dimensiones para ejecutar una consulta acotada.'))
  else {
    output.append(feedback('info', `${(result.detail_rows ?? result.total_rows).toLocaleString('es-DO')} grupos · ${result.performance.total_ms} ms · motor ${result.plan?.engine ?? 'pandas'} · caché ${result.cache} · revisión ${result.revision}`))
    if (onExport) output.append(button('Exportar consulta a Excel', 'data-native-button data-native-button--outline', onExport, { disabled: busy }))
    if (result.totals) {
      output.append(element('h4', '', 'Total del contexto actual'))
      output.append(dataTable(Object.keys(result.totals), [result.totals], { wrapperClassName: 'native-table-wrap analytics-totals-table' }))
    }
    if (result.comparison) {
      const comparison = result.comparison
      output.append(feedback(
        'info',
        `Comparación ${{ same_period_last_year: 'interanual', previous_month: 'mensual', previous_quarter: 'trimestral', previous_period: 'con período anterior' }[comparison.period] ?? 'temporal'} · ${comparison.mode === 'full_period' ? 'período completo' : 'corte equivalente'} · ${comparison.window.start} a ${comparison.window.end}`,
      ))
      const comparisonRows = Object.keys(result.totals ?? {}).map((measure) => ({
        Medida: measure,
        Actual: result.totals[measure],
        Comparable: comparison.totals[measure],
        'Variación absoluta': comparison.absolute_change[measure],
        'Variación porcentual': comparison.percent_change[measure] === null ? '—' : `${comparison.percent_change[measure]}%`,
      }))
      output.append(dataTable(
        ['Medida', 'Actual', 'Comparable', 'Variación absoluta', 'Variación porcentual'],
        comparisonRows,
        { wrapperClassName: 'native-table-wrap analytics-totals-table' },
      ))
      const groupedRows = (comparison.records ?? []).map((row) => {
        const current = result.records.find((record) => JSON.stringify(record.dimension_keys ?? {}) === JSON.stringify(row.dimension_keys ?? {}))
        return {
          ...Object.fromEntries(catalog.dimensions.filter((item) => query.dimension_ids.includes(item.dimension_id)).map((item) => [item.name, row[item.name]])),
          ...Object.fromEntries(Object.keys(comparison.totals).flatMap((measure) => [
            [`${measure} · actual`, current?.[measure] ?? null],
            [`${measure} · comparable`, row.totals?.[measure] ?? null],
            [`${measure} · variación`, row.absolute_change?.[measure] ?? null],
            [`${measure} · variación %`, row.percent_change?.[measure] === null ? '—' : row.percent_change?.[measure]],
          ])),
        }
      })
      if (groupedRows.length && query.dimension_ids.length) {
        output.append(element('h4', '', 'Comparación por grupo'))
        output.append(dataTable(Object.keys(groupedRows[0]), groupedRows, { wrapperClassName: 'native-table-wrap analytics-totals-table' }))
      }
    }
    const chart = renderAnalyticalChart(result, catalog, query, onDrillThrough, busy)
    if (chart) output.append(chart)
    if (result.subtotal_diagnostics?.length) output.append(feedback('warning', result.subtotal_diagnostics.join(' ')))
    output.append(dataTable(result.columns, result.records, { wrapperClassName: 'native-table-wrap analytics-result-table' }))
    const primaryMeasure = query.visualization?.measure_id && query.measure_ids.includes(query.visualization.measure_id)
      ? query.visualization.measure_id
      : query.measure_ids[0]
    if (primaryMeasure && result.records?.length) {
      const actions = element('div', 'analytics-drill-actions')
      for (const [index, record] of result.records.slice(0, 20).entries()) {
        const keys = { ...(record.dimension_keys ?? {}) }
        if (record.row_type === 'grand_total') Object.keys(keys).forEach((key) => { delete keys[key] })
        if (record.row_type === 'subtotal') {
          query.dimension_ids.slice(record.subtotal_level ?? 0).forEach((id) => { delete keys[id] })
        }
        const rowLabel = query.dimension_ids
          .map((id) => catalog.dimensions.find((item) => item.dimension_id === id)?.name)
          .filter(Boolean).map((name) => record[name]).filter((value) => value !== null && value !== undefined).join(' · ') || record.row_type || `Fila ${index + 1}`
        actions.append(button(`Investigar ${rowLabel}`, 'data-native-button data-native-button--outline', () => onDrillThrough(primaryMeasure, keys), { disabled: busy, type: 'button' }))
      }
      output.append(actions)
    }
    const drillContext = query.drill_context
    const activeHierarchy = catalog.hierarchies?.find((item) => item.hierarchy_id === drillContext?.hierarchy_id)
    const nextDimensionId = activeHierarchy?.levels?.[drillContext?.level_index + 1]
    const currentDimensionId = activeHierarchy?.levels?.[drillContext?.level_index]
    const nextDimension = catalog.dimensions.find((item) => item.dimension_id === nextDimensionId)
    if (drillContext && nextDimension && currentDimensionId) {
      const drillActions = element('div', 'analytics-drill-actions')
      for (const record of result.records) {
        const stableValue = record.dimension_keys?.[currentDimensionId]
        if (stableValue === null || stableValue === undefined) continue
        drillActions.append(button(`Bajar desde ${record[catalog.dimensions.find((item) => item.dimension_id === currentDimensionId)?.name] ?? stableValue}`, 'data-native-button data-native-button--outline', () => {
          const nextContext = { hierarchy_id: drillContext.hierarchy_id, level_index: drillContext.level_index + 1, path: [...drillContext.path, stableValue] }
          onQueryChange({ ...query, drill_context: nextContext, dimension_ids: [nextDimensionId], include_subtotals: false, matrix: null, visualization: { type: 'table' } })
          onRunQuery()
        }, { disabled: busy, type: 'button' }))
      }
      if (drillActions.childElementCount) output.append(drillActions)
    }
    const matrixOptions = query.dimension_ids
      .map((id) => catalog.dimensions.find((item) => item.dimension_id === id))
      .filter(Boolean)
    const matrixDimension = selectInput('analytics-matrix-dimension', matrixOptions.map((item) => ({ value: item.dimension_id, label: item.name })), query.matrix?.column_dimension_id ?? '')
    matrixDimension.addEventListener('change', () => onQueryChange({ ...query, matrix: { ...query.matrix, column_dimension_id: matrixDimension.value } }))
    const matrixMeasure = selectInput('analytics-matrix-measure', catalog.measures.filter((item) => query.measure_ids.includes(item.measure_id)).map((item) => ({ value: item.measure_id, label: item.name })), query.matrix?.measure_id ?? '')
    matrixMeasure.addEventListener('change', () => onQueryChange({ ...query, matrix: { ...query.matrix, measure_id: matrixMeasure.value } }))
    output.append(field('Columnas de matriz', matrixDimension, 'consolidation-config-field'), field('Valor de matriz', matrixMeasure, 'consolidation-config-field'))
    const matrix = query.visualization?.type === 'matrix' || query.matrix?.column_dimension_id ? renderMatrix(result, catalog, query, onDrillThrough) : null
    if (matrix) output.append(matrix)
    const detailPanel = renderDrillthrough({
      detail: drillthrough, request: drillthroughRequest ?? {}, busy,
      onClose: onCloseDrillthrough, onPage: onDrillPage, onSearch: onDrillSearch,
      onColumns: onDrillColumns, onSort: onDrillSort,
    })
    if (detailPanel) output.append(detailPanel)
    const totalRows = Number(result.total_rows ?? 0)
    const offset = Number(query.offset ?? result.offset ?? 0)
    const limit = Number(query.limit ?? result.limit ?? 100)
    const pagination = element('div', 'analytics-pagination')
    pagination.append(element('span', '', `Mostrando ${totalRows ? offset + 1 : 0}–${Math.min(offset + limit, totalRows)} de ${totalRows.toLocaleString('es-DO')} filas/grupos`))
    const pageSize = selectInput('analytics-page-size', [25, 50, 100, 200].map((value) => ({ value: String(value), label: `${value} por página` })), String(limit))
    pageSize.addEventListener('change', () => {
      onQueryChange({ ...query, limit: Number(pageSize.value), offset: 0 })
      onRunQuery()
    })
    pagination.append(field('Tamaño de página', pageSize, 'consolidation-config-field'))
    pagination.append(button('Anterior', 'data-native-button data-native-button--outline', () => {
      const nextOffset = Math.max(0, offset - limit)
      onQueryChange({ ...query, offset: nextOffset })
      onRunQuery()
    }, { disabled: busy || offset <= 0, type: 'button' }))
    pagination.append(button('Siguiente', 'data-native-button data-native-button--outline', () => {
      const nextOffset = offset + limit
      onQueryChange({ ...query, offset: nextOffset })
      onRunQuery()
    }, { disabled: busy || offset + limit >= totalRows, type: 'button' }))
    output.append(pagination)
    output.append(element('h4', '', 'Plan de consulta'))
    output.append(element('pre', 'analytics-plan', JSON.stringify(result.plan, null, 2)))
  }
  pane.append(output)
  return pane
}

function renderMeasures({ catalog, sources, busy, onSaveCatalog, onVersionMeasure, onArchiveMeasure }) {
  const pane = element('div', 'analytics-management')
  pane.append(element('h3', '', 'Registro de medidas'))
  const form = element('form', 'data-native-card analytics-definition-form')
  const existing = selectInput('measure_existing', [{ value: '', label: 'Nueva medida' }, ...catalog.measures
    .filter((item) => item.active !== false).map((item) => ({ value: item.measure_id, label: item.name }))], '')
  const name = textInput({ name: 'measure_name', placeholder: 'Ej. Margen bruto', required: true, maxLength: 120 })
  const source = selectInput('measure_source', sources.map((item) => ({ value: item.source_id, label: item.logical_name })), sources[0]?.source_id ?? '')
  const expression = textInput({ name: 'measure_expression', placeholder: 'Ej. SUM(NetSales) - SUM(Cost)', required: true, maxLength: 2000 })
  const aggregation = selectInput('measure_aggregation', [
    { value: 'additive', label: 'Aditiva' }, { value: 'non_additive', label: 'No aditiva / recalcular' },
    { value: 'semi_additive', label: 'Semiaditiva · snapshots por entidad' },
  ], 'additive')
  const unit = textInput({ name: 'measure_unit', placeholder: 'Unidad, ej. moneda o %', maxLength: 80 })
  const currency = textInput({ name: 'measure_currency', placeholder: 'Moneda ISO, ej. USD', maxLength: 8 })
  const nullPolicy = selectInput('measure_null_policy', [
    { value: 'ignore', label: 'Ignorar valores nulos en agregaciones' },
    { value: 'zero', label: 'Usar cero si el resultado final es nulo' },
    { value: 'error', label: 'Bloquear si el resultado final es nulo' },
  ], 'ignore')
  const dateDimensions = catalog.dimensions.filter((item) => ['date', 'datetime', 'timestamp'].includes(item.data_type))
  const snapshotDate = selectInput('measure_snapshot_date', dateDimensions.map((item) => ({ value: item.dimension_id, label: item.name })), '')
  const snapshotPolicy = selectInput('measure_snapshot_policy', [
    { value: 'first_non_null', label: 'Primer valor válido' }, { value: 'last_non_null', label: 'Último valor válido' },
    { value: 'opening_balance', label: 'Saldo inicial del período' }, { value: 'closing_balance', label: 'Saldo al cierre del período' },
    { value: 'as_of', label: 'Último valor hasta la fecha de corte' }, { value: 'snapshot_average', label: 'Promedio aritmético de snapshots' },
  ], 'closing_balance')
  const snapshotScope = selectInput('measure_snapshot_scope', [
    { value: 'within_period', label: 'Último snapshot dentro del período' },
    { value: 'until_cutoff', label: 'Último snapshot por entidad hasta el corte' },
    { value: 'exact_date', label: 'Solo registros en la fecha exacta de corte' },
    { value: 'global_common_date', label: 'Última fecha global común hasta el corte' },
  ], 'within_period')
  const missingDatePolicy = selectInput('measure_missing_dates', [
    { value: 'exclude', label: 'Excluir snapshots sin fecha' }, { value: 'error', label: 'Bloquear si hay fechas ausentes' },
  ], 'exclude')
  const missingEntityPolicy = selectInput('measure_missing_entities', [
    { value: 'error', label: 'Bloquear si falta clave o snapshot de entidad' }, { value: 'exclude', label: 'Excluir entidades sin dato' },
  ], 'error')
  const entityDimensions = element('fieldset', 'analytics-choice-list analytics-semi-entity')
  entityDimensions.append(element('legend', '', 'Clave de entidad · admite claves compuestas'))
  for (const dimension of catalog.dimensions) {
    entityDimensions.append(checkbox(dimension.name, false, () => {}, dimension.dimension_id))
  }
  const additiveDimensions = element('fieldset', 'analytics-choice-list analytics-semi-additive')
  additiveDimensions.append(element('legend', '', 'Dimensiones permitidas para agrupar este saldo'))
  for (const dimension of catalog.dimensions.filter((item) => !['date', 'datetime', 'timestamp'].includes(item.data_type))) {
    additiveDimensions.append(checkbox(dimension.name, false, () => {}, dimension.dimension_id))
  }
  const carryForward = checkbox('Permitir arrastrar el último valor anterior si no hay snapshot dentro del período', false, () => {}, 'carry-forward')
  const refreshEntityOptions = () => {
    entityDimensions.querySelectorAll('input').forEach((input) => {
      input.disabled = input.value === snapshotDate.value
      if (input.disabled) input.checked = false
    })
  }
  snapshotDate.addEventListener('change', refreshEntityOptions)
  existing.addEventListener('change', () => {
    const selected = catalog.measures.find((item) => item.measure_id === existing.value)
    if (!selected) {
      name.value = ''
      expression.value = ''
      return
    }
    name.value = selected.name
    source.value = selected.source_id
    expression.value = selected.expression
    aggregation.value = selected.aggregation_type
    unit.value = selected.unit ?? ''
    currency.value = selected.currency ?? ''
    nullPolicy.value = selected.null_policy ?? 'ignore'
    const config = selected.semi_additive ?? {}
    snapshotDate.value = config.temporal_dimension_id ?? ''
    snapshotPolicy.value = config.policy ?? 'closing_balance'
    snapshotScope.value = config.snapshot_scope ?? 'within_period'
    missingDatePolicy.value = config.missing_date_policy ?? 'exclude'
    missingEntityPolicy.value = config.missing_entity_policy ?? 'error'
    entityDimensions.querySelectorAll('input').forEach((input) => { input.checked = (config.entity_dimension_ids ?? []).includes(input.value) })
    additiveDimensions.querySelectorAll('input').forEach((input) => { input.checked = (config.additive_dimension_ids ?? []).includes(input.value) })
    carryForward.querySelector('input').checked = config.carry_forward === true
  })
  form.append(
    element('h4', '', 'Crear o editar medida reutilizable'),
    field('Medida existente', existing, 'consolidation-config-field'),
    field('Nombre amigable', name, 'consolidation-config-field'),
    field('Tabla de hechos', source, 'consolidation-config-field'),
    field('Expresión segura', expression, 'consolidation-config-field'),
    field('Comportamiento', aggregation, 'consolidation-config-field'),
    field('Unidad', unit, 'consolidation-config-field'),
    field('Moneda declarada', currency, 'consolidation-config-field'),
    field('Política de nulos', nullPolicy, 'consolidation-config-field'),
    field('Dimensión temporal de snapshots', snapshotDate, 'consolidation-config-field'),
    field('Estrategia por entidad', snapshotPolicy, 'consolidation-config-field'),
    field('Alcance de selección temporal', snapshotScope, 'consolidation-config-field'),
    entityDimensions,
    additiveDimensions,
    carryForward,
    field('Snapshots sin fecha', missingDatePolicy, 'consolidation-config-field'),
    field('Claves de entidad ausentes', missingEntityPolicy, 'consolidation-config-field'),
    feedback('info', 'Funciones permitidas: SUM, AVG, MIN, MAX, COUNT, COUNT_ROWS, COUNT_DISTINCT, MEDIAN, DIVIDE, IF, COALESCE, ABS, ROUND y MEASURE("id"). COL("Nombre con espacios") referencia columnas no identificadoras.'),
    button(busy ? 'Guardando…' : 'Validar y guardar medida', 'data-native-button', null, { type: 'submit', disabled: busy }),
  )
  form.addEventListener('submit', (event) => {
    event.preventDefault()
    if (!name.value.trim() || !expression.value.trim()) return
    const measure = {
      measure_id: existing.value || uid(), name: name.value.trim(), source_id: source.value, expression: expression.value.trim(),
      aggregation_type: aggregation.value, unit: unit.value.trim(), currency: currency.value.trim().toUpperCase(),
      category: 'General', description: catalog.measures.find((item) => item.measure_id === existing.value)?.description ?? '',
      result_type: 'number', format: 'number', decimals: 2, null_policy: nullPolicy.value, active: true,
    }
    if (aggregation.value === 'semi_additive') {
      const entityIds = [...entityDimensions.querySelectorAll('input:checked')].map((input) => input.value).filter((id) => id !== snapshotDate.value)
      const additiveIds = [...additiveDimensions.querySelectorAll('input:checked')].map((input) => input.value)
      if (!snapshotDate.value || !entityIds.length) {
        globalThis.alert?.('Configura la dimensión temporal y al menos una clave de entidad para la medida semiaditiva.')
        return
      }
      if (snapshotPolicy.value === 'snapshot_average' && carryForward.querySelector('input').checked) {
        globalThis.alert?.('El promedio de snapshots no admite arrastre de valores previos al período.')
        return
      }
      if (carryForward.querySelector('input').checked && snapshotScope.value !== 'within_period') {
        globalThis.alert?.('El arrastre solo está disponible con el alcance “dentro del período”.')
        return
      }
      measure.semi_additive = {
        temporal_dimension_id: snapshotDate.value,
        entity_dimension_ids: entityIds,
        policy: snapshotPolicy.value,
        snapshot_scope: snapshotScope.value,
        additive_dimension_ids: additiveIds,
        missing_date_policy: missingDatePolicy.value,
        missing_entity_policy: missingEntityPolicy.value,
        carry_forward: carryForward.querySelector('input').checked,
      }
    } else {
      measure.semi_additive = null
    }
    const selected = catalog.measures.find((item) => item.measure_id === existing.value)
    if (selected?.governance) {
      const businessDefinition = globalThis.prompt?.(
        `Aprueba la definición empresarial de la nueva versión de «${selected.name}».`,
        selected.governance.business_definition,
      )
      if (businessDefinition === null || businessDefinition === undefined || businessDefinition.trim().length < 5) {
        globalThis.alert?.('La nueva versión requiere una definición empresarial aprobada de al menos cinco caracteres.')
        return
      }
      if (!globalThis.confirm?.(`¿Aprobar la versión ${selected.governance.version + 1} de «${selected.name}»? Quedará no conciliada y no certificada.`)) return
      onVersionMeasure?.({
        measure_id: selected.measure_id,
        expected_measure_version: selected.governance.version,
        name: measure.name,
        description: measure.description,
        business_definition: businessDefinition.trim(),
        source_id: measure.source_id,
        expression: measure.expression,
        unit: measure.unit,
        currency: measure.currency,
        aggregation_type: measure.aggregation_type,
        semi_additive: measure.semi_additive ?? null,
      })
      return
    }
    const measures = existing.value
      ? catalog.measures.map((item) => item.measure_id === existing.value ? {
        ...item, ...measure, system_template_id: null, system_template_version: null,
        template_inputs: {}, formula_documentation: '', template_limitations: [],
      } : item)
      : [...catalog.measures, measure]
    onSaveCatalog({ ...catalog, measures })
  })
  pane.append(form)
  for (const item of catalog.measures) {
    const row = element('article', 'data-native-card analytics-saved-query')
    row.append(
      element('strong', '', item.name),
      element('span', 'analytics-indicator-origin', item.system_template_id
        ? `Copia de plantilla del sistema · ${item.system_template_id} · versión ${item.system_template_version}`
        : item.governance ? 'Medida aprobada por AREX' : 'Medida creada por usuario'),
      element('small', '', `${sources.find((sourceItem) => sourceItem.source_id === item.source_id)?.logical_name ?? '—'} · ${item.aggregation_type} · ${item.unit || item.currency || 'sin unidad'} · ${item.active ? 'activa' : 'inactiva'}`),
      ...(item.governance ? [
        element('small', '', `AREX · ${item.governance.lifecycle_status} · aprobación ${item.governance.approval_status} · versión ${item.governance.version} · cálculo ${item.governance.reconciliation_status} · certificación ${item.governance.certification_status}`),
        element('small', '', `Definición aprobada: ${item.governance.business_definition} · Aprobó ${item.governance.approved_by} · ${item.governance.approved_at}`),
        ...(item.governance.archived_by ? [element('small', '', `Archivó ${item.governance.archived_by} · ${item.governance.archived_at}`)] : []),
        ...(item.governance.history?.length ? (() => {
          const history = element('details')
          history.append(element('summary', '', `Historial de versiones (${item.governance.history.length})`))
          for (const version of item.governance.history) {
            history.append(element('div', '', `Versión ${version.version} · ${version.name} · ${version.approved_by} · ${version.approved_at}`),
              element('small', '', `Definición: ${version.business_definition} · Unidad ${version.unit || 'no definida'} · Moneda ${version.currency || 'no definida'} · Revisión del modelo ${version.model_revision}`),
              element('pre', 'analytics-plan', version.expression))
          }
          return [history]
        })() : []),
      ] : []),
      ...(item.formula_documentation ? [element('small', '', `Fórmula de plantilla: ${item.formula_documentation}`)] : []),
      ...(item.template_limitations ?? []).map((limitation) => feedback('info', `Limitación: ${limitation}`)),
      element('pre', 'analytics-plan', item.expression),
    )
    row.append(
      button('Editar', 'data-native-button data-native-button--outline', () => {
        existing.value = item.measure_id
        existing.dispatchEvent?.(new Event('change'))
        if (!existing.dispatchEvent) {
          name.value = item.name
          source.value = item.source_id
          expression.value = item.expression
          aggregation.value = item.aggregation_type
          unit.value = item.unit ?? ''
          currency.value = item.currency ?? ''
          nullPolicy.value = item.null_policy ?? 'ignore'
        }
        form.scrollIntoView?.({ block: 'nearest' })
      }, { disabled: busy || item.governance?.lifecycle_status === 'archived' }),
      ...(item.governance ? [
        ...(item.governance.lifecycle_status === 'active' ? [button('Archivar', 'data-native-button data-native-button--outline', () => {
          if (globalThis.confirm?.(`¿Archivar «${item.name}»? El archivo conservará su historial y se bloqueará si otras medidas activas dependen de ella.`)) {
            onArchiveMeasure?.(item)
          }
        }, { disabled: busy })] : []),
      ] : [
        button(item.active ? 'Desactivar' : 'Activar', 'data-native-button data-native-button--outline', () => {
          onSaveCatalog({ ...catalog, measures: catalog.measures.map((measure) => measure.measure_id === item.measure_id ? { ...measure, active: !item.active } : measure) })
        }, { disabled: busy }),
        button('Eliminar', 'data-native-button data-native-button--danger', () => {
          const dependents = catalog.measures.filter((measure) => measure.dependencies?.includes(item.measure_id))
          if (dependents.length) {
            globalThis.alert?.(`No se puede eliminar: ${dependents.map((measure) => measure.name).join(', ')} depende de esta medida.`)
            return
          }
          if (globalThis.confirm?.(`¿Eliminar la medida «${item.name}»?`)) {
            onSaveCatalog({ ...catalog, measures: catalog.measures.filter((measure) => measure.measure_id !== item.measure_id) })
          }
        }, { disabled: busy }),
      ]),
    )
    pane.append(row)
  }
  return pane
}

function renderDimensions({ catalog, sources, busy, onSaveCatalog }) {
  const pane = element('div', 'analytics-management')
  pane.append(element('h3', '', 'Dimensiones, clasificaciones y jerarquías'))
  const form = element('form', 'data-native-card analytics-definition-form')
  const name = textInput({ name: 'dimension_name', placeholder: 'Ej. Familia de producto', required: true, maxLength: 120 })
  const source = selectInput('dimension_source', sources.map((item) => ({ value: item.source_id, label: item.logical_name })), sources[0]?.source_id ?? '')
  const sourceColumns = (sourceId) => sources.find((item) => item.source_id === sourceId)?.columns ?? []
  const column = selectInput('dimension_column', sourceColumns(source.value), sourceColumns(source.value)[0] ?? '')
  const keyOptions = (sourceId) => [
    { value: '', label: 'Usar la misma columna' },
    ...sourceColumns(sourceId).map((item) => ({ value: item, label: item })),
  ]
  const keyColumn = selectInput('dimension_key_column', keyOptions(source.value), '')
  source.addEventListener('change', () => {
    column.replaceChildren(...sourceColumns(source.value).map((item) => {
      const option = document.createElement('option')
      option.value = item
      option.textContent = item
      return option
    }))
    keyColumn.replaceChildren(...keyOptions(source.value).map((item) => {
      const option = document.createElement('option')
      option.value = item.value
      option.textContent = item.label
      return option
    }))
  })
  const dataType = selectInput('dimension_type', [
    { value: 'string', label: 'Texto' }, { value: 'number', label: 'Número' },
    { value: 'date', label: 'Fecha' }, { value: 'datetime', label: 'Fecha y hora' },
  ], 'string')
  form.append(
    element('h4', '', 'Crear dimensión'),
    field('Nombre amigable', name, 'consolidation-config-field'),
    field('Fuente', source, 'consolidation-config-field'),
    field('Columna de etiqueta', column, 'consolidation-config-field'),
    field('Clave estable (opcional)', keyColumn, 'consolidation-config-field'),
    field('Tipo semántico', dataType, 'consolidation-config-field'),
    button(busy ? 'Guardando…' : 'Agregar dimensión', 'data-native-button', null, { type: 'submit', disabled: busy }),
  )
  form.addEventListener('submit', (event) => {
    event.preventDefault()
    if (!name.value.trim() || !column.value) return
    onSaveCatalog({
      ...catalog,
      dimensions: [...catalog.dimensions, {
        dimension_id: uid(), name: name.value.trim(), source_id: source.value, column: column.value, key_column: keyColumn.value || column.value,
        data_type: dataType.value, description: '', unit: '',
      }],
    })
  })
  pane.append(form)

  const tableSettings = element('div', 'analytics-table-classifications')
  for (const table of catalog.tables) {
    const row = element('div', 'analytics-definition-row')
    const classification = selectInput(`class-${table.source_id}`, [
      { value: 'unclassified', label: 'Sin clasificar' }, { value: 'fact', label: 'Hechos' },
      { value: 'dimension', label: 'Dimensión' }, { value: 'bridge', label: 'Puente' },
      { value: 'reference', label: 'Referencia' }, { value: 'transactional', label: 'Transaccional' },
    ], table.classification)
    const grain = textInput({ name: `grain-${table.source_id}`, value: table.grain, placeholder: 'Una fila por…', maxLength: 240 })
    row.append(element('strong', '', table.name), classification, grain)
    tableSettings.append(row)
  }
  tableSettings.append(button('Guardar clasificaciones y granularidades', 'data-native-button data-native-button--outline', () => {
    const tables = [...tableSettings.querySelectorAll('.analytics-definition-row')].map((row, index) => {
      const previous = catalog.tables[index]
      const controls = row.querySelectorAll('select, input')
      return { ...previous, classification: controls[0].value, grain: controls[1].value.trim() }
    })
    onSaveCatalog({ ...catalog, tables })
  }, { disabled: busy }))
  pane.append(tableSettings)

  if (catalog.dimensions.length >= 2) {
    const hierarchyForm = element('form', 'data-native-card analytics-definition-form')
    const hierarchyName = textInput({ name: 'hierarchy_name', placeholder: 'Ej. Familia → producto', required: true, maxLength: 120 })
    const levels = element('fieldset', 'analytics-choice-list')
    levels.append(element('legend', '', 'Selecciona niveles en orden jerárquico'))
    for (const dimension of catalog.dimensions) {
      const select = document.createElement('input')
      select.type = 'number'
      select.min = '1'
      select.max = String(catalog.dimensions.length)
      select.step = '1'
      select.name = `hierarchy-${dimension.dimension_id}`
      select.placeholder = 'Orden (vacío = omitir)'
      levels.append(field(dimension.name, select, 'consolidation-config-field'))
    }
    hierarchyForm.append(element('h4', '', 'Crear jerarquía'), field('Nombre', hierarchyName, 'consolidation-config-field'), levels,
      button('Guardar jerarquía', 'data-native-button data-native-button--outline', null, { type: 'submit', disabled: busy }))
    hierarchyForm.addEventListener('submit', (event) => {
      event.preventDefault()
      const selected = [...levels.querySelectorAll('input')]
        .map((input) => ({ id: input.name.slice('hierarchy-'.length), order: Number(input.value) }))
        .filter((item) => item.order > 0)
        .sort((left, right) => left.order - right.order)
      if (selected.length >= 2 && new Set(selected.map((item) => item.order)).size === selected.length) {
        onSaveCatalog({
          ...catalog,
          hierarchies: [...catalog.hierarchies, { hierarchy_id: uid(), name: hierarchyName.value.trim(), description: '', levels: selected.map((item) => item.id) }],
        })
      }
    })
    pane.append(hierarchyForm)
  }
  pane.append(dataTable(['Jerarquía', 'Niveles (IDs)'], catalog.hierarchies.map((item) => ({ Jerarquía: item.name, 'Niveles (IDs)': item.levels.join(' → ') }))))
  return pane
}

function renderTemporal({ catalog, sources, query, busy, onSaveCatalog, onQueryChange, onRunQuery }) {
  const pane = element('div', 'analytics-management')
  pane.append(feedback('info', 'Las ventanas se aplican como filtros inclusivos sobre fechas existentes. Las comparaciones separan explícitamente el corte equivalente del período completo; no se rellenan fechas ausentes.'))
  const form = element('form', 'data-native-card analytics-definition-form')
  const dateDimensions = catalog.dimensions.filter((item) => ['date', 'datetime', 'timestamp'].includes(item.data_type))
  const dimension = selectInput('calendar_dimension', dateDimensions.map((item) => ({ value: item.dimension_id, label: item.name })), dateDimensions.find((item) => item.source_id === catalog.calendar?.source_id && item.column === catalog.calendar?.column)?.dimension_id ?? dateDimensions[0]?.dimension_id ?? '')
  const fiscalMonth = textInput({ name: 'fiscal_month', type: 'number', min: 1, max: 12, value: catalog.calendar?.fiscal_start_month ?? 1 })
  form.append(element('h4', '', 'Configuración de calendario fiscal'), field('Dimensión fecha', dimension, 'consolidation-config-field'), field('Mes inicial del año fiscal (1–12)', fiscalMonth, 'consolidation-config-field'), button('Guardar calendario', 'data-native-button', null, { type: 'submit', disabled: busy || !dateDimensions.length }))
  form.addEventListener('submit', (event) => {
    event.preventDefault()
    const chosen = dateDimensions.find((item) => item.dimension_id === dimension.value)
    if (!chosen) return
    onSaveCatalog({ ...catalog, calendar: { source_id: chosen.source_id, column: chosen.column, fiscal_start_month: Number(fiscalMonth.value) } })
  })
  pane.append(form)
  const temporalForm = element('div', 'data-native-card analytics-definition-form')
  const operation = selectInput('time_operation', TEMPORAL_OPERATIONS.map(([value, label]) => ({ value, label })), query.time_context?.operation ?? 'ytd')
  const asOf = textInput({ name: 'time_as_of', type: 'date', value: query.time_context?.as_of ?? new Date().toISOString().slice(0, 10) })
  const count = textInput({ name: 'time_count', type: 'number', min: 1, max: 366, value: query.time_context?.count ?? 1 })
  const comparisonChoices = (operationValue) => [
    { value: '', label: 'Sin comparación' },
    { value: 'previous_period', label: 'Período anterior' },
    ...(['mtd', 'previous_month'].includes(operationValue) ? [{ value: 'previous_month', label: 'Mes anterior · MoM' }] : []),
    ...(['qtd', 'fiscal_qtd', 'previous_quarter'].includes(operationValue) ? [{ value: 'previous_quarter', label: 'Trimestre anterior · QoQ' }] : []),
    { value: 'same_period_last_year', label: 'Mismo período del año anterior' },
  ]
  const comparison = selectInput('time_comparison', comparisonChoices(operation.value), query.time_context?.comparison ?? '')
  const comparisonMode = selectInput('time_comparison_mode', [
    { value: 'equivalent_to_date', label: 'Comparar hasta el mismo corte' },
    { value: 'full_period', label: 'Comparar períodos completos' },
  ], query.time_context?.comparison_mode ?? 'equivalent_to_date')
  const refreshComparisonChoices = () => {
    const previousValue = comparison.value
    const choices = comparisonChoices(operation.value)
    comparison.replaceChildren(...choices.map((item) => {
      const option = document.createElement('option')
      option.value = item.value
      option.textContent = item.label
      return option
    }))
    comparison.value = choices.some((item) => item.value === previousValue) ? previousValue : ''
    if (['last_n_days', 'last_n_months'].includes(operation.value) && comparisonMode.value === 'full_period') {
      comparisonMode.value = 'equivalent_to_date'
    }
  }
  operation.addEventListener('change', refreshComparisonChoices)
  comparisonMode.addEventListener('change', refreshComparisonChoices)
  temporalForm.append(
    field('Ventana', operation, 'consolidation-config-field'),
    field('Fecha de referencia', asOf, 'consolidation-config-field'),
    field('N días/meses', count, 'consolidation-config-field'),
    field('Período comparable', comparison, 'consolidation-config-field'),
    field('Tratamiento del corte', comparisonMode, 'consolidation-config-field'),
    button('Ejecutar ventana temporal', 'data-native-button data-native-button--outline', () => {
    if (!dimension.value || !query.measure_ids.length) return
    const timeContext = {
      dimension_id: dimension.value,
      operation: operation.value,
      as_of: asOf.value,
      count: Number(count.value),
      comparison: comparison.value || null,
      comparison_mode: comparisonMode.value,
    }
    onQueryChange({ ...query, time_context: timeContext, filters: query.filters.filter((item) => item.dimension_id !== dimension.value), offset: 0 })
    onRunQuery(timeContext)
  }, { disabled: busy || !dateDimensions.length }),
  )
  pane.append(temporalForm)
  const rollingForm = element('div', 'data-native-card analytics-definition-form')
  const rollingDimension = selectInput('rolling_dimension', dateDimensions.map((item) => ({ value: item.dimension_id, label: item.name })), query.rolling_window?.dimension_id ?? dimension.value)
  const rollingOperation = selectInput('rolling_operation', [
    { value: 'rolling_sum', label: 'Suma móvil' }, { value: 'rolling_average', label: 'Promedio móvil' },
    { value: 'rolling_min', label: 'Mínimo móvil' }, { value: 'rolling_max', label: 'Máximo móvil' },
    { value: 'cumulative_sum', label: 'Acumulado progresivo' }, { value: 'trailing_twelve_months', label: 'Trailing Twelve Months' },
  ], query.rolling_window?.operation ?? 'rolling_sum')
  const rollingUnit = selectInput('rolling_unit', [{ value: 'month', label: 'Mes calendario' }, { value: 'day', label: 'Día calendario' }], query.rolling_window?.unit ?? 'month')
  const rollingSize = textInput({ name: 'rolling_size', type: 'number', min: 1, max: 120, value: query.rolling_window?.window_size ?? 3 })
  const rollingCutoff = textInput({ name: 'rolling_cutoff', type: 'date', value: query.rolling_window?.as_of ?? asOf.value })
  const includeCurrent = checkbox('Incluir período actual', query.rolling_window?.include_current_period ?? true, () => {}, 'rolling-current')
  const allowPartial = checkbox('Permitir historia inicial parcial', query.rolling_window?.allow_partial_history ?? true, () => {}, 'rolling-partial')
  const missingPeriod = selectInput('rolling-missing-period', [
    { value: 'ignore', label: 'Conservar períodos ausentes como ausentes' }, { value: 'error', label: 'Bloquear si falta un período' },
  ], query.rolling_window?.missing_period_policy ?? 'ignore')
  rollingForm.append(element('h4', '', 'Ventanas móviles por calendario'),
    feedback('info', 'La ventana recorre períodos calendario observados; no equivale a contar filas. Los ratios se recalculan sobre la ventana y los saldos no se suman.'),
    field('Dimensión fecha', rollingDimension, 'consolidation-config-field'),
    field('Operación', rollingOperation, 'consolidation-config-field'),
    field('Unidad calendario', rollingUnit, 'consolidation-config-field'),
    field('Tamaño N (meses o días)', rollingSize, 'consolidation-config-field'),
    field('Fecha de corte', rollingCutoff, 'consolidation-config-field'),
    includeCurrent, allowPartial, field('Períodos ausentes', missingPeriod, 'consolidation-config-field'),
    button('Ejecutar ventana móvil', 'data-native-button data-native-button--outline', () => {
      if (!rollingDimension.value || !query.measure_ids.length) return
      const rollingWindow = {
        dimension_id: rollingDimension.value, operation: rollingOperation.value,
        unit: rollingUnit.value, window_size: Number(rollingSize.value), as_of: rollingCutoff.value,
        include_current_period: includeCurrent.querySelector('input').checked,
        allow_partial_history: allowPartial.querySelector('input').checked,
        missing_period_policy: missingPeriod.value, null_policy: 'ignore',
      }
      onQueryChange({ ...query, time_context: null, rolling_window: rollingWindow, share_scope: null, share_measure_id: null,
        dimension_ids: query.dimension_ids.includes(rollingDimension.value) ? query.dimension_ids : [...query.dimension_ids, rollingDimension.value],
        filters: query.filters.filter((item) => item.dimension_id !== rollingDimension.value), offset: 0 })
      onRunQuery()
    }, { disabled: busy || !dateDimensions.length || !query.measure_ids.length }))
  pane.append(rollingForm)
  return pane
}

function renderSaved({ catalog, query, result, busy, onRunSaved, onDeleteSaved }) {
  const pane = element('div', 'analytics-saved-queries')
  if (!catalog.saved_queries.length) pane.append(feedback('info', 'Las consultas ejecutables se guardan desde el Explorador analítico.'))
  for (const saved of catalog.saved_queries) {
    const row = element('article', 'data-native-card analytics-saved-query')
    row.append(element('strong', '', saved.name), element('small', '', `${saved.query.measure_ids?.length ?? 0} medidas · ${saved.query.dimension_ids?.length ?? 0} dimensiones`))
    row.append(button('Ejecutar', 'data-native-button', () => onRunSaved(saved.query), { disabled: busy }))
    row.append(button('Eliminar', 'data-native-button data-native-button--danger', () => onDeleteSaved(saved.query_id), { disabled: busy }))
    pane.append(row)
  }
  if (result) pane.append(dataTable(result.columns, result.records, { wrapperClassName: 'native-table-wrap analytics-result-table' }))
  return pane
}

export function renderAnalyticalWorkspace({
  sources, catalog, subtab, query, result, busy, diagnostics, onSubtab, onQueryChange,
  onRunQuery, onSaveQuery, onSaveCatalog, onRunSaved, onDeleteSaved, onExport,
  onVersionMeasure, onArchiveMeasure,
  indicatorLibrary, selectedIndicatorId, indicatorMappings, indicatorPreview,
  indicatorSearch, indicatorCategory, onSelectIndicator, onIndicatorSearch, onIndicatorCategory,
  onIndicatorMappingChange, onPreviewIndicator, onConfigureIndicator,
  drillthrough, drillthroughRequest, onDrillThrough, onDrillPage, onCloseDrillthrough,
  onDrillSearch, onDrillColumns, onDrillSort,
}) {
  const section = element('section', 'consolidation-panel consolidation-analytics')
  section.append(element('h2', '', 'Análisis de Datos'))
  section.append(feedback('info', 'Consultas multidimensionales sobre fuentes autorizadas. Los hechos se agregan de forma independiente y solo se reúnen mediante dimensiones conformadas; no se aceptan consultas SQL libres y cada total se recalcula en su propio contexto.'))
  if (!sources.length) {
    section.append(feedback('info', 'Incorpora y guarda fuentes en un proyecto antes de definir el modelo semántico.'))
    return section
  }
  if (!catalog) {
    section.append(feedback('info', 'Cargando catálogo semántico…'))
    return section
  }
  const tabs = element('nav', 'analytics-subtabs')
  tabs.setAttribute('aria-label', 'Secciones de análisis de datos')
  for (const [id, label] of SUBTABS) {
    const tab = button(label, `consolidation-tab${subtab === id ? ' consolidation-tab--active' : ''}`, () => onSubtab(id))
    tab.setAttribute('aria-pressed', String(subtab === id))
    tabs.append(tab)
  }
  section.append(tabs)
  if (subtab === 'explorer') section.append(renderExplorer({
    sources, catalog, query, result, busy, onQueryChange, onRunQuery, onSaveQuery, onExport,
    drillthrough, drillthroughRequest, onDrillThrough, onDrillPage, onCloseDrillthrough,
    onDrillSearch, onDrillColumns, onDrillSort,
  }))
  else if (subtab === 'measures') section.append(renderMeasures({ catalog, sources, busy, onSaveCatalog, onVersionMeasure, onArchiveMeasure }))
  else if (subtab === 'indicators') section.append(renderIndicatorLibrary({
    catalog, library: indicatorLibrary, selectedId: selectedIndicatorId, mappings: indicatorMappings,
    preview: indicatorPreview, searchText: indicatorSearch, category: indicatorCategory, busy,
    onSelect: onSelectIndicator, onSearch: onIndicatorSearch, onCategory: onIndicatorCategory,
    onMappingChange: onIndicatorMappingChange, onPreview: onPreviewIndicator, onConfigure: onConfigureIndicator,
  }))
  else if (subtab === 'dimensions') section.append(renderDimensions({ catalog, sources, busy, onSaveCatalog }))
  else if (subtab === 'temporal') section.append(renderTemporal({ catalog, sources, query, busy, onSaveCatalog, onQueryChange, onRunQuery }))
  else if (subtab === 'saved') section.append(renderSaved({ catalog, query, result, busy, onRunSaved, onDeleteSaved }))
  else {
    section.append(element('h3', '', 'Diagnóstico analítico'))
    if (diagnostics) {
      section.append(feedback(diagnostics.valid ? 'info' : 'warning', diagnostics.valid ? 'El plan se validó sin ejecutar una consulta.' : diagnostics.detail))
      section.append(element('pre', 'analytics-plan', JSON.stringify(diagnostics.plan ?? diagnostics, null, 2)))
    } else section.append(feedback('info', 'Valida una consulta en el Explorador para ver las rutas, granularidad y límites aplicados.'))
    if (result?.performance) section.append(feedback('info', `Última ejecución: ${result.performance.input_rows.toLocaleString('es-DO')} filas de entrada, ${result.performance.filtered_rows.toLocaleString('es-DO')} después de filtros y ${result.performance.groups.toLocaleString('es-DO')} grupos.`))
  }
  return section
}

export function renderDashboardAnalyticsResult(result, catalog, query) {
  const section = element('div', 'dashboard-consolidation-analytics-result')
  const measures = (query.measure_ids ?? [])
    .map((id) => catalog.measures.find((item) => item.measure_id === id))
    .filter(Boolean)
  if (measures.length) {
    const totals = element('div', 'dashboard-intelligence-kpi-grid')
    for (const measure of measures) {
      const value = result.totals?.[measure.name]
      if (value === undefined || value === null) continue
      const card = element('div', 'dashboard-intelligence-kpi-item')
      card.append(element('span', '', `${measure.name}${measure.currency ? ` · ${measure.currency}` : measure.unit ? ` · ${measure.unit}` : ''}`))
      card.append(element('strong', '', formatDashboardMeasure(value, measure)))
      totals.append(card)
    }
    if (totals.childElementCount) section.append(totals)
  }
  const visualization = query.visualization ?? { type: 'table' }
  if (visualization.type === 'matrix') {
    const matrix = renderMatrix(result, catalog, query, () => {})
    if (matrix) section.append(matrix)
  } else if (visualization.type !== 'table' && visualization.type !== 'kpi') {
    const chart = renderAnalyticalChart(result, catalog, query, () => {}, false)
    if (chart) section.append(chart)
  }
  if (!['kpi', 'matrix'].includes(visualization.type) && result.columns?.length) {
    section.append(dataTable(result.columns, result.records ?? [], {
      wrapperClassName: 'native-table-wrap analytics-result-table',
    }))
  }
  if (!section.childElementCount) section.append(feedback('info', 'La consulta se ejecutó, pero no devolvió resultados para presentar.'))
  return section
}

function formatDashboardMeasure(value, measure) {
  const number = Number(value)
  if (!Number.isFinite(number)) return String(value)
  const options = { maximumFractionDigits: measure.decimals ?? 2 }
  if (measure.format === 'percentage') {
    return `${new Intl.NumberFormat('es-DO', options).format(number * 100)}%`
  }
  if (measure.currency && /^[A-Z]{3}$/.test(measure.currency)) {
    try { return new Intl.NumberFormat('es-DO', { ...options, style: 'currency', currency: measure.currency }).format(number) }
    catch { /* Usa el formato numérico si la moneda del catálogo no está admitida por el navegador. */ }
  }
  return new Intl.NumberFormat('es-DO', options).format(number)
}