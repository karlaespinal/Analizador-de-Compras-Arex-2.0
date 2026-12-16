export function element(tagName, className = '', text = '') {
  const node = document.createElement(tagName)
  if (className) node.className = className
  if (text !== undefined && text !== null) node.textContent = String(text)
  return node
}

export function button(text, className, onClick, { disabled = false, type = 'button', ariaLabel } = {}) {
  const node = element('button', className, text)
  node.type = type
  node.disabled = disabled
  if (ariaLabel) node.setAttribute('aria-label', ariaLabel)
  if (onClick) node.addEventListener('click', onClick)
  return node
}

export function field(labelText, control, className = 'native-field') {
  const wrapper = element('label', className)
  wrapper.append(element('span', '', labelText), control)
  return wrapper
}

export function textInput({ name, value = '', type = 'text', placeholder = '', required = false, min, max, maxLength, autocomplete }) {
  const input = document.createElement('input')
  input.name = name
  input.type = type
  input.value = value
  input.placeholder = placeholder
  input.required = required
  if (min !== undefined) input.min = String(min)
  if (max !== undefined) input.max = String(max)
  if (maxLength !== undefined) input.maxLength = maxLength
  if (autocomplete) input.autocomplete = autocomplete
  return input
}

export function selectInput(name, values, selected, { placeholder } = {}) {
  const select = document.createElement('select')
  select.name = name
  if (placeholder) {
    const option = element('option', '', placeholder)
    option.value = ''
    option.disabled = true
    select.append(option)
  }
  for (const item of values) {
    const option = element('option', '', typeof item === 'string' ? item : item.label)
    option.value = typeof item === 'string' ? item : item.value
    select.append(option)
  }
  select.value = selected ?? ''
  return select
}

export function formatValue(value) {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'object') {
    try { return JSON.stringify(value) ?? String(value) } catch { return String(value) }
  }
  return String(value)
}

export function dataTable(columns, records, { className = 'native-data-table', wrapperClassName = 'native-table-wrap', emptyText = 'No hay registros para mostrar.', onRowClick } = {}) {
  const wrapper = element('div', wrapperClassName)
  const table = element('table', className)
  const head = document.createElement('thead')
  const headerRow = document.createElement('tr')
  for (const column of columns) {
    const cell = element('th', '', column)
    cell.scope = 'col'
    headerRow.append(cell)
  }
  head.append(headerRow)
  const body = document.createElement('tbody')
  if (!records.length) {
    const row = document.createElement('tr')
    const cell = element('td', 'native-table-empty', emptyText)
    cell.colSpan = Math.max(columns.length, 1)
    row.append(cell)
    body.append(row)
  } else {
    for (const record of records) {
      const row = document.createElement('tr')
      if (onRowClick) {
        row.classList.add('native-data-table-row--interactive')
        row.tabIndex = 0
        row.addEventListener('click', () => onRowClick(record))
        row.addEventListener('keydown', (event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            onRowClick(record)
          }
        })
      }
      for (const column of columns) {
        const value = formatValue(record[column])
        const cell = element('td', '', value)
        cell.title = value
        row.append(cell)
      }
      body.append(row)
    }
  }
  table.append(head, body)
  wrapper.append(table)
  return wrapper
}

export function feedback(kind, message) {
  const node = element('div', `native-feedback native-feedback--${kind}`, message)
  node.setAttribute('role', kind === 'error' ? 'alert' : 'status')
  return node
}
