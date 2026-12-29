import { element, field, textInput } from '../core/dom.js'

export const salesPrompt = 'Indicadores de ventas'

export function salesOptions(ui) {
  if (ui.goal.trim().toLowerCase() !== salesPrompt.toLowerCase()) return null
  const { as_of, family, articles } = ui.sales || {}
  const codes = articles?.split(',').map(value => value.trim()).filter(Boolean) || []
  if (!as_of && !family?.trim() && !codes.length) return null
  return { as_of: as_of || null, family: family?.trim() || null, articles: codes }
}

export function salesFields(ui, clear) {
  const fields = element('fieldset', 'arex-sales-fields')
  fields.append(element('legend', '', 'Filtros opcionales de esta vista · El chat consulta todo el período'))
  ui.sales ||= {}
  for (const [key, title, hint] of [
    ['as_of', 'Mes hasta el día elegido', ''],
    ['family', 'Familia exacta', 'Todas las familias'],
    ['articles', 'Códigos separados por coma', 'Hasta 50, por ejemplo 000101, 000102'],
  ]) {
    const input = textInput({ name: 'sales-' + key, value: ui.sales[key], placeholder: hint,
      type: key === 'as_of' ? 'date' : 'text', maxLength: key === 'articles' ? 5100 : 100, autocomplete: 'off' })
    input.addEventListener('input', () => {
      ui.sales[key] = input.value
      clear()
    })
    fields.append(field(title, input))
  }
  fields.append(element('small', '', 'Sin fecha se incluyen todas las ventas. Las comparaciones usan el último día observado como corte.'))
  return fields
}

// Mantener los centavos y los seis decimales recibidos sin pasar por coma flotante.
function amount(value) {
  if (value == null) return '—'
  const [integer, decimals] = value.split('.')
  return integer.replace(/\B(?=(\d{3})+(?!\d))/g, '.') + ',' + decimals
}

const percent = value => value == null ? '—' : amount(value) + ' %'

function grid(caption, headers, rows, total) {
  const box = element('div', 'arex-sales-scroll')
  box.tabIndex = 0
  box.setAttribute('role', 'region')
  box.setAttribute('aria-label', caption)
  const table = element('table')
  table.append(element('caption', '', caption))
  const head = table.createTHead().insertRow()
  for (const title of headers) head.append(element('th', '', title))
  const body = table.createTBody()
  for (const values of rows) {
    const row = body.insertRow()
    values.forEach((value, index) => row.append(element(index ? 'td' : 'th', '', value)))
  }
  if (total) {
    const foot = table.createTFoot().insertRow()
    for (const value of total) foot.append(element('th', '', value))
  }
  box.append(table)
  return box
}

function fold(label, ...content) {
  const node = element('details')
  node.append(element('summary', '', label), ...content)
  return node
}

export function salesCard(data) {
  const a = data.analysis
  const m = a.trace
  const box = element('div', 'arex-sales')
  const names = Object.fromEntries(data.sources.map(s => [s.source_id, s.logical_name]))
  const scope = [a.period, a.options.family, a.options.articles.join(', ')].filter(Boolean).join(' · ')
  box.append(element('strong', '', scope + ' · ' + a.currency))
  for (const warning of a.warnings) box.append(element('p', '', warning))

  const metricLabels = ['Líneas', 'Ventas', 'Costo', 'Beneficio', 'Margen']
  const metrics = r => [r.lines, amount(r.sales), amount(r.cost), amount(r.profit), percent(r.margin_pct)]
  box.append(grid('Ventas netas por familia · ' + a.currency, ['Familia', ...metricLabels, '% general', '% filtrado'],
    a.families.map(r => [r.family, ...metrics(r), percent(r.general_pct), percent(r.filtered_pct)]),
    ['Total filtrado', ...metrics(a.total), '', '']))
  box.append(element('small', '', 'Total general del período · ' + amount(a.general_total) + ' ' + a.currency +
    ' · ' + a.general_lines + ' líneas antes de filtrar familia y artículos.'))

  if (a.comparisons.length) {
    const windowLabel = w => w.start + ' al ' + w.end
    const current = a.comparisons[0]
    box.append(grid('Corte mensual · ' + windowLabel(current.current_window) + ' · ' + a.currency,
      ['Base', 'Desde / hasta', 'Actual', 'Anterior', 'Variación', 'Crecimiento'],
      a.comparisons.map(c => [c.kind === 'previous_month' ? 'Mes anterior' : 'Año anterior', windowLabel(c.window),
        amount(c.current), amount(c.previous), amount(c.change), c.reason || percent(c.growth_pct)])))
    box.append(element('small', '', 'Se comparan los mismos días del mes con los filtros elegidos. El corte observado no garantiza un cierre contable.'))
  }
  box.append(fold('Participación por artículo · ' + a.articles.length,
    grid('Detalle de la selección · ' + a.currency, ['Familia', 'Artículo', ...metricLabels, 'Base familiar', '% general', '% filtrado', '% familia'],
      a.articles.map(r => [r.family, r.article, ...metrics(r), amount(r.parent_total), percent(r.general_pct),
        percent(r.filtered_pct), percent(r.parent_pct)])),
    element('p', '', 'Cada participación divide la venta del artículo por las ventas del período sin filtros, de la selección o de su familia filtrada. Los importes negativos pueden generar participaciones negativas o superiores al 100 %.')))
  const explanations = [
    names[m.fact] + ' → ' + names[m.dimension] + ' · ' + (m.confirmed ? 'Relación confirmada' : 'Cruce solo para esta lectura'),
    m.left.join(' + ') + ' → ' + m.right.join(' + ') + ' · N:1 · Filtro de artículos a ventas.',
    m.matched + ' líneas coincidentes · ' + m.unique + ' claves distintas · Línea única por ' + m.line + '.',
    'Suma de ' + m.amount + ' por ' + m.family + ' y ' + m.article + ' · Moneda según ' + m.currency + '.',
    m.cost && 'Beneficio bruto = ventas netas − suma de ' + m.cost + '. Margen = 100 × beneficio / ventas en cada nivel.',
    m.date && 'Fecha según ' + m.date + '. Crecimiento = 100 × (actual − anterior) / anterior, con base positiva.',
    'Control por clave completa y suma independiente en centavos. Porcentajes a seis decimales. El guion indica una métrica no disponible.',
    [a.version, ...Object.entries(a.templates).map(([name, version]) => name + ' v' + version)].join(' · '),
  ]
  box.append(fold('Cómo se calculó y verificó', ...explanations.filter(Boolean).map(t => element('p', '', t))))
  return box
}
