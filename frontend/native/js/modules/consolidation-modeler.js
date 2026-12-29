import { button, element, feedback, field, selectInput } from '../core/dom.js'

const WORLD_WIDTH = 3000
const WORLD_HEIGHT = 1900
const CARD_WIDTH = 270
const CARD_HEIGHT = 510
const COLUMN_PAGE_SIZE = 35
const classifications = [
  ['unclassified', 'Sin clasificar'],
  ['fact', 'Hechos'],
  ['dimension', 'Dimensión'],
  ['bridge', 'Puente'],
  ['reference', 'Referencia'],
  ['transactional', 'Transaccional'],
]

function clone(value) {
  return JSON.parse(JSON.stringify(value))
}

function modelTable(sourceId, index) {
  return {
    source_id: sourceId,
    x: 80 + (index % 6) * 340,
    y: 80 + Math.floor(index / 6) * 550,
    expanded: true,
    classification: 'unclassified',
  }
}

export function arrangeModel(model, mode, sources, relationships) {
  const arranged = clone(model)
  const nodes = arranged.tables
  if (!nodes.length) return arranged
  const sourceIds = new Set(nodes.map((node) => node.source_id))
  const confirmed = relationships.filter((item) => item.status === 'confirmed'
    && sourceIds.has(item.source_id) && sourceIds.has(item.target_id))
  const neighbors = new Map(nodes.map((node) => [node.source_id, new Set()]))
  for (const relation of confirmed) {
    neighbors.get(relation.source_id).add(relation.target_id)
    neighbors.get(relation.target_id).add(relation.source_id)
  }
  const positions = new Map()
  if (mode === 'star') {
    const center = [...nodes].sort((a, b) => neighbors.get(b.source_id).size - neighbors.get(a.source_id).size)[0]
    const leaves = nodes.filter((node) => node !== center)
    const columns = Math.max(1, Math.min(6, Math.ceil(Math.sqrt(leaves.length))))
    const rows = Math.ceil(leaves.length / columns)
    const centerPosition = { x: 100, y: 100 + Math.floor(Math.max(rows - 1, 0) / 2) * 550 }
    positions.set(center.source_id, centerPosition)
    leaves.forEach((node, index) => {
      positions.set(node.source_id, {
        x: 500 + (index % columns) * 340,
        y: 100 + Math.floor(index / columns) * 550,
      })
    })
  } else if (mode === 'hierarchical' && confirmed.length) {
    const root = [...nodes].sort((a, b) => neighbors.get(b.source_id).size - neighbors.get(a.source_id).size)[0]
    const ranks = new Map([[root.source_id, 0]])
    const queue = [root.source_id]
    while (queue.length) {
      const sourceId = queue.shift()
      for (const neighbor of neighbors.get(sourceId)) {
        if (!ranks.has(neighbor)) {
          ranks.set(neighbor, ranks.get(sourceId) + 1)
          queue.push(neighbor)
        }
      }
    }
    const layers = new Map()
    nodes.forEach((node) => {
      const rank = ranks.get(node.source_id) ?? Math.max(...ranks.values()) + 1
      if (!layers.has(rank)) layers.set(rank, [])
      layers.get(rank).push(node)
    })
    for (const [rank, layer] of layers) {
      layer.forEach((node, index) => positions.set(node.source_id, {
        x: 100 + rank * 510,
        y: 100 + index * 550,
      }))
    }
  } else if (mode === 'components' && confirmed.length) {
    const seen = new Set()
    const components = []
    for (const node of nodes) {
      if (seen.has(node.source_id)) continue
      const component = []
      const queue = [node.source_id]
      seen.add(node.source_id)
      while (queue.length) {
        const sourceId = queue.shift()
        component.push(nodes.find((item) => item.source_id === sourceId))
        for (const neighbor of neighbors.get(sourceId)) {
          if (!seen.has(neighbor)) {
            seen.add(neighbor)
            queue.push(neighbor)
          }
        }
      }
      components.push(component)
    }
    let cursorX = 90
    let cursorY = 90
    let rowHeight = 0
    for (const component of components) {
      const columns = Math.max(1, Math.min(6, Math.ceil(Math.sqrt(component.length))))
      const rows = Math.ceil(component.length / columns)
      const componentWidth = columns * 340
      const componentHeight = rows * 550
      if (cursorX + componentWidth > WORLD_WIDTH - 80) {
        cursorX = 90
        cursorY += rowHeight + 100
        rowHeight = 0
      }
      component.forEach((node, index) => positions.set(node.source_id, {
        x: cursorX + (index % columns) * 330,
        y: cursorY + Math.floor(index / columns) * 550,
      }))
      cursorX += componentWidth + 100
      rowHeight = Math.max(rowHeight, componentHeight)
    }
  } else {
    const columns = Math.max(1, Math.min(6, Math.ceil(Math.sqrt(nodes.length))))
    nodes.forEach((node, index) => positions.set(node.source_id, {
      x: 100 + (index % columns) * 340,
      y: 100 + Math.floor(index / columns) * 550,
    }))
  }
  for (const node of nodes) {
    const point = positions.get(node.source_id)
    if (point) Object.assign(node, point)
  }
  arranged.viewport = { ...arranged.viewport, x: 0, y: 0, zoom: 1 }
  return arranged
}

function svg(tag, attributes = {}) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag)
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, String(value))
  return node
}

function relationshipLabel(value) {
  return value === '1:N' ? ['1', 'N'] : value === 'N:1' ? ['N', '1'] : value === 'N:N' ? ['N', 'N'] : ['1', '1']
}

function makeModal(sources, initial = {}) {
  const overlay = element('div', 'modeler-dialog-backdrop')
  const dialog = element('form', 'data-native-card modeler-dialog')
  dialog.setAttribute('role', 'dialog')
  dialog.setAttribute('aria-modal', 'true')
  dialog.setAttribute('aria-labelledby', 'modeler-relation-title')
  const title = element('h3', '', 'Configurar relación')
  title.id = 'modeler-relation-title'
  dialog.append(title)
  const sourceOptions = sources.map((source) => ({ value: source.source_id, label: source.logical_name }))
  const source = selectInput('modeler-source', sourceOptions, initial.sourceId || sourceOptions[0]?.value || '')
  const target = selectInput('modeler-target', sourceOptions, initial.targetId || sourceOptions[1]?.value || '')
  const pairsContainer = element('div', 'modeler-relation-pairs')
  const pairs = []
  const columnsFor = (sourceId) => sources.find((item) => item.source_id === sourceId)?.columns ?? []
  const addPair = (sourceColumn = '', targetColumn = '') => {
    const row = element('div', 'modeler-relation-pair')
    const sourceField = selectInput('modeler-source-column', columnsFor(source.value).map((column) => ({ value: column, label: column })), sourceColumn || columnsFor(source.value)[0] || '')
    const targetField = selectInput('modeler-target-column', columnsFor(target.value).map((column) => ({ value: column, label: column })), targetColumn || columnsFor(target.value)[0] || '')
    const pair = { sourceField, targetField, row }
    pairs.push(pair)
    row.append(field('Clave de origen', sourceField), field('Clave destino', targetField))
    row.append(button('Quitar', 'data-native-button data-native-button--danger', () => {
      pairs.splice(pairs.indexOf(pair), 1)
      row.remove()
      if (!pairs.length) addPair()
    }))
    pairsContainer.append(row)
  }
  const refreshPairs = () => {
    pairs.length = 0
    pairsContainer.replaceChildren()
    addPair()
  }
  source.addEventListener('change', refreshPairs)
  target.addEventListener('change', refreshPairs)
  const sourceKeys = initial.sourceColumns ?? (initial.sourceColumn ? [initial.sourceColumn] : [])
  const targetKeys = initial.targetColumns ?? (initial.targetColumn ? [initial.targetColumn] : [])
  const pairCount = Math.max(sourceKeys.length, targetKeys.length, 1)
  for (let index = 0; index < pairCount; index += 1) addPair(sourceKeys[index] ?? '', targetKeys[index] ?? '')
  const cardinality = selectInput('modeler-cardinality', [
    { value: 'N:1', label: 'Muchos a uno (N:1)' },
    { value: '1:N', label: 'Uno a muchos (1:N)' },
    { value: '1:1', label: 'Uno a uno (1:1)' },
    { value: 'N:N', label: 'Muchos a muchos (N:N) · no ejecutable' },
  ], initial.cardinality ?? 'N:1')
  const direction = selectInput('modeler-direction', [
    { value: 'single', label: 'Única · declarativa' },
    { value: 'both', label: 'Bidireccional · solo 1:1' },
    { value: 'none', label: 'Sin filtrado declarado' },
  ], initial.filterDirection ?? 'single')
  const actions = element('div', 'modeler-dialog-actions')
  actions.append(button('Cancelar', 'data-native-button data-native-button--outline', () => overlay.remove()))
  const create = button(initial.editing ? 'Revalidar y guardar' : 'Validar y proponer', 'data-native-button', null, { type: 'submit' })
  actions.append(create)
  dialog.append(
    field('Tabla de origen', source),
    field('Tabla de destino', target),
    element('h4', '', 'Columnas de clave (el orden define claves compuestas)'),
    pairsContainer,
    button('Añadir par de columnas', 'data-native-button data-native-button--outline', () => addPair()),
    field('Cardinalidad esperada', cardinality),
    field('Dirección de filtrado propuesta', direction),
    feedback('info', 'La relación se valida con el motor existente y queda propuesta; no activa joins ni filtrado analítico.'),
    actions,
  )
  overlay.append(dialog)
  overlay.addEventListener('pointerdown', (event) => {
    if (event.target === overlay) overlay.remove()
  })
  return {
    overlay,
    dialog,
    source,
    target,
    cardinality,
    direction,
    pairs,
  }
}

export function renderDataModeler({
  sources = [], relationships = [], model, diagnostics, profiles = {}, selectedTableId = '', canvasView = {},
  selectedRelationshipId = '', saved = true, busy = false, onChange = () => {}, onSave = () => {},
  onValidate = () => {}, onCreateRelationship = () => {}, onEditRelationship = () => {},
  onDeleteRelationship = () => {}, onProfile = () => {}, onSelectTable = () => {}, storageMode = 'temporary',
}) {
  const draft = clone(model ?? { tables: [], viewport: { x: 0, y: 0, zoom: 1 } })
  draft.tables ??= []
  draft.viewport ??= { x: 0, y: 0, zoom: 1 }
  let selectedId = selectedTableId
  let relationId = selectedRelationshipId
  let startPort = null
  let dragging = null
  let sourceQuery = ''
  const columnQuery = new Map()
  const columnPages = new Map()
  const undoStack = []
  const redoStack = []
  let restoredViewport = false
  let canvasWorldWidth = WORLD_WIDTH
  let canvasWorldHeight = WORLD_HEIGHT
  const included = new Set(draft.tables.map((table) => table.source_id))
  const sourceById = new Map(sources.map((source) => [source.source_id, source]))
  const profileById = profiles
  const shell = element('section', 'modeler-shell')
  const toolbar = element('div', 'data-native-card modeler-toolbar')
  const leftPanel = element('aside', 'data-native-card modeler-source-panel')
  const canvasPanel = element('section', 'data-native-card modeler-canvas-panel')
  const inspector = element('aside', 'data-native-card modeler-inspector')
  const canvas = element('div', 'modeler-viewport')
  const zoomLabel = element('span', 'modeler-zoom-label')
  const worldFrame = element('div', 'modeler-world-frame')
  const world = element('div', 'modeler-world')
  const edges = svg('svg', { class: 'modeler-edges', viewBox: `0 0 ${WORLD_WIDTH} ${WORLD_HEIGHT}`, role: 'img', 'aria-label': 'Relaciones entre las tablas' })
  const cards = element('div', 'modeler-cards')
  const status = element('span', `modeler-save-state${saved ? '' : ' modeler-save-state--dirty'}`, saved ? 'Guardado' : 'Cambios sin guardar')

  const container = element('div', 'modeler-container')
  const fullscreen = element('dialog', 'modeler-fullscreen')
  fullscreen.setAttribute('aria-label', 'Lienzo de relaciones maximizado')
  const controls = element('div', 'modeler-window-controls')
  const windowModes = [
    ['minimized', 'Minimizar lienzo', 'M4 18h16'],
    ['normal', 'Restaurar lienzo', 'M8 8h12V4H8v4M16 8v12H4V8h12M20 8v8h-4'],
    ['maximized', 'Maximizar lienzo', 'M4 4h16v16H4z'],
  ]
  for (const [mode, label, path] of windowModes) {
    const control = button('', 'modeler-icon-button', () => setCanvasMode(mode), { ariaLabel: label })
    control.title = label
    control.hidden = mode === (canvasView.mode ?? 'normal')
    control.dataset.mode = mode
    const icon = svg('svg', { width: 16, height: 16, viewBox: '0 0 24 24', 'aria-hidden': true })
    icon.append(svg('path', { d: path, fill: 'none', stroke: 'currentColor', 'stroke-width': 2 }))
    control.append(icon)
    controls.append(control)
  }

  function setCanvasMode(mode, focus = true) {
    const maximized = mode === 'maximized'
    if (maximized && !fullscreen.open) {
      container.style.minHeight = `${shell.offsetHeight}px`
      fullscreen.append(shell)
      fullscreen.showModal()
    } else if (!maximized && fullscreen.open) {
      leftPanel.classList.remove('modeler-panel--open')
      inspector.classList.remove('modeler-panel--open')
      fullscreen.close()
      container.prepend(shell)
      container.style.minHeight = ''
    }
    canvasView.mode = mode
    shell.classList.toggle('modeler-shell--minimized', mode === 'minimized')
    for (const control of controls.children) control.hidden = control.dataset.mode === mode
    if (mode !== 'minimized') {
      canvas.scrollLeft = (canvasView.x ?? draft.viewport.x) * draft.viewport.zoom
      canvas.scrollTop = (canvasView.y ?? draft.viewport.y) * draft.viewport.zoom
    }
    if (focus) controls.querySelector(`[data-mode="${mode === 'normal' ? 'maximized' : 'normal'}"]`).focus({ preventScroll: true })
  }

  fullscreen.addEventListener('cancel', (event) => {
    event.preventDefault()
    const relationDialog = shell.querySelector('.modeler-dialog-backdrop')
    if (relationDialog) relationDialog.remove()
    else setCanvasMode('normal')
  })
  canvas.addEventListener('scroll', () => {
    if (!canvas.isConnected || canvasView.mode === 'minimized') return
    canvasView.x = canvas.scrollLeft / draft.viewport.zoom
    canvasView.y = canvas.scrollTop / draft.viewport.zoom
  })

  function commit(mutator, { record = true, repaint = true } = {}) {
    if (record) {
      undoStack.push(clone(draft))
      if (undoStack.length > 50) undoStack.shift()
      redoStack.length = 0
    }
    mutator(draft)
    draft.auto_generated = false
    onChange(clone(draft))
    status.textContent = 'Cambios sin guardar'
    status.classList.add('modeler-save-state--dirty')
    if (repaint) draw()
  }

  function undo() {
    if (!undoStack.length) return
    redoStack.push(clone(draft))
    const previous = undoStack.pop()
    draft.tables = previous.tables
    draft.viewport = previous.viewport
    draft.auto_generated = false
    onChange(clone(draft))
    draw()
    status.textContent = 'Cambios sin guardar'
    status.classList.add('modeler-save-state--dirty')
  }

  function redo() {
    if (!redoStack.length) return
    undoStack.push(clone(draft))
    const next = redoStack.pop()
    draft.tables = next.tables
    draft.viewport = next.viewport
    draft.auto_generated = false
    onChange(clone(draft))
    draw()
    status.textContent = 'Cambios sin guardar'
    status.classList.add('modeler-save-state--dirty')
  }

  function setZoom(value, preserveCenter = true) {
    if (canvasView.mode === 'minimized') setCanvasMode('normal', false)
    const old = Number(draft.viewport.zoom) || 1
    const next = Math.max(0.25, Math.min(2.5, value))
    const centerX = canvas.scrollLeft + canvas.clientWidth / 2
    const centerY = canvas.scrollTop + canvas.clientHeight / 2
    draft.viewport.zoom = next
    worldFrame.style.width = `${canvasWorldWidth * next}px`
    worldFrame.style.height = `${canvasWorldHeight * next}px`
    world.style.transform = `scale(${next})`
    zoomLabel.textContent = `${Math.round(next * 100)}%`
    if (preserveCenter && old) {
      requestAnimationFrame(() => {
        canvas.scrollLeft = centerX * next / old - canvas.clientWidth / 2
        canvas.scrollTop = centerY * next / old - canvas.clientHeight / 2
      })
    }
    onChange(clone(draft))
    status.textContent = 'Cambios sin guardar'
    status.classList.add('modeler-save-state--dirty')
  }

  function fitCanvas() {
    if (canvasView.mode === 'minimized') setCanvasMode('normal', false)
    const visible = draft.tables.filter((table) => sourceById.has(table.source_id))
    if (!visible.length) {
      canvas.scrollTo({ left: 0, top: 0 })
      setZoom(1, false)
      return
    }
    const minX = Math.min(...visible.map((table) => table.x))
    const minY = Math.min(...visible.map((table) => table.y))
    const maxX = Math.max(...visible.map((table) => table.x + CARD_WIDTH))
    const maxY = Math.max(...visible.map((table) => table.y + (table.expanded ? CARD_HEIGHT : 65)))
    const zoom = Math.min((canvas.clientWidth - 80) / Math.max(maxX - minX, 1), (canvas.clientHeight - 80) / Math.max(maxY - minY, 1), 1.25)
    setZoom(zoom, false)
    requestAnimationFrame(() => {
      canvas.scrollLeft = Math.max(0, minX * zoom - 40)
      canvas.scrollTop = Math.max(0, minY * zoom - 40)
    })
  }

  function ensureInModel(sourceId) {
    if (included.has(sourceId)) return
    included.add(sourceId)
    commit((next) => next.tables.push(modelTable(sourceId, next.tables.length)))
  }

  function openRelationDialog(initial = {}, existingRelationship = null) {
    if (sources.length < 2) return
    const modal = makeModal(sources, initial)
    modal.dialog.addEventListener('submit', (event) => {
      event.preventDefault()
      const sourceColumns = modal.pairs.map((pair) => pair.sourceField.value)
      const targetColumns = modal.pairs.map((pair) => pair.targetField.value)
      if (!sourceColumns.length || !targetColumns.length || modal.source.value === modal.target.value) return
      const definition = {
        source_id: modal.source.value,
        source_columns: sourceColumns,
        target_id: modal.target.value,
        target_columns: targetColumns,
        cardinality: modal.cardinality.value,
        filter_direction: modal.direction.value,
      }
      if (existingRelationship) onEditRelationship(existingRelationship.relationship_id, definition)
      else {
        for (const sourceId of [modal.source.value, modal.target.value]) {
          if (!included.has(sourceId)) ensureInModel(sourceId)
        }
        onCreateRelationship(definition)
      }
      modal.overlay.remove()
    })
    shell.append(modal.overlay)
    modal.source.focus()
  }

  function drawSources() {
    leftPanel.replaceChildren()
    const header = element('div', 'modeler-panel-heading')
    header.append(element('h3', '', 'Fuentes'), element('small', '', `${sources.length} disponibles`))
    const search = document.createElement('input')
    search.type = 'search'
    search.placeholder = 'Buscar fuentes…'
    search.setAttribute('aria-label', 'Buscar fuentes del proyecto')
    search.value = sourceQuery
    search.addEventListener('input', () => {
      sourceQuery = search.value
      drawSources()
      leftPanel.querySelector('input[type="search"]')?.focus()
    })
    leftPanel.append(header, search)
    if (!sources.length) leftPanel.append(feedback('info', 'Agrega fuentes desde la pestaña Fuentes de Datos.'))
    for (const source of sources.filter((item) => item.logical_name.toLocaleLowerCase().includes(sourceQuery.toLocaleLowerCase()))) {
      const row = element('article', 'modeler-source-item')
      const copy = element('div', 'modeler-source-copy')
      copy.append(element('strong', '', source.logical_name))
      copy.append(element('small', '', `${source.rows.toLocaleString('es-DO')} filas · ${source.columns.length} columnas`))
      copy.append(element('small', '', `${source.filename}${source.sheet ? ` · ${source.sheet}` : ''}`))
      copy.append(element('small', '', `Perfil: ${profileById[source.source_id] ? 'disponible' : 'bajo demanda'} · ${source.durable ? 'persistente' : 'temporal'}`))
      row.append(copy, button(included.has(source.source_id) ? 'En lienzo' : 'Agregar', 'data-native-button data-native-button--outline modeler-source-add', () => {
        if (included.has(source.source_id)) {
          selectedId = source.source_id
          onSelectTable(source.source_id)
          draw()
        } else ensureInModel(source.source_id)
      }, { disabled: included.has(source.source_id) }))
      leftPanel.append(row)
    }
    leftPanel.append(element('p', 'modeler-note', 'Quitar una tabla del lienzo solo la oculta del modelo visual; no elimina la fuente del proyecto.'))
  }

  function drawProperties() {
    inspector.replaceChildren()
    const header = element('div', 'modeler-panel-heading')
    header.append(element('h3', '', 'Propiedades'))
    inspector.append(header)
    if (relationId) {
      const relation = relationships.find((item) => item.relationship_id === relationId)
      if (relation) {
        inspector.append(element('strong', 'modeler-property-title', `${relation.source_table} → ${relation.target_table}`))
        inspector.append(element('p', 'modeler-property-copy', `${relation.source_columns.join(' + ')} → ${relation.target_columns.join(' + ')}`))
        inspector.append(element('p', 'modeler-property-copy', `Cardinalidad ${relation.cardinality} · ${relation.status} · ${relation.validation_state}`))
        inspector.append(element('p', 'modeler-property-copy', `${relation.matched_records} coincidencias · ${relation.unmatched_records} sin correspondencia · cobertura ${Math.round(relation.row_coverage * 100)}%`))
        inspector.append(element('p', 'modeler-property-copy', `Duplicados ${relation.source_duplicates}/${relation.target_duplicates} · nulos ${relation.source_nulls}/${relation.target_nulls}`))
        inspector.append(button('Editar claves y cardinalidad', 'data-native-button data-native-button--outline', () => openRelationDialog({
          sourceId: relation.source_id,
          sourceColumns: relation.source_columns,
          targetId: relation.target_id,
          targetColumns: relation.target_columns,
          cardinality: relation.cardinality,
          filterDirection: relation.filter_direction,
          editing: true,
        }, relation), { disabled: busy }))
        const direction = selectInput('modeler-selected-direction', [
          { value: 'single', label: 'Única (declarada)' },
          { value: 'both', label: 'Bidireccional (solo 1:1)' },
          { value: 'none', label: 'Sin propagación declarada' },
        ], relation.filter_direction)
        inspector.append(field('Dirección declarada', direction))
        inspector.append(button('Guardar dirección declarada', 'data-native-button data-native-button--outline', () => onEditRelationship(
          relation.relationship_id, { filter_direction: direction.value },
        ), { disabled: busy }))
        if (relation.risk_of_multiplication) inspector.append(feedback('info', 'Riesgo de multiplicación detectado por las validaciones existentes.'))
        if (relation.cardinality === 'N:N') inspector.append(feedback('info', 'N:N se mantiene como relación problemática y no se ejecuta en esta fase.'))
        inspector.append(feedback('info', 'La dirección se conserva como declaración; todavía no hay motor de propagación de filtros.'))
        return
      }
    }
    const table = draft.tables.find((item) => item.source_id === selectedId)
    const source = table ? sourceById.get(table.source_id) : null
    if (!table || !source) {
      inspector.append(feedback('info', 'Selecciona una tabla o una relación para consultar sus propiedades.'))
      return
    }
    const profile = profileById[source.source_id]
    const relationColumns = [...new Set(relationships
      .filter((item) => item.source_id === source.source_id || item.target_id === source.source_id)
      .flatMap((item) => item.source_id === source.source_id ? item.source_columns : item.target_columns))]
    inspector.append(
      element('strong', 'modeler-property-title', source.logical_name),
      element('p', 'modeler-property-copy', `${source.filename}${source.sheet ? ` · ${source.sheet}` : ''}`),
      element('p', 'modeler-property-copy', `${source.rows.toLocaleString('es-DO')} filas · ${source.columns.length} columnas · ${source.source_kind}`),
    )
    const classification = selectInput('modeler-classification', classifications.map(([value, label]) => ({ value, label })), table.classification)
    classification.addEventListener('change', () => commit((next) => {
      next.tables.find((item) => item.source_id === source.source_id).classification = classification.value
    }, { repaint: false }))
    inspector.append(field('Clasificación confirmada', classification))
    const suggestion = diagnostics?.table_suggestions?.find((item) => item.source_id === source.source_id)
    if (suggestion) {
      inspector.append(feedback('info', `Sugerencia: ${classifications.find(([value]) => value === suggestion.suggested_classification)?.[1] ?? suggestion.suggested_classification}. ${suggestion.explanation}`))
      inspector.append(button('Aplicar sugerencia', 'data-native-button data-native-button--outline', () => commit((next) => {
        next.tables.find((item) => item.source_id === source.source_id).classification = suggestion.suggested_classification
      }, { repaint: false }), { disabled: table.classification === suggestion.suggested_classification }))
    }
    const keyColumns = profile?.columns?.filter((item) => item.primary_key_candidate).map((item) => item.name) ?? []
    inspector.append(element('p', 'modeler-property-copy', `Claves candidatas únicas según el perfilado: ${keyColumns.join(', ') || 'ninguna'}. No se declaran como PK confirmadas.`))
    if (!profile) inspector.append(button('Perfilar columnas', 'data-native-button data-native-button--outline', () => onProfile(source.source_id), { disabled: busy }))
    else {
      const details = element('div', 'modeler-profile-facts')
      details.append(element('strong', '', 'Columnas perfiladas'))
      for (const column of profile.columns.slice(0, 40)) {
        const row = element('div', 'modeler-profile-fact')
        row.append(element('span', '', `${column.name} · ${column.suggested_type}`))
        row.append(element('small', '', `${column.null_count} nulos · ${column.duplicate_values} duplicados${column.primary_key_candidate ? ' · clave candidata única' : ''}`))
        details.append(row)
      }
      if (profile.columns.length > 40) details.append(element('small', 'modeler-note', `Se muestran 40 de ${profile.columns.length}; usa el buscador de la tarjeta para navegar las columnas.`))
      inspector.append(details)
    }
    inspector.append(element('p', 'modeler-property-copy', `Columnas en relaciones: ${relationColumns.join(', ') || 'ninguna'}`))
    const attached = relationships.filter((item) => item.source_id === source.source_id || item.target_id === source.source_id)
    inspector.append(element('p', 'modeler-property-copy', `Relaciones asociadas: ${attached.length}`))
    inspector.append(button('Quitar del lienzo', 'data-native-button data-native-button--danger', () => {
      if (!window.confirm(`¿Ocultar ${source.logical_name} del modelo visual? La fuente no se eliminará del proyecto.`)) return
      included.delete(source.source_id)
      selectedId = ''
      onSelectTable('')
      commit((next) => { next.tables = next.tables.filter((item) => item.source_id !== source.source_id) })
    }, { disabled: busy }))
  }

  function drawColumns(table, source, card) {
    const profile = profileById[source.source_id]
    const profileColumns = new Map((profile?.columns ?? []).map((column) => [column.name, column]))
    const query = columnQuery.get(source.source_id) ?? ''
    const page = columnPages.get(source.source_id) ?? COLUMN_PAGE_SIZE
    const list = element('div', 'modeler-column-list')
    const filtered = source.columns.filter((name) => name.toLocaleLowerCase().includes(query.toLocaleLowerCase()))
    const usedColumns = new Set(relationships
      .filter((item) => item.source_id === source.source_id || item.target_id === source.source_id)
      .flatMap((item) => item.source_id === source.source_id ? item.source_columns : item.target_columns))
    for (const name of filtered.slice(0, page)) {
      const info = profileColumns.get(name)
      const port = button('', `modeler-column-port${usedColumns.has(name) ? ' modeler-column-port--linked' : ''}${info?.primary_key_candidate ? ' modeler-column-port--key' : ''}`, null, { ariaLabel: `Conectar columna ${name}` })
      port.dataset.sourceId = source.source_id
      port.dataset.columnName = name
      port.addEventListener('pointerdown', (event) => {
        event.stopPropagation()
        startPort = { sourceId: source.source_id, columnName: name }
      })
      const row = element('div', 'modeler-column-row')
      row.append(port, element('span', 'modeler-column-name', name), element('small', 'modeler-column-type', info?.suggested_type ?? '—'))
      if (info?.null_count) row.classList.add('modeler-column-row--nullable')
      if (info?.duplicate_values) row.classList.add('modeler-column-row--duplicates')
      list.append(row)
    }
    if (!filtered.length) list.append(element('small', 'modeler-note', 'No hay columnas que coincidan.'))
    if (filtered.length > page) list.append(button(`Mostrar ${Math.min(COLUMN_PAGE_SIZE, filtered.length - page)} más`, 'data-native-button data-native-button--outline modeler-more-columns', () => {
      columnPages.set(source.source_id, page + COLUMN_PAGE_SIZE)
      list.replaceWith(drawColumns(table, source, card))
    }))
    return list
  }

  function drawCard(table, index) {
    const source = sourceById.get(table.source_id)
    if (!source) return null
    const card = element('article', `modeler-table-card${selectedId === source.source_id ? ' modeler-table-card--selected' : ''}`)
    card.dataset.sourceId = source.source_id
    card.style.left = `${table.x}px`
    card.style.top = `${table.y}px`
    const header = element('header', 'modeler-table-header')
    header.append(element('span', 'modeler-table-icon', '▦'))
    const title = element('div', 'modeler-table-title')
    title.append(element('strong', '', source.logical_name), element('small', '', `${classifications.find(([value]) => value === table.classification)?.[1] ?? 'Sin clasificar'} · ${source.rows.toLocaleString('es-DO')} filas`))
    const collapse = button(table.expanded ? '−' : '+', 'modeler-icon-button', () => commit((next) => {
      const selected = next.tables.find((item) => item.source_id === source.source_id)
      selected.expanded = !selected.expanded
    }), { ariaLabel: table.expanded ? 'Minimizar tabla' : 'Expandir tabla' })
    header.append(title, collapse)
    header.addEventListener('pointerdown', (event) => {
      if (event.target.closest('button')) return
      event.preventDefault()
      const rect = canvas.getBoundingClientRect()
      dragging = {
        sourceId: source.source_id,
        startX: (event.clientX - rect.left + canvas.scrollLeft) / draft.viewport.zoom - table.x,
        startY: (event.clientY - rect.top + canvas.scrollTop) / draft.viewport.zoom - table.y,
        before: clone(draft),
      }
      header.setPointerCapture?.(event.pointerId)
    })
    card.append(header)
    if (table.expanded) {
      const search = document.createElement('input')
      search.type = 'search'
      search.className = 'modeler-column-search'
      search.placeholder = 'Buscar columnas…'
      search.value = columnQuery.get(source.source_id) ?? ''
      search.setAttribute('aria-label', `Buscar columnas en ${source.logical_name}`)
      const list = drawColumns(table, source, card)
      search.addEventListener('input', () => {
        columnQuery.set(source.source_id, search.value)
        columnPages.set(source.source_id, COLUMN_PAGE_SIZE)
        list.replaceWith(drawColumns(table, source, card))
      })
      card.append(search, list)
    }
    card.addEventListener('click', (event) => {
      if (event.target.closest('button,input')) return
      selectedId = source.source_id
      relationId = ''
      onSelectTable(source.source_id)
      drawProperties()
      for (const item of cards.querySelectorAll('.modeler-table-card')) item.classList.toggle('modeler-table-card--selected', item.dataset.sourceId === source.source_id)
    })
    return card
  }

  function drawEdges() {
    edges.replaceChildren()
    const byId = new Map(draft.tables.map((table) => [table.source_id, table]))
    for (const relation of relationships) {
      const sourceNode = byId.get(relation.source_id)
      const targetNode = byId.get(relation.target_id)
      if (!sourceNode || !targetNode) continue
      const sx = sourceNode.x + CARD_WIDTH / 2
      const sy = sourceNode.y + (sourceNode.expanded ? CARD_HEIGHT / 2 : 34)
      const tx = targetNode.x + CARD_WIDTH / 2
      const ty = targetNode.y + (targetNode.expanded ? CARD_HEIGHT / 2 : 34)
      const mx = (sx + tx) / 2
      const path = svg('path', {
        d: `M ${sx} ${sy} C ${mx} ${sy}, ${mx} ${ty}, ${tx} ${ty}`,
        class: `modeler-edge${relation.status !== 'confirmed' ? ' modeler-edge--pending' : ''}${relation.cardinality === 'N:N' ? ' modeler-edge--many' : ''}${relation.relationship_id === relationId ? ' modeler-edge--selected' : ''}`,
        tabindex: '0',
        role: 'button',
        'aria-label': `${relation.source_table} ${relation.cardinality} ${relation.target_table}, ${relation.status}`,
      })
      path.addEventListener('click', () => {
        relationId = relation.relationship_id
        selectedId = ''
        drawEdges()
        drawProperties()
      })
      path.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          relationId = relation.relationship_id
          selectedId = ''
          drawEdges()
          drawProperties()
        }
      })
      const [sourceLabel, targetLabel] = relationshipLabel(relation.cardinality)
      const sourceEnd = svg('text', { x: sx + (tx >= sx ? 13 : -13), y: sy - 8, class: 'modeler-edge-label' })
      const targetEnd = svg('text', { x: tx + (sx >= tx ? 13 : -13), y: ty - 8, class: 'modeler-edge-label' })
      sourceEnd.textContent = sourceLabel
      targetEnd.textContent = targetLabel
      edges.append(path, sourceEnd, targetEnd)
    }
  }

  function drawCanvas() {
    cards.replaceChildren()
    draft.tables.forEach((table, index) => {
      const card = drawCard(table, index)
      if (card) cards.append(card)
    })
    drawEdges()
    if (!draft.tables.length) {
      cards.append(feedback('info', 'Agrega una fuente desde el panel lateral para comenzar el modelo.'))
    }
  }

  function drawDiagnostics() {
    const panel = element('details', 'modeler-diagnostics')
    panel.open = true
    const summary = element('summary', '', diagnostics ? 'Diagnóstico del modelo' : 'Diagnóstico pendiente')
    panel.append(summary)
    if (!diagnostics) {
      panel.append(element('p', 'modeler-note', 'Ejecuta Validar modelo para recalcular claves, cobertura, ciclos y rutas de filtrado.'))
      return panel
    }
    const counts = diagnostics.counts ?? {}
    const metrics = element('div', 'modeler-diagnostic-metrics')
    for (const [label, value] of [
      ['Tablas', counts.tables], ['Relaciones', counts.relationships], ['Confirmadas', counts.confirmed_relationships],
      ['Pendientes', counts.pending_relationships], ['Inválidas', counts.invalid_relationships], ['Desconectadas', counts.disconnected_tables],
      ['Hechos sugeridos', counts.fact_tables], ['Dimensiones sugeridas', counts.dimension_tables],
      ['Bloqueantes', counts.error], ['Advertencias', counts.warning],
    ]) metrics.append(element('div', 'modeler-diagnostic-metric', `${label}: ${value ?? 0}`))
    panel.append(element('p', 'modeler-note', `Patrón sugerido: ${diagnostics.model_pattern?.replaceAll('_', ' ') ?? 'general'}. ${diagnostics.filtering_note ?? ''}`), metrics)
    const groups = [
      ['error', 'Errores bloqueantes'], ['warning', 'Advertencias'],
      ['recommendation', 'Recomendaciones'], ['success', 'Validaciones satisfactorias'],
    ]
    for (const [severity, label] of groups) {
      const findings = (diagnostics.findings ?? []).filter((item) => item.severity === severity)
      if (!findings.length) continue
      const group = element('div', `modeler-finding-group modeler-finding-group--${severity}`)
      group.append(element('strong', '', label))
      for (const finding of findings) group.append(element('p', '', finding.message))
      panel.append(group)
    }
    return panel
  }

  function draw() {
    drawSources()
    canvasWorldWidth = Math.max(WORLD_WIDTH, ...draft.tables.map((table) => table.x + CARD_WIDTH + 100))
    canvasWorldHeight = Math.max(WORLD_HEIGHT, ...draft.tables.map((table) => table.y + (table.expanded ? CARD_HEIGHT : 65) + 100))
    world.style.width = `${canvasWorldWidth}px`
    world.style.height = `${canvasWorldHeight}px`
    edges.setAttribute('viewBox', `0 0 ${canvasWorldWidth} ${canvasWorldHeight}`)
    edges.style.width = `${canvasWorldWidth}px`
    edges.style.height = `${canvasWorldHeight}px`
    cards.style.width = `${canvasWorldWidth}px`
    cards.style.height = `${canvasWorldHeight}px`
    drawCanvas()
    drawProperties()
    canvasPanel.replaceChildren()
    const canvasHeading = element('div', 'modeler-canvas-heading')
    canvasHeading.append(
      element('strong', '', 'Lienzo de relaciones'), zoomLabel,
      element('small', '', storageMode === 'persistent' ? 'Persistencia PostgreSQL' : 'Borrador temporal · guarda el proyecto para sobrevivir al reinicio'),
      controls,
    )
    canvas.replaceChildren(worldFrame)
    world.replaceChildren(edges, cards)
    worldFrame.replaceChildren(world)
    worldFrame.style.width = `${canvasWorldWidth * draft.viewport.zoom}px`
    worldFrame.style.height = `${canvasWorldHeight * draft.viewport.zoom}px`
    world.style.transform = `scale(${draft.viewport.zoom})`
    zoomLabel.textContent = `${Math.round(draft.viewport.zoom * 100)}%`
    canvasPanel.append(canvasHeading, canvas, drawDiagnostics())
    if (!restoredViewport) {
      restoredViewport = true
      requestAnimationFrame(() => {
        if (shell.isConnected) setCanvasMode(canvasView.mode ?? 'normal', false)
      })
    }
  }

  function togglePanel(panel, show) {
    if (fullscreen.open) {
      const visible = show ?? !panel.classList.contains('modeler-panel--open')
      leftPanel.classList.remove('modeler-panel--open')
      inspector.classList.remove('modeler-panel--open')
      panel.classList.toggle('modeler-panel--open', visible)
    } else {
      panel.hidden = show === undefined ? !panel.hidden : !show
    }
  }

  toolbar.append(
    button('Fuentes', 'data-native-button data-native-button--outline', () => togglePanel(leftPanel)),
    button('Propiedades', 'data-native-button data-native-button--outline', () => togglePanel(inspector)),
    button('Agregar tabla', 'data-native-button data-native-button--outline', () => {
      togglePanel(leftPanel, true)
      leftPanel.classList.add('modeler-source-panel--emphasis')
      leftPanel.querySelector('input[type="search"]')?.focus()
    }, { disabled: !sources.length }),
    button('Crear relación', 'data-native-button data-native-button--outline', () => openRelationDialog(), { disabled: sources.length < 2 || busy }),
    button('Editar relación', 'data-native-button data-native-button--outline', () => {
      const selected = relationships.find((item) => item.relationship_id === relationId)
      if (selected) openRelationDialog({
        sourceId: selected.source_id,
        sourceColumns: selected.source_columns,
        targetId: selected.target_id,
        targetColumns: selected.target_columns,
        cardinality: selected.cardinality,
        filterDirection: selected.filter_direction,
        editing: true,
      }, selected)
    }, { disabled: busy }),
    button('Eliminar relación', 'data-native-button data-native-button--danger', () => {
      const selected = relationships.find((item) => item.relationship_id === relationId)
      if (selected && window.confirm(`¿Eliminar la relación ${selected.source_table} → ${selected.target_table}?`)) onDeleteRelationship(selected.relationship_id)
    }, { disabled: busy }),
  )
  const layoutMode = selectInput('modeler-layout', [
    { value: 'grid', label: 'Distribución general' },
    { value: 'hierarchical', label: 'Jerárquica' },
    { value: 'components', label: 'Por componentes' },
    { value: 'star', label: 'Tipo estrella' },
  ], 'components')
  toolbar.append(field('Organización', layoutMode, 'modeler-layout-select'))
  toolbar.append(button('Organizar', 'data-native-button data-native-button--outline', () => commit((next) => {
    const arranged = arrangeModel(next, layoutMode.value, sources, relationships)
    next.tables = arranged.tables
    next.viewport = arranged.viewport
  }), { disabled: !draft.tables.length || busy }))
  toolbar.append(
    button('Validar modelo', 'data-native-button data-native-button--outline', onValidate, { disabled: !draft.tables.length || busy }),
    button('Ajustar', 'data-native-button data-native-button--outline', fitCanvas, { disabled: !draft.tables.length }),
    button('−', 'modeler-zoom-button', () => setZoom(Number(draft.viewport.zoom) - 0.1), { ariaLabel: 'Reducir zoom' }),
    button('+', 'modeler-zoom-button', () => setZoom(Number(draft.viewport.zoom) + 0.1), { ariaLabel: 'Aumentar zoom' }),
    button('Deshacer', 'data-native-button data-native-button--outline', undo),
    button('Rehacer', 'data-native-button data-native-button--outline', redo),
    status,
    button(busy ? 'Guardando…' : 'Guardar modelo', 'data-native-button', () => {
      if (canvasView.mode === 'minimized') {
        draft.viewport.x = canvasView.x ?? draft.viewport.x
        draft.viewport.y = canvasView.y ?? draft.viewport.y
      } else {
        draft.viewport.x = canvas.scrollLeft / draft.viewport.zoom
        draft.viewport.y = canvas.scrollTop / draft.viewport.zoom
      }
      onChange(clone(draft))
      onSave(clone(draft))
    }, { disabled: busy }),
  )
  canvas.addEventListener('wheel', (event) => {
    if (!event.ctrlKey && !event.metaKey) return
    event.preventDefault()
    setZoom(Number(draft.viewport.zoom) * (event.deltaY < 0 ? 1.1 : 0.9))
  }, { passive: false })
  canvas.addEventListener('pointermove', (event) => {
    if (!dragging) return
    const rect = canvas.getBoundingClientRect()
    const item = draft.tables.find((table) => table.source_id === dragging.sourceId)
    if (!item) return
    item.x = Math.max(0, Math.min(canvasWorldWidth - CARD_WIDTH, (event.clientX - rect.left + canvas.scrollLeft) / draft.viewport.zoom - dragging.startX))
    item.y = Math.max(0, Math.min(canvasWorldHeight - CARD_HEIGHT, (event.clientY - rect.top + canvas.scrollTop) / draft.viewport.zoom - dragging.startY))
    draft.auto_generated = false
    const card = cards.querySelector(`[data-source-id="${CSS.escape(item.source_id)}"]`)
    if (card) {
      card.style.left = `${item.x}px`
      card.style.top = `${item.y}px`
    }
    drawEdges()
  })
  canvas.addEventListener('pointerup', (event) => {
    if (startPort) {
      const releaseTarget = document.elementFromPoint(event.clientX, event.clientY)
      const target = releaseTarget?.closest('.modeler-column-port')
      if (target && target.dataset.sourceId !== startPort.sourceId) {
        openRelationDialog({
          sourceId: startPort.sourceId,
          targetId: target.dataset.sourceId,
          sourceColumn: startPort.columnName,
          targetColumn: target.dataset.columnName,
        })
      }
      startPort = null
    }
    if (!dragging) return
    undoStack.push(dragging.before)
    redoStack.length = 0
    dragging = null
    onChange(clone(draft))
    status.textContent = 'Cambios sin guardar'
    status.classList.add('modeler-save-state--dirty')
    drawEdges()
  })
  canvas.addEventListener('pointercancel', () => { dragging = null; startPort = null })

  draw()
  shell.append(toolbar, leftPanel, canvasPanel, inspector)
  container.append(shell, fullscreen)
  return container
}