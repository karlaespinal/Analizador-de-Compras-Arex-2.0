# AREX Dashboard Intelligence — Fase 7.2

## Alcance

Esta entrega agrega el consumo de modelos publicados al Dashboard existente. Conserva el análisis tradicional de archivos Excel/Datos Lineal y delega cálculos, semántica, relaciones, filtros, agregaciones, matrices, comparaciones y detalle a AREX Analytical Engine. No modifica las definiciones ni los datos del proyecto publicado.

## Aislamiento de pruebas locales

`backend/tests/local_preflight.py` verifica antes de autenticar o iniciar Chromium que:

- Supabase Auth sea `http://127.0.0.1:54321`.
- PostgreSQL sea un DSN dedicado en loopback `127.0.0.1:54322/postgres`.
- FastAPI de certificación sea `http://127.0.0.1:18011`.
- Chromium solo pueda alcanzar esos orígenes y los hosts estáticos `esm.sh`, `fonts.googleapis.com` y `fonts.gstatic.com`; todos los demás destinos se abortan.
- Service workers están deshabilitados y `/config.js` se reemplaza por configuración local antes de que la app solicite autenticación.

El harness registra esquema/host/puerto sanitizados; excluye usuario, contraseña, ruta y query. Si Chromium intenta usar un host no permitido, aborta la petición y termina la certificación con error. Las pruebas negativas están en `backend/tests/test_local_preflight.py`. El `.env` y `frontend/native/config.js` productivos no se editan.

## Arquitectura

1. `GET /api/v1/dashboard/models` lista solo modelos publicados o desactualizados dentro del ámbito autorizado, con filtros, paginación y estado de calidad.
2. El usuario elige un modelo y una versión explícita. El contexto incluye catálogo semántico, jerarquías, calendario, fuentes, revisiones y hash del snapshot; no incluye registros de las fuentes.
3. Las consultas y los detalles incluyen `expected_snapshot_sha256`. El backend verifica modelo, empresa, estado, versión y hash, y carga exclusivamente las fuentes de ese snapshot mediante `get_published_source`.
4. `dashboard_intelligence.execute_published_query` llama `analytics_engine.run_query` y usa el límite compartido `query_slot`; no implementa fórmulas alternativas en el Dashboard.
5. Drill-through vuelve a validar empresa/modelo/versión/hash y usa el motor existente. Los hechos compuestos se devuelven como componentes separados, sin crear joins de detalle artificiales.
6. Las configuraciones guardadas contienen consultas, filtros, orden y distribución; nunca copian resultados, DataFrames ni artefactos.

## API

- `GET /api/v1/dashboard/models?search=&category=&offset=&limit=`: catálogo publicado autorizado.
- `GET /api/v1/dashboard/models/{model_id}/versions`: versiones seleccionables; modelos archivados no admiten nuevos consumos.
- `GET /api/v1/dashboard/models/{model_id}/versions/{version}`: contexto metadata-only, hash, publicación, validación, fuentes y disponibilidad de versión posterior.
- `POST /api/v1/dashboard/models/{model_id}/versions/{version}/query`: consulta `AnalyticsQueryRequest` del motor existente y hash esperado.
- `POST /api/v1/dashboard/models/{model_id}/versions/{version}/drillthrough`: detalle paginado con medida, filtros y claves estables.
- `GET/POST /api/v1/dashboard/saved`, `GET/PUT/DELETE /api/v1/dashboard/saved/{dashboard_id}`: configuraciones versionadas, con revisión optimista.

La API requiere Bearer token. Si se presenta `X-AREX-Company`, el backend verifica membresía activa; PostgreSQL/RLS aplica una segunda capa. Un hash distinto devuelve `409`; identificadores no autorizados no revelan información de la empresa propietaria.

## Dashboard Builder y capacidades

La pestaña ofrece selector entre fuente tradicional y modelo publicado, selector de versiones, indicadores de versión/calidad/procedencia y constructor con hasta 12 visualizaciones. El catálogo no inventa medidas: solo muestra las medidas activas publicadas y el backend rechaza incompatibilidades semánticas.

Visualizaciones: KPI, tabla, barras horizontales, columnas, líneas, áreas, barras agrupadas/apiladas y matriz acotada. Los gráficos se representan con SVG/HTML nativo a partir de resultados paginados del backend. Los KPI muestran valores comparables y variaciones solo cuando el motor los devuelve; valores ausentes se muestran como no disponibles, nunca como cero. Las opciones de filtros compartidos se limitan a dimensiones del modelo y operadores tipados; el motor puede rechazar propagaciones incompatibles. El selector temporal usa las operaciones disponibles del catálogo/Engine y exige fecha de corte y modo de comparación.

Las jerarquías conservan claves estables para drill-down/up. Las filas agrupadas permiten abrir detalle autorizado; el detalle multihecho separa sus componentes. La visualización de los resultados y filtros permanece ligada a la versión inmutable elegida. Una versión posterior se anuncia, pero no sustituye la seleccionada.

## Persistencia y seguridad

La migración `supabase/migrations/20261221000200_dashboard_saved_definitions.sql` crea únicamente `arex_agent.dashboard_saved_definitions`, una tabla pequeña de definiciones, con FK compuesta a modelo/versión/ámbito/propietario, revisión, límite de 256 KiB e índices por ámbito/fecha y modelo/versión. Tiene RLS habilitada y políticas de lectura por empresa; crear solo como propietario, modificar/eliminar como propietario o administrador. La política impide nuevas configuraciones sobre modelos archivados. No almacena los resultados.

La migración se aplicó exclusivamente al PostgreSQL local aislado y autorizado `supabase_db_agent-lab-20261217` (`127.0.0.1:54322`) durante la certificación. No se ejecutó en producción y no se requiere ninguna migración remota.

## Compatibilidad y limitaciones

- El Dashboard tradicional conserva sus rutas `/summary`, `/analysis`, sus tabs existentes y el origen de Excel/Datos Lineal.
- Los indicadores comerciales, de compras, inventario y financieros dependen de medidas, granularidad, calendario, unidad y moneda definidos en el modelo; no se suministra una biblioteca alternativa ni recomendaciones de compra.
- Los filtros se aplican mediante el Engine y no se propagan a hechos incompatibles.
- La distribución inicial se guarda como una cuadrícula de 12 columnas, pero todavía no hay drag-and-drop para rediseñar libremente el layout.
- No se implementa una selección gráfica que filtre automáticamente otras visualizaciones, diseñador general de dashboards, gráficos combinados/donut, exportación de detalle ni llamadas desde AREX IA. Los contratos IA se mantienen como metadatos/modelo-version y consultas autorizadas; no se implementa Fase 7.5.
- Las pruebas unitarias no certifican el comportamiento en una cuenta empresarial real ni la coordinación distribuida; los límites de consulta/caché son por proceso.

## Verificación ejecutada

- E2E autenticado con Supabase/PostgreSQL local: publicación y consumo de siete fuentes originales más un dataset ETL derivado, seis relaciones, dos versiones inmutables, y consulta KPI/agrupada/detalle mediante el Dashboard.
- Valores independientes confirmados desde CSV: ventas totales `63.25`; por familia, `Filtración=51.25` y `Encendido=12.00`. El modelo se guardó y su revisión optimista rechazó una escritura obsoleta; un hash de snapshot manipulado recibió `409`.
- Chromium autenticado verificó el modo publicado y el flujo previo de Datos Lineal antes y después de reiniciar únicamente Uvicorn en `127.0.0.1:18011`. El acceso al análisis y al dashboard guardado desde la segunda empresa fue rechazado.
- RLS local verificada en la tabla de dashboards: habilitada, cuatro políticas; al finalizar había cero dashboards guardados, usuarios Auth temporales, logins PostgreSQL temporales y proyecto sintético. Se conservaron las dos empresas locales.
- Preflight registró únicamente `127.0.0.1:18011`, `127.0.0.1:54321`, `127.0.0.1:54322` y los recursos estáticos permitidos; solicitudes externas de Auth bloqueadas: `0`. No se modificaron `.env` o `config.js` productivos. `18011` quedó cerrado; `8010` y `8011` siguieron abiertos.
- Latencias de API de una ejecución sintética pequeña (sin concurrencia): KPI en frío y dos repeticiones `93.74/110.94/103.69 ms`; agrupación `118.80 ms`; drill-through `92.54 ms`. Son tiempos de extremo a extremo local observados, no un benchmark de capacidad productiva ni una medición de memoria.
- Regresión: backend `384 passed, 3 skipped, 7 warnings`; Node `46/46`; `git diff --check` sin errores de whitespace. Las tres omisiones son pruebas de integración opt-in de pytest; el E2E PostgreSQL/Auth autenticado se ejecutó por separado mediante el harness.

Las siete advertencias de backend son las existentes: deprecación Starlette/httpx, `SettingWithCopyWarning` en Datos Lineal y deprecaciones NumPy de `timedelta` en En Vivo; no corresponden a esta integración.

## Reproducción local

Pruebas offline dirigidas:

```powershell
py -3 -m pytest backend\tests\test_local_preflight.py backend\tests\test_dashboard_intelligence.py backend\tests\test_dashboard.py -q
node --test frontend\native\tests\dashboard-intelligence.test.mjs
```

La certificación integrada de PostgreSQL/Auth/Chromium requiere autorización explícita para la migración local, los credenciales temporales y el ciclo del proceso dedicado:

```powershell
py -3 backend\tests\model_registry_local_certification.py
```

El harness comprueba el E2E del Model Registry y Datos Lineal además del Dashboard, valida cifras contra CSV sintético y limpia solo la identidad, membresía, login, proyecto, publicaciones, artefactos y configuraciones creadas para la prueba. El preflight falla cerrado si los destinos no son loopback; no reutilices una configuración local con credenciales productivas.