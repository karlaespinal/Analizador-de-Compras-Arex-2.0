# AREX IA · F5: publicación asistida de Dashboard

**Corte de auditoría local · 27 de diciembre de 2026**

[Auditoría arquitectónica central](AREX_AUDITORIA_AUTOMATIZACION_IA.md) · [F0–F1](AREX_AUTONOMOUS_F0_F1_DESARROLLO.md) · [F2](AREX_AUTONOMOUS_F2_DESARROLLO.md) · [F3](AREX_AUTONOMOUS_F3_DESARROLLO.md) · [F4](AREX_AUTONOMOUS_F4_DESARROLLO.md)

## Alcance implementado en el árbol local

F5 agrega una publicación controlada a la ejecución recuperable de indicadores de ventas de F4. Reutiliza el análisis conciliado de F3, el catálogo y motor semánticos, el registro de modelos y el constructor/servicio de Dashboard. No implementa un motor analítico paralelo.

El alcance es deliberadamente más pequeño que la petición integral:

- Usa el informe de ventas ya terminado; no elige fuentes, no transforma los libros de origen y no vuelve a inferir relaciones.
- Materializa una tabla agregada de familia y artículo, con ventas y líneas y, si existe costo conciliado, costo, beneficio y margen.
- Propone cuatro visualizaciones cerradas: indicadores, ventas por familia, participación de familias en la selección y participación de artículos dentro de su familia.
- Recalcula cada consulta con el motor publicado y compara grupos, totales, unidades y participaciones contra el informe original antes de guardar el tablero.
- Publica el modelo agregado y guarda un Dashboard nuevo solo después de dos consentimientos explícitos: audiencia/modelo y tablero. Un fallo entre esos efectos se recupera mediante un recibo, no por una repetición ciega.
- No copia registros de clientes ni tablas completas del proyecto al modelo generado.

## Arquitectura y contratos

```text
Ejecución F4 completada
  → revalidar actor, ámbito, permisos, revisión y huella
  → proyectar agregados autorizados de ventas
  → generar catálogo y definición de Dashboard cerrados
  → ejecutar y conciliar cada widget
  → solicitar consentimiento para audiencia y publicación
  → publicar versión agregada en Model Registry
  → volver a consultar y conciliar contra la versión publicada
  → guardar una definición nueva y abrirla en Dashboard
```

| Componente | Responsabilidad |
|---|---|
| `backend/services/arex_agent/run_dashboards.py` | Proyección agregada, catálogo acotado, validación de consultas, conciliación, recibo idempotente y publicación por los servicios existentes. |
| `backend/api/routes/arex_runs.py` | `POST /api/v1/arex/project-runs/{id}/dashboard-preview` prepara el plan; `POST /api/v1/arex/project-runs/{id}/dashboard` consume la aprobación. Ambas rutas usan identidad autenticada y ámbito activo. |
| `backend/schemas/arex.py` | `DashboardApproval` rechaza campos adicionales y exige la huella del plan, decisión, versión, audiencia y aprobación de ambas acciones. |
| `backend/services/model_registry.py`, `dashboard_intelligence.py` | Persisten el snapshot agregado y la definición, y ejecutan las consultas contra la versión inmutable. |
| `frontend/native/js/modules/consolidation-publication.js` y `consolidation-runs.js` | Presentan widgets/audiencia, requieren ambas casillas y abren el Dashboard guardado. |
| `backend/tests/arex_f5_local.sql` | Esquema de recibos solo para el laboratorio local; no es una migración de Supabase. |

Las decisiones son por ejecución y por plan: el servicio vuelve a comprobar revisión, hash, permisos y audiencia al publicar. La confirmación del navegador no otorga permisos por sí misma. El constructor normal conserva filtros y visualizaciones, pero cualquier cambio a una consulta debe ejecutarse de nuevo contra el snapshot publicado.

## Estado de disponibilidad y verificación

F5 está desactivado por defecto. El servicio exige `AREX_F4_LOCAL=1` y `AREX_F5_LOCAL=1`; F4, a su vez, solo acepta una conexión explícita a PostgreSQL en loopback. Las banderas no hacen que esta función esté desplegada ni aprobada para producción. No se creó ni aplicó una migración remota.

Verificación realizada en este corte:

| Comprobación | Resultado | Qué demuestra y qué no demuestra |
|---|---|---|
| `py -B -m pytest -p no:cacheprovider -q backend/tests/test_arex_run_dashboards.py` | **9 aprobadas**, 1 advertencia de obsolescencia de `Starlette TestClient`. | Prueba contratos, composición, conciliación de widgets, ausencia de datos ajenos a la proyección, límites y ruta deshabilitada. No prueba PostgreSQL/RLS ni publicación persistida. |
| Laboratorio local F4–F5 (`py -B -m backend.tests.privacy_local_lab --f5`) | **Aprobado** en entorno efímero. | Verifica permisos/RLS, persistencia y recuperación, publicación y recorrido de navegador en el laboratorio descrito. No certifica servicios desplegados ni un proveedor generativo real. |

Para repetir el laboratorio cuando cambie el código F4–F5, ejecutarlo desde `analizador_compra`:

```powershell
py -B -m backend.tests.privacy_local_lab --f5
```

El laboratorio F5 está diseñado para usar PostgreSQL y Auth efímeros enlazados a loopback, y retirar sus contenedores al terminar. No debe apuntarse a Supabase ni a una base de producción.

## Brechas que siguen abiertas

- El análisis conversacional dispone de una primera ruta semántica abierta de solo lectura (véase [F6](AREX_AUTONOMOUS_F6_DESARROLLO.md)); F5 conserva su alcance específico de ventas agregadas y no consume todavía el plan semántico conversacional.
- La publicación automática cubre ventas agregadas, no clientes, vendedores, inventario, compras, proveedores, presupuestos ni modelos de varios hechos.
- El control actual de Consolidación se llama **Analizar con AREX**; no ofrece todavía los tres modos asistido/automático/avanzado solicitados.
- No están implementadas la actualización conversacional gobernada de un Dashboard, las exportaciones del tablero generado ni el ciclo integral de ejecución para transformaciones y relaciones.
- La persistencia/RLS F4–F5 sigue siendo de laboratorio. No se verificaron RLS desplegada, identidad/membresía reales de Supabase, comportamiento multi-réplica, carga límite o retención.
- La clave personal y el consentimiento de privacidad deben seguir gobernando cualquier interpretación generativa; este flujo local de publicación no autoriza enviar libros o filas al proveedor.

## Siguiente incremento recomendado

1. Repetir el laboratorio local F4/F5 después de cambios a ese alcance y mantener cerrado el gate para producción.
2. Extender F6 con historial invalidado por revisión, modos de automatización y plan compartido entre chat, voz y panel.
3. Conectar resultados semánticos conciliados con el borrador de Dashboard, sin publicación automática ni SQL/código arbitrario.
4. Incorporar transformaciones reversibles, automatización segura y nuevas áreas de negocio una por una, con contratos empresariales y referencia de aceptación independiente. Mantener publicación y cambios persistentes detrás de autorización.
5. Evaluar retención, privacidad, límites de memoria, concurrencia, cancelación y recuperación en desarrollo. No habilitar producción, crear migraciones remotas ni declarar certificada una fase a partir de pruebas simuladas.
