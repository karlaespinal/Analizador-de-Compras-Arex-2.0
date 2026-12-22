import { button, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { requestApi } from '../services/api-client.js'

const outline = 'data-native-button data-native-button--outline'
const inputs = {
  articulos: 'codigo descripcion marca familia categoria proveedor costo moneda minimo maximo leadtime min_pedido_proveedor multiplo_proveedor identidad maestro numero_interno unidad',
  proveedores: 'proveedor nombre leadtime min_pedido_proveedor multiplo_proveedor unidad',
  ventas: 'codigo fecha cantidad tipo almacen unidad',
  ordenes: 'codigo orden linea ordenada recibida estado pendiente proveedor almacen fecha_pedido fecha_llegada unidad',
  envios: 'codigo orden linea transito almacen proveedor unidad',
}

export function feedControls(state, change) {
  const panel = element('details', 'projected-native-mapping')
  panel.open = Boolean(state.feedsOpen)
  panel.ontoggle = () => { state.feedsOpen = panel.open }
  panel.append(element('summary', '', 'Fuentes complementarias y unidades'))
  panel.append(feedback('info', 'Usa inventario disponible como fuente principal. Vincula por código textual exacto. Ventas requieren fecha y cantidad. Los envíos requieren órdenes y la misma clave de orden y línea. Los saldos deben corresponder al corte.'))
  const grid = element('div', 'projected-native-mapping-grid')
  panel.append(grid)
  for (const [key, label] of [['unidad','Unidad'], ['moneda','Moneda (ISO)'], ['almacenes','Almacenes separados por coma · vacío incluye todos']]) {
    const value = state.config[key]
    const input = textInput({ name: key, value: Array.isArray(value) ? value.join(', ') : value ?? '' })
    input.onchange = () => change(key, key === 'almacenes' ? input.value.split(',').map(x => x.trim()).filter(Boolean) : input.value.trim() || null)
    grid.append(field(label, input, 'native-field'))
  }
  const feeds = state.config.feeds ?? {}
  const sources = state.publishedContext.sources.filter(x => x.source_id !== state.publishedSourceId && x.availability === 'available')
  for (const [role, fields] of Object.entries(inputs)) {
    const feed = feeds[role]
    const select = selectInput(role, [{ value: '', label: 'Sin vincular' }, ...sources.map(x => ({ value: x.source_id, label: x.logical_name }))], feed?.source_id ?? '')
    select.onchange = () => {
      const next = { ...feeds }
      if (select.value) next[role] = { source_id: select.value, fields: {} }
      else delete next[role]
      change('feeds', next)
    }
    grid.append(field(role, select, 'native-field'))
    const source = sources.find(x => x.source_id === feed?.source_id)
    if (!source) continue
    const group = element('div', 'projected-native-mapping-grid')
    panel.append(element('h3', '', source.logical_name), group)
    for (const key of fields.split(' ')) {
      const control = selectInput(role + '-' + key, [{ value: '', label: 'Sin asignar' }, ...source.columns.map(value => ({ value, label: value }))], feed.fields[key] ?? '')
      control.onchange = () => {
        const mapping = { ...feed.fields }
        if (control.value) mapping[key] = control.value
        else delete mapping[key]
        change('feeds', { ...feeds, [role]: { ...feed, fields: mapping } })
      }
      const required = state.publishedContext.procurement?.conditional?.[role]?.required?.includes(key)
      const wrapper = field(key.replaceAll('_', ' ') + (required ? ' *' : ''), control, 'native-field')
      const type = source.dtype_manifest?.find(item => item.name === control.value)?.dtype
      if (type) wrapper.append(element('small', '', 'Tipo publicado · ' + type))
      group.append(wrapper)
    }
  }
  return panel
}

export function diagnosis(validation) {
  const d = validation.model?.planning_diagnostics ?? {}
  const labels = {
    processable_items: 'Artículos', rows_without_stock: 'Sin inventario', rows_without_supplier: 'Sin proveedor',
    rows_without_cost: 'Sin costo válido', rows_without_sales_history: 'Sin histórico',
    rows_with_zero_sales_history: 'Sin ventas', duplicate_item_code_rows: 'Filas con código repetido',
    ambiguous_identity_rows: 'Identidad ambigua', duplicate_order_line_rows: 'Posibles órdenes repetidas',
    returns: 'Devoluciones', negative_periods: 'Netos negativos', missing_periods: 'Períodos sin información',
    cancelled_orders: 'Órdenes canceladas', partial_receipts: 'Recepciones parciales',
  }
  return [...Object.entries(labels).filter(([key]) => d[key] != null).map(([key,label]) => label + ' · ' + d[key]),
    ...Object.entries(d.periods ?? {}).map(([key,value]) => key + ' → ' + value), ...validation.warnings].join('\n')
}

export function planControls(state, result = false) {
  const box = element('section', 'projected-native-mapping')
  const options = { token: state.accessToken, companyId: state.companyId || null }
  const output = element('div')
  const action = (label, fn) => button(label, outline, async () => {
    try { await fn() } catch (error) { output.replaceChildren(feedback('error', error.message)) }
  })
  const base = '/api/v1/projected/'
  if (result) {
    const { result_id, summary, config } = state.calculation
    box.append(action('Guardar revisión', async () => {
      const version = state.query?.version
      if (version == null) throw new Error('Espera a que se cargue el detalle.')
      const saved = await requestApi(base + 'results/' + result_id + '/plans?revision=' + version, { ...options, method: 'POST' })
      output.replaceChildren(feedback('info', 'Revisión guardada · ' + saved.plan_id))
    }))
    for (const [key, groups] of Object.entries(summary.concentration ?? {})) {
      box.append(element('p', 'data-native-privacy', 'Sugerencia inicial por ' + key + ' · ' + groups.map(g => g.name + ' ' + g.units + ' ' + (config.unidad ?? '')).join(' · ')))
    }
  }
  const modelId = state.publishedModelId
  async function show(id, offset) {
    const compare = result && state.calculation.config.unidad ? '&compare=' + encodeURIComponent(state.calculation.result_id) : ''
    const { metadata: meta, records, changes } = await requestApi(base + 'plans/' + id + '?offset=' + offset + compare, options)
    output.replaceChildren(element('p', '', 'Versión ' + meta.model_version + ' · original ' + meta.original_units + ' · revisado ' + meta.final_units))
    if (result && state.calculation.config.unidad && state.calculation.config.unidad === meta.request.config.unidad) {
      output.append(feedback('info', 'Diferencia en unidades sugeridas respecto al original guardado · ' + (state.calculation.summary.suggested_units - meta.original_units)))
    }
    for (const [index, row] of records.entries()) {
      const detail = element('details')
      detail.append(element('summary', '', row['Código'] + ' · ' + (row['Cantidad ajustada'] ?? row['Sugerido de compra'])))
      if (changes) {
        const delta = Object.entries(changes[index]).filter(([k]) => k !== 'codigo')
        detail.append(element('p', '', delta.length ? 'Variación actual frente a guardado · ' + delta.map(([k,v]) => k + ' ' + v).join(' · ') : 'Sin coincidencia actual'))
      }
      for (const [key, value] of Object.entries(row)) detail.append(element('div', '', key + ' · ' + (value ?? '—')))
      output.append(detail)
    }
    if (offset) output.append(action('Anterior', () => show(id, offset - 50)))
    if (offset + 50 < meta.items) output.append(action('Siguiente', () => show(id, offset + 50)))
    const params = element('details')
    params.append(element('summary', '', 'Origen y parámetros'), element('pre', '', JSON.stringify(meta.request, null, 2)))
    output.append(params)
  }
  async function list(offset) {
    const plans = await requestApi(base + 'plans?model_id=' + modelId + '&offset=' + offset, options)
    output.replaceChildren(element('p', '', plans.length ? 'Selecciona una revisión' : 'Sin revisiones'))
    for (const p of plans) output.append(action('v' + p.version + ' · ' + new Date(p.saved).toLocaleString('es') + ' · ' + p.units, () => show(p.plan_id, 0)))
    if (offset) output.append(action('Anteriores', () => list(offset - 25)))
    if (plans.length === 25) output.append(action('Más', () => list(offset + 25)))
  }
  box.append(action(result ? 'Comparar con revisión' : 'Ver planificaciones guardadas', () => list(0)), output)
  return box
}
