import { button, element } from '../core/dom.js'

const palette = ['#788aff', '#37c6b3', '#fa7086', '#f5b357', '#ae8bff', '#53b7ef', '#e980bb']
const stockColors = new Map([['Óptimo', '#38c9b0'], ['Bajo mínimo', '#ffb653'], ['Rotura', '#ff637d'], ['Sobrestock', '#818cf8']])
const tau = 2 * Math.PI
const clamp = (value, min, max) => Math.min(max, Math.max(min, value))
const percent = new Intl.NumberFormat('es-ES', { style: 'percent', maximumFractionDigits: 1 })
const numbers = new Intl.NumberFormat('es-ES', { maximumFractionDigits: 2, useGrouping: 'always' })
export const formatNumber = value => Number.isFinite(Number(value)) ? numbers.format(value) : '—'

export function svgNode(tag, attrs = {}) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag)
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, String(value))
  return node
}

function shape(parent, tag, attrs, hint) {
  const node = svgNode(tag, attrs)
  if (hint) {
    const title = svgNode('title')
    title.textContent = hint
    node.append(title)
  }
  parent.append(node)
  return node
}

function rowFor(point) {
  const row = element('div', 'dash-point')
  row.style.setProperty('--series', point.color)
  row.title = point.hint
  const amount = element('span', 'dash-amount')
  amount.append(element('strong', '', point.amount), element('small', '', point.share))
  row.append(element('span', 'dash-key', point.label), amount)
  return row
}

// Orthographic projection of an annulus. Only the near outer wall and far inner wall are visible.
function ring(host, points, total) {
  const svg = svgNode('svg', { viewBox: '-128 -112 256 224', class: 'dash-ring', 'aria-hidden': true })
  const walls = shape(svg, 'g', {})
  const faces = shape(svg, 'g', {})
  const legend = element('div', 'dash-legend')
  const text = formatNumber(total)
  const center = shape(svg, 'text', { 'text-anchor': 'middle', y: 3, 'font-size': Math.min(22, 157 / text.length) })
  center.textContent = text
  shape(svg, 'text', { 'text-anchor': 'middle', y: 17, class: 'dash-total-label' }).textContent = 'TOTAL'
  host.append(svg, legend)
  let angle = 0
  const sectors = points.map(point => {
    const start = angle
    angle += total ? tau * point.value / total : 0
    const row = rowFor(point)
    const track = element('div', 'dash-track')
    track.style.setProperty('--share', (total ? 100 * point.value / total : 0) + '%')
    row.append(track)
    legend.append(row)
    const wall = shape(walls, 'path', { fill: point.color }, point.hint)
    const face = shape(faces, 'path', { fill: point.color }, point.hint)
    for (const node of [row, wall, face]) {
      const highlight = on => {
        row.classList.toggle('is-highlighted', on)
        face.classList.toggle('is-highlighted', on)
      }
      node.addEventListener('pointerenter', () => highlight(true))
      node.addEventListener('pointerleave', () => highlight(false))
    }
    return { start, end: angle, face, wall }
  })
  if (!total) shape(faces, 'circle', { r: 84, fill: 'none', stroke: 'var(--line)', 'stroke-width': 44 })
  return (yaw, tilt) => {
    const scale = Math.cos(tilt)
    const depth = 32 * Math.sin(tilt)
    center.setAttribute('y', 3 - Math.max(0, depth - 20))
    const xy = (r, a, z = 0) => [r * Math.cos(a), r * Math.sin(a) * scale + z - depth / 2]
    const arc = (r, a, b, z = 0) => {
      // Two arcs also cover a full circle when a category represents 100%.
      const cmd = 'A' + r + ' ' + r * scale + ' 0 0 ' + (b > a ? 1 : 0) + ' '
      return cmd + xy(r, (a + b) / 2, z) + cmd + xy(r, b, z)
    }
    for (const { start, end, face, wall } of sectors) {
      if (start === end) continue
      const a = start + yaw - Math.PI / 2
      const b = end + yaw - Math.PI / 2
      face.setAttribute('d', 'M' + xy(108, a) + arc(108, a, b) + 'L' + xy(63, b) + arc(63, b, a) + 'Z')
      let sides = ''
      for (let half = Math.floor(a / Math.PI); half * Math.PI < b && depth; half++) {
        const lo = Math.max(a, half * Math.PI)
        const hi = Math.min(b, (half + 1) * Math.PI)
        const radius = half % 2 === 0 ? 108 : 63
        sides += 'M' + xy(radius, lo) + arc(radius, lo, hi) + 'L' + xy(radius, hi, depth) + arc(radius, hi, lo, depth) + 'Z'
      }
      wall.setAttribute('d', sides)
    }
  }
}

// Project the front plane and the depth axis separately so labels stay horizontal.
function project(yaw, tilt, width, height, depth) {
  const a = yaw * .48
  const b = tilt * .54
  const sx = Math.cos(a)
  const sy = Math.cos(b)
  // Tilt before yaw: equal values keep the same screen height at any angle.
  const shear = Math.sin(a) * Math.sin(b)
  const dx = depth * Math.sin(a) * sy
  const dy = -depth * Math.sin(b)
  const fit = Math.min(1, width / (width * sx + height * Math.abs(shear)))
  const transform = 'translate(' + width/2 + ' ' + height/2 + ') matrix(' +
    [sx * fit, 0, shear * fit, sy, 0, 0].join(' ') + ') translate(' + -width/2 + ' ' + -height/2 + ')'
  return { transform, dx: (dx - shear * dy / sy) / sx, dy: dy / sy }
}

function bars(host, points) {
  const min = Math.min(0, ...points.map(p => p.value))
  const max = Math.max(0, ...points.map(p => p.value))
  const factor = 180 / (max - min || 1)
  const zero = 10 - min * factor
  const blocks = points.map(point => {
    const row = rowFor(point)
    const viewport = svgNode('svg', { viewBox: '0 0 200 26', preserveAspectRatio: 'none', 'aria-hidden': true })
    const svg = shape(viewport, 'g', {})
    row.insertBefore(viewport, row.lastChild)
    host.append(row)
    shape(svg, 'rect', { x: 10, y: 10, width: 180, height: 12, fill: 'var(--line)', rx: 2 })
    const end = zero + point.value * factor
    const left = Math.min(zero, end)
    const right = Math.max(zero, end)
    const top = shape(svg, 'path', { fill: point.color, class: 'dash-lit' })
    const side = shape(svg, 'path', { fill: point.color, class: 'dash-shadow' })
    shape(svg, 'rect', { x: left, y: 10, width: right - left, height: 12, fill: point.color })
    if (min < 0) shape(svg, 'path', { d: 'M' + zero + ' 2v23', stroke: 'var(--muted)' })
    return { svg, top, side, left, right }
  })
  return (yaw, tilt) => {
    const { transform, dx, dy } = project(yaw, tilt, 200, 26, 16)
    for (const { svg, top, side, left, right } of blocks) {
      svg.setAttribute('transform', transform)
      if (left === right) continue
      const edge = dx > 0 ? right : left
      top.setAttribute('d', 'M' + left + ' 10H' + right + 'l' + dx + ' ' + dy + 'h' + (left - right) + 'Z')
      side.setAttribute('d', 'M' + edge + ' 10v12l' + dx + ' ' + dy + 'v-12Z')
    }
  }
}

function trend(host, points) {
  const viewport = svgNode('svg', { viewBox: '0 0 600 230', preserveAspectRatio: 'none', 'aria-hidden': true })
  const svg = shape(viewport, 'g', {})
  const min = Math.min(0, ...points.map(p => p.value))
  const max = Math.max(0, ...points.map(p => p.value))
  const y = value => 214 - (value - min) * 178 / (max - min || 1)
  const coords = points.map((p, i) => [points.length === 1 ? 300 : 34 + i * 532 / (points.length - 1), y(p.value)])
  const path = 'M' + coords.join('L')
  const grid = shape(svg, 'g', {})
  for (let k = 0; k <= 4; k++) shape(grid, 'path', { d: 'M34 ' + (36 + 44.5 * k) + 'h532', class: 'dashboard-native-gridline' })
  const back = shape(svg, 'path', { d: path, fill: 'none', stroke: 'var(--accent)', opacity: .6 })
  shape(svg, 'path', { d: path + 'V' + y(0) + 'H' + coords[0][0] + 'Z', fill: 'var(--accent)', opacity: .12 })
  const ribbon = shape(svg, 'path', { fill: 'var(--accent)', opacity: .48 })
  shape(svg, 'path', { d: path, class: 'dashboard-native-line' })
  const summary = element('div', 'dash-readout')
  function describe(point) {
    summary.replaceChildren(element('span', '', point.label), element('strong', '', point.amount))
  }
  describe(points.at(-1))
  coords.forEach(([cx, cy], i) => {
    const node = shape(svg, 'circle', { cx, cy, r: points.length > 75 ? 2 : 5, class: 'dashboard-native-line-point' }, points[i].hint)
    node.addEventListener('pointerenter', () => describe(points[i]))
  })
  svg.addEventListener('pointerleave', () => describe(points.at(-1)))
  const labels = element('div', 'dashboard-native-line-labels')
  labels.append(element('span', '', points[0].label), element('span', '', points.length > 1 ? points.at(-1).label : ''))
  host.append(viewport, labels, summary)
  const reversed = coords.slice().reverse()
  return (yaw, tilt) => {
    const { transform, dx, dy } = project(yaw, tilt, 600, 230, 49)
    svg.setAttribute('transform', transform)
    for (const node of [grid, back]) node.setAttribute('transform', 'translate(' + dx + ' ' + dy + ')')
    ribbon.setAttribute('d', path + 'L' + reversed.map(([x, y]) => [x + dx, y + dy]).join('L') + 'Z')
  }
}

export function mountChart(card, heading, chart, title) {
  const donut = chart.type === 'donut'
  const line = chart.type === 'line'
  const data = chart.data ?? []
  if (!data.length) return
  const points = data.map((item, i) => {
    const label = chart.type === 'grouped-bar' ? item.series + ' · ' + item.label : item.label
    const value = Number.isFinite(Number(item.value)) ? Number(item.value) : 0
    const color = stockColors.get(label) ?? palette[i % palette.length]
    return { label, value: donut ? Math.max(0, value) : value, color, amount: formatNumber(item.value) }
  })
  const total = points.reduce((sum, point) => sum + Math.abs(point.value), 0)
  for (const point of points) {
    point.share = percent.format(total ? Math.abs(point.value) / total : 0)
    point.hint = point.label + ' · ' + point.amount + ' · ' + point.share + ' del total mostrado'
  }
  const host = element('div', 'dash-plot ' + (donut ? 'dash-donut' : line ? 'dash-trend' : 'dash-bars'))
  host.setAttribute('role', 'group')
  host.setAttribute('aria-label', title + '. Usa las flechas para girar y la tecla Inicio para restablecer.')
  host.tabIndex = 0
  const draw = donut ? ring(host, points, total) : line ? trend(host, points) : bars(host, points)
  if (line) {
    const details = element('details', 'dash-series')
    details.append(element('summary', '', 'Ver valores'))
    details.addEventListener('toggle', () => {
      if (details.open && details.childElementCount === 1) {
        for (const point of points) details.append(element('div', '', point.hint))
      }
    })
    host.append(details)
  }
  const initial = { yaw: donut ? .18 : .65, tilt: .69 }
  let view = { ...initial }
  let spatial = true
  let drag = null
  let frame = 0
  const actions = element('div', 'dash-tools')
  actions.setAttribute('role', 'group')
  actions.setAttribute('aria-label', 'Vista de ' + title)
  const reset = button('↺', 'dash-reset', () => update(initial), { ariaLabel: 'Restablecer vista de ' + title })
  reset.title = 'Restablecer vista'
  const modes = element('div', 'dash-modes')
  const flat = button('2D', '', () => setMode(false))
  const volume = button('3D', '', () => setMode(true))
  modes.append(flat, volume)
  actions.append(modes, reset, heading.lastElementChild)
  heading.append(actions)
  const help = element('span', 'dash-hint', 'Arrastra para girar')
  heading.firstElementChild.append(help)
  card.append(host)
  function update(next) {
    view = {
      yaw: donut ? next.yaw % tau : clamp(next.yaw, -1.2, 1.2),
      tilt: clamp(next.tilt, 0, 1.02),
    }
    if (!frame) frame = requestAnimationFrame(() => {
      frame = 0
      draw(spatial ? view.yaw : 0, spatial ? view.tilt : 0)
    })
  }
  function setMode(enabled) {
    spatial = enabled
    flat.setAttribute('aria-pressed', String(!enabled))
    volume.setAttribute('aria-pressed', String(enabled))
    reset.disabled = !enabled
    help.hidden = !enabled
    host.classList.toggle('is-spatial', enabled)
    draw(enabled ? view.yaw : 0, enabled ? view.tilt : 0)
  }
  host.addEventListener('pointerdown', event => {
    if (!spatial || !event.isPrimary || event.button !== 0 || !event.target.closest('svg')) return
    host.setPointerCapture(event.pointerId)
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, ...view }
    host.classList.add('is-dragging')
  })
  host.addEventListener('pointermove', event => {
    if (drag?.id !== event.pointerId) return
    update({ yaw: drag.yaw + (event.clientX - drag.x) / 105, tilt: drag.tilt + (event.clientY - drag.y) / 150 })
  })
  host.addEventListener('lostpointercapture', () => {
    drag = null
    host.classList.remove('is-dragging')
  })
  host.addEventListener('keydown', event => {
    if (!spatial || event.target !== host) return
    const next = { ...view }
    if (event.key === 'ArrowLeft') next.yaw -= .18
    else if (event.key === 'ArrowRight') next.yaw += .18
    else if (event.key === 'ArrowUp') next.tilt -= .1
    else if (event.key === 'ArrowDown') next.tilt += .1
    else if (event.key !== 'Home') return
    event.preventDefault()
    update(event.key === 'Home' ? initial : next)
  })
  setMode(true)
}
