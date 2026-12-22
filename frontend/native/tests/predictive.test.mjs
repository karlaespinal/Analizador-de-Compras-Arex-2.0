import test from 'node:test'
import assert from 'node:assert/strict'
import { matrix } from '../js/modules/predictive.js'

test('Matriz separa observaciones, ausencias y estimaciones por período', () => {
  const output = matrix([
    {key:'001',labels:['2026-01','2026-02'],values:[null,0],periods:[{period:'2026-03',units:4}]},
    {key:'002',labels:['2026-02'],values:[3]},
  ])
  assert.deepEqual(output.columns,['Serie','2026-01','2026-02','Estimado 2026-03'])
  assert.equal(output.rows[0].Serie,'001')
  assert.equal(output.rows[0]['2026-01'],'—')
  assert.equal(output.rows[0]['2026-02'],'0')
  assert.equal(output.rows[0]['Estimado 2026-03'],'4')
  assert.equal(output.rows[1]['Estimado 2026-03'],undefined)
})
