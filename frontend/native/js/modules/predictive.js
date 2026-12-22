import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { requestApi } from '../services/api-client.js'
import { getActiveCompanyId } from '../services/active-company.js'

const api = '/api/v1/dashboard/forecast/predictive/'
const models = '/api/v1/projected/published-models'
const secondary = 'data-native-button data-native-button--outline'
const fmt = n => n == null ? '—' : Number(n).toLocaleString('es', { maximumFractionDigits: 3 })
const opt = (value, label) => ({ value: String(value), label })
const split = text => text.split(',').map(x => x.trim()).filter(Boolean)
const labels = { codigo: 'Artículo', fecha: 'Fecha de venta', cantidad: 'Unidades vendidas', devolucion: 'Devoluciones',
  id: 'ID único de línea', inventario: 'Disponibilidad histórica', unidad: 'Unidad de medida', maestro: 'Identidad maestra' }

export function matrix(series) {
  const calendar = [...new Set(series.flatMap(s => s.labels))].sort()
  const future = [...new Set(series.flatMap(s => (s.periods ?? []).map(v => v.period)))].sort()
  return {
    columns: ['Serie', ...calendar, ...future.map(v => 'Estimado ' + v)],
    rows: series.map(s => Object.fromEntries([['Serie', s.key], ...s.labels.map((x,i) => [x, fmt(s.values[i])]),
      ...(s.periods ?? []).map(p => ['Estimado ' + p.period, fmt(p.units)])])),
  }
}

function results(host, data, chart) {
  const { config, series } = data
  host.replaceChildren(element('h3', '', data.run_id ? 'Pronóstico guardado · ' + data.status : 'Histórico observado'))
  host.append(element('p', '', [data.provenance.model_name, 'v' + config.version, data.provenance.source_name,
    config.level, 'Agregación directa', config.frequency, config.unit, 'Corte ' + config.cutoff,
    data.start + ' → ' + data.end, config.days + ' días', data.run_id].filter(Boolean).join(' · ')))
  if (data.latest === false) host.append(feedback('info','Existe una versión posterior. Este resultado conserva la versión original.'))
  const table = element('div')
  const detail = element('div')
  const selector = selectInput('predict-series', series.map((s,i) => opt(i,s.key)), '0')
  const filter = textInput({name:'predict-filter', placeholder:'Buscar serie'})
  filter.oninput = () => {
    const rows = series.filter(s => s.key.toLowerCase().includes(filter.value.toLowerCase()))
    const view = matrix(rows)
    table.replaceChildren(dataTable(view.columns,view.rows))
  }
  filter.oninput()
  selector.onchange = () => {
    const s = series[Number(selector.value)]
    detail.replaceChildren(element('p', '', s.classification + ' · ' + s.labels[0] + ' → ' + s.labels.at(-1)))
    for (const text of s.blockers) detail.append(feedback('error', text))
    for (const text of s.warnings) detail.append(feedback('info', text))
    if (!s.method) return
    detail.append(chart({history:s.labels.slice(-36).map((period,i)=>({period,value:s.values.slice(-36)[i]})),
      forecast:s.periods.map(p=>({period:p.period,value:p.units}))}))
    if (s.interval) detail.append(feedback('info', 'Intervalo empírico acumulado · ' + fmt(s.interval.lower) + ' a ' +
      fmt(s.interval.upper) + ' · objetivo 90 % con nueve errores. Cobertura no garantizada.'))
    else detail.append(feedback('info','Sin suficientes horizontes independientes para calibrar un intervalo.'))
    detail.append(element('h3', '', s.method + ' · ' + fmt(s.total) + ' ' + config.unit + ' acumuladas'),
      element('p', '', 'Selección histórica por ' + config.metric.toUpperCase() + '. Prueba reservada · observado ' +
        fmt(s.holdout.actual) + ' · estimado ' + fmt(s.holdout.estimate) + ' · error ' + fmt(s.holdout.error)),
      dataTable(['Método','MAE','RMSE','WAPE %','MASE','Sesgo','Error acumulado'], s.scores.map(r => ({
        Método:r.method, MAE:fmt(r.mae), RMSE:fmt(r.rmse), 'WAPE %':fmt(r.wape), MASE:fmt(r.mase),
        Sesgo:fmt(r.bias), 'Error acumulado':fmt(r.error_sum),
      }))))
    const scenario = textInput({name:'manual-scenario', type:'number', min:0.01, max:100, value:'1'})
    scenario.step = '0.01'
    const total = element('p')
    scenario.oninput = () => {
      total.textContent = scenario.checkValidity() && scenario.value ? 'Escenario manual · ' + fmt(s.total * Number(scenario.value)) + ' ' + config.unit : ''
    }
    scenario.oninput()
    detail.append(field('Factor manual, sin intervalo estadístico', scenario), total)
  }
  selector.onchange()
  host.append(field('Matriz temporal',filter), table, field('Detalle de la serie', selector), detail)
}

export function renderPredictive(host, token, chart) {
  const companyId = getActiveCompanyId()
  const box = element('section', 'dashboard-native-forecast data-native-card')
  host.append(box)
  const status = element('div')
  const catalog = element('div','projected-native-mapping-grid')
  const form = element('div')
  const saved = element('div')
  const output = element('div')
  box.append(element('h2','','Pronóstico sobre una publicación'), catalog, saved, form, status, output)
  let generation = 0
  const get = (path, body) => requestApi(path, { token, companyId, ...(body ? { method:'POST', body } : {}) })
  const task = async (work, show) => {
    const id = ++generation
    status.replaceChildren(feedback('info','Procesando…'))
    try {
      const response = await work()
      if (generation !== id || companyId !== getActiveCompanyId() || !box.isConnected) return
      status.replaceChildren()
      show(response)
    } catch (e) {
      if (generation === id) status.replaceChildren(feedback('error',e.message))
    }
  }
  const select = (name, options, value='') => selectInput('predict-' + name, options, value)
  const search = textInput({name:'predict-search', placeholder:'Buscar publicación'})
  function list(offset=0) {
    task(() => get(models + '?' + new URLSearchParams({search:search.value,offset,limit:50})), page => {
      const model = select('model', [opt('','Selecciona un modelo'), ...page.items.map(m => opt(m.model_id,m.name))])
      const versions = element('div')
      const sources = element('div')
      catalog.replaceChildren(field('Buscar',search), field('Modelo',model), versions, sources)
      if (offset) catalog.append(button('Anterior',secondary,()=>list(offset-50)))
      if (page.total > offset+50) catalog.append(button('Siguiente',secondary,()=>list(offset+50)))
      form.replaceChildren()
      saved.replaceChildren()
      output.replaceChildren()
      model.onchange = () => {
        versions.replaceChildren()
        sources.replaceChildren()
        form.replaceChildren()
        saved.replaceChildren()
        output.replaceChildren()
        if (!model.value) { generation++; return }
        const path = models + '/' + model.value + '/versions'
        task(() => get(path), items => {
          const version = select('version',items.map(v => opt(v.version, 'v'+v.version+' · '+v.published_at)), String(items[0].version))
          versions.append(field('Versión',version))
          version.onchange = () => {
            sources.replaceChildren()
            form.replaceChildren()
            saved.replaceChildren()
            output.replaceChildren()
            task(() => get(path+'/'+version.value), ctx => {
              const source = select('source',[opt('','Selecciona ventas'), ...ctx.sources.filter(s=>s.availability==='available')
                .map(s=>opt(s.source_id, s.logical_name+' · '+s.rows+' filas'))])
              sources.append(field('Fuente o derivado',source))
              source.onchange = () => {
                form.replaceChildren()
                output.replaceChildren()
                if (!source.value) { generation++; return }
                const ref = {model_id:model.value,version:Number(version.value),source_id:source.value,snapshot:ctx.model.snapshot_sha256}
                task(() => get(api+'context?'+new URLSearchParams(ref)), info => mapping(ctx,ref,info))
              }
              function history(offset) {
                task(()=>get(api+'runs?model_id='+model.value+'&version='+version.value+'&offset='+offset), rows=>{
                  const picker = select('saved',[opt('','Abrir ejecución guardada'), ...rows.map(r=>opt(r.run_id,
                    r.created_at+' · '+r.config.level+' · '+r.config.days+' días · '+r.status))])
                  picker.onchange = () => {
                    if (!picker.value) return
                    task(()=>get(api+'runs/'+picker.value), data=>{
                      results(output,data,chart)
                      saved.append(button('Recuperar mapeo y parámetros',secondary,()=>{
                        source.value = data.config.source_id
                        task(()=>get(api+'context?'+new URLSearchParams({model_id:model.value,version:version.value,
                          snapshot:ctx.model.snapshot_sha256,source_id:source.value})),info=>mapping(ctx,data.config,info))
                      }))
                    })
                  }
                  saved.replaceChildren(field('Registro de esta versión',picker))
                  if (offset) saved.append(button('Anterior',secondary,()=>history(offset-25)))
                  if (rows.length===25) saved.append(button('Más',secondary,()=>history(offset+25)))
                })
              }
              saved.append(button('Ver ejecuciones guardadas',secondary,()=>history(0)))
            })
          }
          version.onchange()
        })
      }
    })
  }
  function mapping(ctx, ref, info) {
    const src = ctx.sources.find(s=>s.source_id===ref.source_id)
    const grid = element('div','projected-native-mapping-grid')
    const controls = {}
    const add = (key, title, control) => {
      controls[key]=control
      const wrapper=field(title,control)
      grid.append(wrapper)
      return wrapper
    }
    form.replaceChildren(element('p','',src.logical_name+' · '+ctx.model.published_at+' · '+(ctx.quality?.warnings?.length ?? 0)+
      ' advertencias de calidad · '+ref.snapshot.slice(0,12)+'…'), element('p','',
      'Dimensiones · '+ctx.dimensions.map(d=>d.label||d.column).join(', ')),grid)
    add('layout','Estructura',select('layout',[opt('transactions','Transacciones'),opt('periods','Totales por período'),opt('wide','M12 a M1')],ref.layout??'transactions'))
    add('level','Nivel directo',select('level',['codigo','familia','marca','categoria','proveedor','almacen'],ref.level??'codigo'))
    add('frequency','Frecuencia',select('frequency',[opt('D','Diaria'),opt('W-SUN','Semanal hasta domingo'),opt('M','Mensual')],ref.frequency??'M'))
    add('cutoff','Corte de entrenamiento',textInput({name:'predict-cutoff',type:'date',value:ref.cutoff??''}))
    add('unit','Unidad física',textInput({name:'predict-unit',value:ref.unit??''}))
    add('days','Días',select('days',['30','60','90'],String(ref.days??60)))
    add('window','Ventana de medias',select('window',['3','6','12'],String(ref.window??3)))
    add('metric','Métrica',select('metric',['mae','rmse','wape'],ref.metric??'mae'))
    for (const key of ['warehouses','selections']) add(key,key==='warehouses'?'Almacenes separados por coma':'Hasta 20 series separadas por coma',textInput({name:'predict-'+key,value:ref[key]?.join(', ')??''}))
    const dim = select('dimension',[opt('','En la fuente de ventas'), ...ctx.sources.filter(s=>s!==src).map(s=>opt(s.source_id,s.logical_name))],ref.dimension_id??'')
    add('dimension_id','Dimensión relacionada',dim)
    const dimCol=element('div')
    grid.append(dimCol)
    dim.onchange=()=>{
      const table=ctx.sources.find(s=>s.source_id===dim.value)
      const col=select('dimension-column',[opt('','Selecciona atributo'),...(table?.columns??[])],ref.dimension_column??'')
      controls.dimension_column=col
      dimCol.replaceChildren()
      if (table) dimCol.append(field('Atributo del nivel',col))
    }
    dim.onchange()
    const fields={}
    for (const key of info.roles) {
      const control=select(key,[opt('','Sin asignar'),...src.columns],ref.mapping?.[key]??'')
      fields[key]=control
      const wrapper=field(labels[key]??key,control)
      const hints=info.suggestions[key]
      if (hints?.length) wrapper.append(element('small','', 'Evidencia · '+hints.map(h=>h.evidence.join(' / ')).join(', ')))
      grid.append(wrapper)
    }
    const confirm=element('div')
    grid.onchange=()=>{generation++;confirm.replaceChildren();output.replaceChildren();status.replaceChildren()}
    const preview=button('Previsualizar series',secondary,()=>{
      const body={model_id:ref.model_id,version:ref.version,source_id:ref.source_id,snapshot:ref.snapshot,
        mapping:Object.fromEntries(Object.entries(fields).filter(([,v])=>v.value).map(([k,v])=>[k,v.value]))}
      for (const [k,v] of Object.entries(controls)) body[k]=v.value||null
      for (const k of ['days','window']) body[k]=Number(body[k])
      for (const k of ['warehouses','selections']) body[k]=split(body[k]??'')
      confirm.replaceChildren()
      task(()=>get(api+'preview',body),data=>{
        results(output,data,chart)
        confirm.append(button('Confirmar y guardar pronóstico','data-native-button',()=>{
          if (!window.confirm('¿Confirmas que los valores son unidades físicas, el mapeo y los períodos están completos y revisaste los avisos?')) return
          confirm.replaceChildren()
          task(()=>get(api+'runs',{...body,confirmed:true}),run=>results(output,run,chart))
        }))
      })
    })
    form.append(preview,confirm)
  }
  search.onchange=()=>list()
  list()
}
