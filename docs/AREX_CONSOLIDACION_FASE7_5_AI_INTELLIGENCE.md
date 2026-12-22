# AREX AI Intelligence Engine · Fase 7.5

## Alcance de la entrega local

El asistente web de FastAPI y la interfaz nativa se ampliaron sobre las sesiones y servicios existentes. La evidencia corresponde a pruebas locales aisladas. Quedan pendientes la certificación con proveedores reales y la prueba integral con persistencia, RLS y reinicio. Se preservan las publicaciones inmutables. Ninguna herramienta emite órdenes comerciales.

## Auditoría inicial

| Área | Estado anterior | Cambio en 7.5 |
| --- | --- | --- |
| Chat | Panel flotante, mensajes SSE, ocho mensajes de contexto, tarjetas, navegación y sugerencias | Selector de publicación, actividad de herramientas, resultados del motor, cancelación visible y revisión de propuestas |
| Audio | MediaRecorder, detección de voz y silencio, cancelación de eco solicitada al navegador, transcripción Gemini u OpenAI, síntesis del navegador y esfera minimizable | Permiso antes de transcribir, desafío ligado al ámbito y control de pausa y reanudación |
| Proveedores | Gemini nativo y modo de compatibilidad, adaptadores HTTP de OpenAI y Claude, claves personales y alternativa por variables globales | Las rutas web usan claves del usuario, modelo de lista permitida, errores de validación sanitizados y consumo informado cuando existe |
| Orquestación | Plan secuencial, registro manual, esquemas Pydantic y filtros de campos reservados | Contrato de herramienta, contexto publicado y revalidación de rol por despacho web |
| Acciones | Vistas previas temporales, verificaciones de revisión, cancelación y deshacer. Había un atajo de aplicación automática | Confirmación en pantalla obligatoria incluso si la política anterior permitía el atajo |
| Persistencia | Sesiones temporales, políticas y bitácora con almacenamiento opcional, recursos publicados en PostgreSQL | Correlación por solicitud, versión, duración y uso agregado. No se creó una tabla de conversaciones |

## 7.5A · Proveedores, orquestación y permisos

La ruta de entrada es POST /api/v1/arex/chat/stream. El servidor resuelve la identidad con get_current_user y verifica la empresa y el rol. Context reúne módulo, selección, filtros, sesión, revisión, instrucción y canal. La selección publicada incluye model_id, version y snapshot_sha256. El selector reutiliza las rutas autenticadas de Dashboard de modelos y versiones. El usuario elige ambos datos expresamente, incluso con un solo candidato. El selector carga hasta cien modelos.

business.bind conserva hasta 4096 vínculos por proceso entre usuario, conversación, rol, empresa, publicación y modo de datos. Comprueba cambios antes de consultar el catálogo y antes de fijar el vínculo. No almacena tablas. En cada operación publicada se vuelve a verificar el snapshot con consumable_model. La interfaz inicia otro contexto al cambiar módulo, selección o revisión. En el contexto publicado quedan disponibles las herramientas de publicación y navegación. Para editar una copia hay que volver al contexto del módulo. Las referencias a un plan, dashboard o ejecución se verifican por recurso, sin convertirlas en permisos.

providers.py selecciona la conexión individual. La configuración se introduce en un campo protegido que se vacía al iniciar la prueba. La API no devuelve la clave. La memoria del servidor conserva las claves por usuario y proveedor hasta su eliminación o reinicio. La lista de modelos se amplía con AREX_OPENAI_MODELS, AREX_CLAUDE_MODELS y AREX_GEMINI_MODELS, separadas por comas, además del modelo predeterminado. La lista requiere administración de compatibilidad. La prueba de clave comprueba el modelo predeterminado. No se probó la disponibilidad real de cada modelo. El respaldo debe seleccionarse explícitamente. Puede recibir el historial, contexto o audio indicado por la interfaz. Una falla después de una herramienta no repite el plan en otro proveedor.

| Adaptador | Implementación | Verificación |
| --- | --- | --- |
| Gemini | SDK, funciones manuales, recuperación acotada de formato ante determinados errores 400 y transcripción | Cliente y transporte simulados |
| OpenAI | Chat Completions con herramientas y transcripción HTTP | HTTP simulado, turnos controlados en Chromium |
| Anthropic Claude | Messages con tool_use y tool_result | HTTP simulado. La transcripción requiere un proveedor de voz elegido |

El SSE del chat entrega eventos de herramienta, uso, texto, interfaz, propuesta, error y fin. En el flujo con herramientas los adaptadores reciben cada turno completo. Queda pendiente streaming nativo incremental de tokens en los tres adaptadores y audio incremental. AbortController corta la recepción y el plan verifica límites entre pasos. Una llamada síncrona en curso puede terminar en el servidor.

## 7.5B · Registro e integración

arex_tools.py reúne 47 declaraciones. El recuento interno es 29 READ, 10 WRITE, 5 NAVIGATE, 2 CALCULATE y 1 SUGGEST. WRITE identifica preparaciones sujetas a confirmación. La aplicación se realiza en una ruta autenticada independiente. Tool.contract describe entrada, formato de objeto de salida, origen, ámbito, permiso, riesgo, confirmación y límites. La validación de salida común comprueba un objeto. Falta tipar cada variante completa de salida heredada.

| Herramienta nueva | Procedencia y límites |
| --- | --- |
| catalogo_publicado | Catálogo semántico de la publicación, fuentes, relaciones confirmadas, jerarquías, calendario, referencias maestras, calidad y advertencias |
| analizar_publicacion | AnalyticsQueryRequest y servicios de Dashboard para agregados, filtros, comparaciones, subtotales y exploración. Hasta 20 filas. El detalle individual se reserva para la interfaz |
| recursos_publicados | Consulta dashboards, planes y pronósticos registrados del ámbito. Revalida versión y huella al recuperar. Hasta cinco series o diez líneas por detalle. Puede comparar un plan con el escenario activo compatible |
| explicar_sugerido | Consulta una fila inequívoca del detalle visible de Proyectado con sus componentes disponibles, procedencia y revisión |
| duplicados_lineal | Cuenta claves incompletas, filas repetidas y excedentes en la sesión autorizada. Hasta ocho columnas, 250000 filas y 32 MiB de columnas seleccionadas |

Se mantienen consultar_kpi, comparar_periodos, buscar_articulos, generar_grafico, filtrar_proyectado, priorizar_quiebres, simular_compra, pronosticar y los editores de Datos Lineal y Proyectado. El análisis usa medidas activas y los servicios de cálculo. No hay intérprete de SQL libre, Python, HTML ni JavaScript del proveedor. Los nombres, celdas y resultados se tratan como datos. Se excluyen campos reservados y patrones de secretos. El filtrado no garantiza la detección de cualquier dato sensible arbitrario. Los resultados agrupados pueden contener etiquetas empresariales. Se requiere revisar la autorización de salida antes de habilitar un proveedor real.

Las tarjetas distinguen hechos y explicación generada. El botón para cargar un dashboard verifica empresa, publicación y revisión al recuperar la definición. El módulo muestra la confirmación de carga y exige ejecutar para refrescar resultados. No se persisten filtros exploratorios. La interfaz no tiene un acuse general de apertura de todos los módulos hacia el modelo.

### Confirmación y supervisión

El servidor conserva el contenido de la propuesta bajo un UUID aleatorio, propietario, empresa, destino y revisión. Se muestran operaciones, muestras antes y después, procedencia cuando se conoce, impacto disponible y advertencias. Las muestras no enumeran siempre todas las filas afectadas. La ruta POST /api/v1/arex/actions/{proposal_id}/apply exige el mismo identificador en confirmation, rechaza automatic y revalida el editor. Los clientes anteriores que enviaban un cuerpo vacío deben actualizarse. No se aceptan nuevos valores de negocio en esa ruta. El bloqueo y consumo único evitan aplicar dos veces la propuesta. Proyectado conserva la reserva de revisión en el modo PostgreSQL. Una falla tras consumir el identificador requiere otra vista previa.

Para una propuesta sensible de Proyectado por voz se comprueba además un código transcrito antes de habilitar la confirmación visual. El audio por sí solo no ejecuta cambios. El identificador acredita la propuesta seleccionada en la sesión autenticada. No equivale a una segunda autenticación ni a una firma del dispositivo. La aplicación conserva la responsabilidad de presentar la revisión al profesional.

## 7.5C · Privacidad, coste y observabilidad

- Ocho mensajes de hasta 4000 caracteres, contexto adicional de hasta 24000 caracteres y argumentos de hasta 24000. Las respuestas de herramienta se resumen y las tarjetas empresariales se limitan a 48000 caracteres serializados.
- Hasta 12 invocaciones, cinco del módulo publicado, 13 rondas y plazo cooperativo de 120 segundos. Límite de diez solicitudes por minuto por usuario y categoría. Audio de hasta 8 MiB.
- El chat con herramientas solicita hasta 2048 tokens de salida por turno. El plan detiene nuevas herramientas al superar 64000 tokens informados. El uso ausente o parcial impide tratar esa cifra como un límite de facturación. Las llamadas HTTP usan timeout de 60 segundos. El chat Gemini configura 45 segundos y un intento del SDK.
- Hasta 50 propuestas, diez minutos de vigencia y presupuesto compartido de 128 MiB. La memoria de conversaciones está en la interfaz y se limpia desde el panel. El navegador envía historial reciente. El servidor no ofrece recuperación duradera del diálogo ni continuidad garantizada entre réplicas.
- La bitácora opcional aísla por actor y empresa. Incluye identificador de solicitud, herramienta, riesgo, estado, duración, referencia publicada y, donde corresponde, propuesta, revisión y confirmación. Conserva muestras acotadas necesarias para deshacer. Se retiró la instrucción libre del registro de propuesta. El tiempo del proveedor y el del cálculo semántico se distinguen del total y del tiempo por herramienta. La interpretación está incluida en el turno del proveedor.
- La voz conserva el reconocimiento de actividad, interrupción, minimización y retorno al chat. La síntesis usa SpeechSynthesis. La disponibilidad y privacidad de cada voz dependen del navegador y del sistema operativo. No se añadió otro servicio de pago.

## Validación local

La referencia inicial fue 765 pruebas Python aprobadas, 66 subpruebas, tres integraciones omitidas y 16 advertencias en 94,02 s. Node aprobó 48 pruebas en 343,95 ms. Se usó el Python 3.14 local porque el entorno virtual del proyecto no importaba create_client de Supabase. Se deshabilitó la carga de dotenv en el proceso de prueba, se aisló la configuración de proveedores y se mantuvo el bloqueo de conexión de conftest y el preflight local. Los bloques intermedios aprobaron 83 y 91 pruebas seleccionadas respectivamente. No se suman a la regresión.

La prueba en Chromium de test_ai75.py intercepta las solicitudes locales con FastAPI, simula identidad, acceso al registro y proveedor, y ejecuta el motor semántico real. Otras pruebas ejercitan Proyectado, propuestas y voz por separado. El conjunto sintético incorpora ventas, artículos, compradores, vendedores, proveedores, inventario, pedidos, tránsito, identidades maestras e histórico. El pronóstico se evalúa aparte con el motor predictivo y registro simulado.

| Verificación | Resultado independiente |
| --- | --- |
| Ventas, margen e indicador | 1000 USD, 130 USD y 13 % |
| Familia B | 900 USD |
| Febrero frente a enero | 900 frente a 100, diferencia 800 |
| Inventario, pedidos y tránsito | 11, 14 y 9 unidades |
| Serie constante de 31 al mes, 60 días desde febrero de 2026 | 62 + 31/30 unidades, método naive, MAE cero |
| Datos Lineal | Dos filas con marca repetida y una excedente |

Se verificaron también rechazo por cambio de ámbito, permiso revocado, herramienta desconocida, argumentos inválidos, instrucciones incrustadas, timeout simulado, cancelación antes del despacho, datos insuficientes, propuesta sin confirmación, revisión obsoleta y repetición. Las pruebas de navegador existentes cubren chat tradicional, deshacer, navegación y voz simulada. La evidencia de permisos usa actores sintéticos y no demuestra RLS real.

### Regresión final y tiempos

| Comando local | Resultado | Duración |
| --- | --- | --- |
| py -m pytest backend/tests tests -q --tb=short | 784 aprobadas, 66 subpruebas, 3 omitidas por activación explícita de PostgreSQL, 16 advertencias | 89,74 s |
| node --test frontend/native/tests/*.test.mjs infra/*.test.mjs | 48 aprobadas sin omisiones | 592,68 ms |
| py -m pytest backend/tests/test_ai75.py -q --tb=short | 18 aprobadas, incluidas en la suite global | 5,70 s |

La diferencia frente a 7.4 es de 19 pruebas Python, incluidas las 18 de test_ai75.py y la prueba de desglose y duplicados de test_arex_operations.py. Se adaptaron pruebas anteriores a las claves personales, la confirmación obligatoria, el rol y los eventos de herramienta. Las duraciones corresponden a suites locales y no predicen la latencia de proveedores ni la capacidad en producción.

### Evidencia por herramienta

- catalogo_publicado y analizar_publicacion se ejercitaron desde el selector en Chromium y en el despacho directo. Se verificaron las mediciones, los grupos y la comparación temporal.
- recursos_publicados se probó con adaptadores de almacenamiento simulados para plan, dashboard y pronóstico. El modelo predictivo de la prueba numérica sí se ejecutó localmente.
- explicar_sugerido y duplicados_lineal se probaron contra sesiones locales de Proyectado y Datos Lineal. La explicación comprobó campos contra el resultado de Proyectado. No constituye verificación independiente de cada fórmula.
- La regresión incluye pruebas de confirmación, rechazo, voz y deshacer. El inventario de 47 declaraciones no certifica todas las combinaciones de entradas posibles.

## Pendientes de certificación

- Un único recorrido de los 25 pasos con PostgreSQL y Supabase locales dedicados, aislamiento real, persistencia y recuperación tras reinicio. No se ejecutaron migraciones ni se modificaron empresas existentes.
- Certificación externa de proveedores, precisión generativa, micrófono físico, síntesis en dispositivos reales, interrupción de llamadas en curso y carga concurrente.
- Creación conversacional de nuevas ejecuciones predictivas publicadas, enlace persistente a una planificación y cambios persistentes de parámetros o dashboards publicados. Se mantienen las validaciones de los módulos para estas operaciones.
- Exploración completa de datos maestros y reglas de calidad, navegación paginada de todo el catálogo, tipado exhaustivo de salidas y pruebas E2E específicas de cada variante de drill-through, multihecho y apertura guardada.
- Las pruebas de protección comprueban permisos y límites del servidor. No certifican que un modelo externo ignore toda instrucción maliciosa o explique siempre los números sin error. Ante discrepancias se debe revisar el resultado calculado y su procedencia.
