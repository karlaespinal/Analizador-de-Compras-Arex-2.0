import assert from 'node:assert/strict'
import test from 'node:test'

import { protectedRoutes, publicRoutes } from '../js/core/route-access.js'

test('Consolidación de Datos es una ruta protegida disponible tras autenticación', () => {
  assert.equal(protectedRoutes.has('consolidacion-datos'), true)
  assert.equal(publicRoutes.has('consolidacion-datos'), false)
})

test('las rutas de administración y el dashboard conservan el guard protegido', () => {
  for (const route of ['dashboard', 'usuarios', 'consolidacion-datos']) {
    assert.equal(protectedRoutes.has(route), true, `${route} debe requerir una sesión autenticada`)
  }
  assert.equal(publicRoutes.has('login'), true)
})