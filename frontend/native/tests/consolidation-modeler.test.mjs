import assert from 'node:assert/strict'
import test from 'node:test'

import { arrangeModel } from '../js/modules/consolidation-modeler.js'

const makeModel = (count) => ({
  tables: Array.from({ length: count }, (_, index) => ({
    source_id: `table-${index}`,
    x: index * 10,
    y: index * 10,
    expanded: true,
    classification: 'unclassified',
  })),
  viewport: { x: 50, y: 30, zoom: 0.8 },
})

test('auto layouts preserve node data and assign collision-free coordinates', () => {
  const original = makeModel(6)
  const sources = original.tables.map((table) => ({ source_id: table.source_id }))
  const relationships = [
    { source_id: 'table-0', target_id: 'table-1', status: 'confirmed' },
    { source_id: 'table-0', target_id: 'table-2', status: 'confirmed' },
    { source_id: 'table-3', target_id: 'table-4', status: 'proposed' },
  ]

  for (const mode of ['grid', 'components', 'hierarchical', 'star']) {
    const arranged = arrangeModel(original, mode, sources, relationships)
    assert.equal(arranged.tables.length, original.tables.length)
    assert.deepEqual(original.viewport, { x: 50, y: 30, zoom: 0.8 })
    assert.deepEqual(original.tables.map(({ x, y }) => [x, y]), Array.from({ length: 6 }, (_, index) => [index * 10, index * 10]))
    for (let left = 0; left < arranged.tables.length; left += 1) {
      for (let right = left + 1; right < arranged.tables.length; right += 1) {
        const a = arranged.tables[left]
        const b = arranged.tables[right]
        const overlaps = a.x < b.x + 270 && a.x + 270 > b.x && a.y < b.y + 510 && a.y + 510 > b.y
        assert.equal(overlaps, false, `${mode} layout overlaps ${a.source_id} and ${b.source_id}`)
      }
    }
    assert.ok(arranged.tables.every(({ x, y }) => x >= 0 && y >= 0))
  }
})

test('component and star layouts use only confirmed relationships', () => {
  const model = makeModel(3)
  const arranged = arrangeModel(model, 'star', [], [
    { source_id: 'table-1', target_id: 'table-0', status: 'confirmed' },
    { source_id: 'table-1', target_id: 'table-2', status: 'confirmed' },
    { source_id: 'table-0', target_id: 'table-2', status: 'proposed' },
  ])
  const center = arranged.tables.find(({ x, y }) => x === 100 && y === 100)
  assert.equal(center?.source_id, 'table-1')
})