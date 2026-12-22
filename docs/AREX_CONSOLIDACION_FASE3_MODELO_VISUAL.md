# AREX Consolidación — Fase 3: Modelador visual

## Alcance implementado

La pestaña nativa **Modelador de Datos** trabaja sobre las fuentes y relaciones ya incorporadas al proyecto; no copia DataFrames ni reemplaza el motor de relaciones de Fase 2. El lienzo SVG/HTML permite incorporar u ocultar tablas, moverlas, plegarlas, navegar columnas con renderizado por páginas, zoom y ajuste a pantalla, cuatro distribuciones, selección de relaciones, configuración de cardinalidad y claves compuestas, clasificación dimensional, diagnóstico y edición/revalidación de relaciones.

El diálogo visual deja las relaciones nuevas como propuestas y usa las validaciones existentes. N:N se muestra como problemática y no es ejecutable en esta fase. El filtrado `single`/`both`/`none` es una declaración guardada, no propagación analítica; el backend limita `both` a 1:1. Las sugerencias dimensionales y de patrón son deterministas, explicables y requieren que el usuario aplique la clasificación.

## Arquitectura y persistencia

- `frontend/native/js/modules/consolidation-modeler.js`: lienzo, tarjetas, SVG, interacciones, diálogo, organización, propiedades y diagnósticos.
- `frontend/native/js/modules/consolidation.js`: pestaña, carga perezosa de perfiles, control de estado y llamadas autenticadas.
- `frontend/native/css/modules/consolidation.css` y `frontend/native/index.html`: tema responsive y cache-busting de los assets.
- `backend/api/routes/consolidation.py`, `backend/schemas/consolidation.py`: contratos autenticados y validación de entradas.
- `backend/services/consolidation/modeler.py`: validación estructural, recálculo de relaciones, ciclos, rutas ambiguas y sugerencias dimensionales.
- `backend/services/consolidation/projects.py` y `backend/services/consolidation/storage.py`: control de revisiones y metadata persistente.

Contratos publicados en OpenAPI:

| Método | Ruta | Uso |
| --- | --- | --- |
| `GET` | `/api/v1/consolidation/projects/{project_id}/model` | Cargar layout, clasificaciones y revisión. |
| `PUT` | `/api/v1/consolidation/projects/{project_id}/model` | Guardar layout/viewport con `expected_revision`; valida que todas las fuentes pertenezcan al proyecto. |
| `POST` | `/api/v1/consolidation/projects/{project_id}/model/validate` | Ejecutar diagnóstico estructural y semántico. |
| `PATCH` | `/api/v1/consolidation/projects/{project_id}/relationships/{relationship_id}` | Revalidar y actualizar claves, cardinalidad y/o dirección declarada. |

Se reutilizan los endpoints existentes para crear, confirmar, consultar y borrar relaciones, así como el perfilado de fuentes. El layout se guarda en `metadata.model`, dentro de la fila PostgreSQL existente del proyecto. **No se necesita migración SQL adicional**: no se crean tablas ni se cambian RLS. El guardado del modelador actualiza metadata y revisión mediante el runtime PostgreSQL existente, sin volver a escribir snapshots; al guardar un borrador como proyecto persistente, el frontend guarda antes el layout y refresca la revisión resultante. La recuperación de layout en frío queda añadida a la prueba opt-in PostgreSQL.

Las rutas aplican las dependencias de autenticación y contexto empresarial existentes; el servicio verifica propietario/empresa activa y el backend rechaza fuentes de otro proyecto. Se conserva RLS. Las revisiones obsoletas devuelven `409`. No se usaron claves administrativas ni se contactó Supabase remoto.

## Pruebas y rendimiento

Validación unitaria dirigida realizada:

```powershell
py -3 -m pytest backend\tests\test_consolidation.py backend\tests\test_consolidation_modeler.py backend\tests\test_consolidation_storage.py -q
```

Certificación local del 18-12-2026: `py -3 -m pytest backend\tests -q` terminó con **256 aprobadas, 1 omitida, 7 advertencias y 0 fallos**. La prueba opt-in PostgreSQL de pytest siguió omitida al no habilitar su fixture DSN; por separado sí se ejecutó una prueba E2E autenticada contra el Uvicorn dedicado y la instancia Supabase/PostgreSQL local aislada.

El benchmark reproducible `backend/tests/modeler_benchmark.py` crea DataFrames sintéticos en memoria, valida cinco relaciones 1:1 y no activa ni abre PostgreSQL. Medición local en Python 3.14; `input_bytes` es la suma de `DataFrame.memory_usage(index=True, deep=True)`, no el RSS total:

| Tablas | Filas/tabla | Footprint de entrada | Relaciones confirmadas | `validate_model` | Errores | Advertencias |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 6 | 1.000 | 0,77 MB | 5 | 256,2 ms | 0 | 0 |
| 6 | 10.000 | 7,69 MB | 5 | 883,6 ms | 0 | 0 |
| 6 | 50.000 | 38,45 MB | 5 | 3.926,4 ms | 0 | 0 |
| 20 | 1.000 | 2,57 MB | 5 | 875,9 ms | 0 | 14 |
| 40 | 1.000 | 5,13 MB | 5 | 1.723,5 ms | 0 | 34 |

Las advertencias de los casos de 20/40 tablas son las tablas adicionales desconectadas (14/34). Estos tiempos miden perfilado y diagnóstico backend en memoria, no transferencia, persistencia PostgreSQL ni RSS total. Repetir con `py -3 -m backend.tests.modeler_benchmark` para medir otra máquina.

Las dos suites nativas existentes se ejecutaron con Node.js 26: **3 pruebas aprobadas, 0 fallos**. Un smoke test temporal en Chromium verificó tarjetas y conexiones SVG, movimiento, zoom por control/rueda, desplazamiento, relaciones visuales y manuales compuestas, layout automático, búsqueda, minimizar/expandir, undo/redo, propiedades, diagnóstico, temas claro/oscuro y ancho móvil. El primer render de cinco tarjetas tomó 15,1 ms; no hubo errores JavaScript ni solicitudes fuera de localhost. El harness aislado no sustituye una medición de carga del sitio completo.

La prueba persistente local usó seis fuentes (29 filas y 27 columnas en total) y siete relaciones: seis confirmadas (1:1, 1:N y N:1, incluida una clave compuesta) y una propuesta N:N. El diagnóstico encontró nulos, duplicados, filas sin correspondencia, riesgo de multiplicación, ciclo/ruta ambigua y la N:N pendiente. Sin alterar snapshots ni relaciones, se guardó una posición en la revisión 16; las huellas SHA-256 de snapshots, relaciones y modelo coincidieron tras reiniciar Uvicorn. Tiempos medidos en la API local: listar fuentes 190,72 ms, relaciones 71,12 ms, modelo 87,70 ms, diagnóstico 116,16 ms, persistencia de layout 221,67 ms y lectura posterior 87,66 ms; tras reiniciar, recuperación 88,17 ms y diagnóstico 108,63 ms. Son mediciones puntuales, no promedios ni percentiles.

La API rechazó solicitudes sin sesión con `401`, una revisión obsoleta con `409` y el acceso de la otra empresa a lectura/escritura del modelo con `404`. La sesión fue de una identidad sintética de usuario ordinario; el token de usuario, no una clave administrativa, se usó en las rutas de Consolidación. El cambio de empresa desmonta el módulo, restablece su estado por usuario/empresa y aborta solicitudes con el contexto anterior. Tras las pruebas se verificó la eliminación del proyecto, fuentes, relaciones, identidad y membresías sintéticas; se conservaron las dos empresas locales.

Las siete advertencias globales son ajenas al Modelador y no bloquearon pruebas: una deprecación de Starlette/httpx, dos `SettingWithCopyWarning` en Edición de Datos y cuatro de unidades genéricas `timedelta` de NumPy en En Vivo. Conviene atenderlas en una limpieza futura de dependencias/código; no se cambiaron módulos fuera del alcance de Fase 3.

## Prueba manual local

1. Inicia únicamente Supabase/PostgreSQL local aislado y confirma que sus URLs sean `127.0.0.1`/`localhost`; no reutilices variables ni credenciales de producción. Define `SUPABASE_URL` como `http://127.0.0.1:54321` y `SUPABASE_ANON_KEY` con el valor público emitido por la instancia local. Para persistencia PostgreSQL, configura `AREX_AGENT_DATABASE_URL` con un login local de runtime de mínimo privilegio y `AREX_AGENT_REQUIRE_DATABASE=1`; no copies el DSN remoto.
2. Desde `analizador_compra`, inicia FastAPI: `py -3 -m uvicorn app:app --host 127.0.0.1 --port 8010 --reload`.
3. Autentícate en el frontend nativo con una identidad de pruebas local, crea o abre un proyecto, incorpora fuentes sintéticas (por ejemplo Productos, Ventas e Inventario) y abre **Consolidación de Datos → Modelador de Datos**.
4. Incorpora las tablas, arrástralas, prueba distribución/zoom, crea una relación simple y otra compuesta, confirma una relación válida desde **Relaciones Inteligentes**, usa **Validar modelo** y guarda el proyecto.
5. Recarga la página y comprueba posiciones, clasificaciones y relaciones. Para comprobar un reinicio real, detén solo el Uvicorn local de pruebas tras autorización y vuelve a iniciarlo; no se detienen procesos preexistentes ni se accede a servicios remotos.

La integración PostgreSQL opt-in solo se ejecuta en una base local aislada y con usuario/empresas sintéticos:

```powershell
py -3 -m pytest backend\tests\test_consolidation_postgres_integration.py -q
```

## Límites de la fase

- No se implementan joins, materialización, medidas/DAX ni propagación efectiva de filtros; el diagnóstico prepara la estructura y no ejecuta consultas analíticas.
- La clasificación sugerida no es una PK/relación confirmada y requiere aceptación. No hay reconocimiento autónomo mediante IA.
- El undo/redo es temporal a la sesión del componente y no se conserva entre recargas; el guardado persistente sí emplea revisión optimista.
- El renderizado muestra inicialmente hasta 35 columnas por tarjeta, con búsqueda y carga incremental; el panel de propiedades limita el detalle visible a 40 columnas.
- No se habilitó la prueba PostgreSQL opt-in de pytest ni se midió en navegador el sitio completo; la persistencia se verificó por separado vía API autenticada y PostgreSQL local. No se inició Fase 4, se ejecutaron migraciones, ni se contactó Supabase de producción.