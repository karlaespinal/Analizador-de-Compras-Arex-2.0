import test from 'node:test'
import assert from 'node:assert/strict'
import { diagnosis } from '../js/modules/procurement.js'

test('El diagnóstico distingue cero, dato ausente y período incompleto', () => {
  const text = diagnosis({ model: { planning_diagnostics: {
    rows_with_zero_sales_history: 0, rows_without_sales_history: 2, missing_periods: 5,
    periods: { M2: '2026-01', M1: '2026-02' }, rows_without_stock: null,
  } }, warnings: ['Período incompleto'] })
  assert.match(text, /Sin ventas · 0/)
  assert.match(text, /Sin histórico · 2/)
  assert.match(text, /Períodos sin información · 5/)
  assert.match(text, /M2 → 2026-01\nM1 → 2026-02/)
  assert.match(text, /Período incompleto/)
  assert.doesNotMatch(text, /Sin inventario/)
})
