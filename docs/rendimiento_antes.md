# Rendimiento antes de las optimizaciones

Medición local previa a cambios de producción. Ejecutada el 11-12-2026 con
`py -3.14 tests/medir_arranque.py` y `AREX_AUTH_METRICS=1`; versión de Python: `3.14.10`.
Los tiempos dependen del equipo y del estado de caché.

| Métrica | Antes |
|---|---:|
| Primer run del login (AppTest) | 1,438616 s |
| Rerun del login (AppTest) | 0,020669 s |
| Total de Markdown del login (UTF-8) | 151.347 bytes |

Imports medidos con `python -X importtime`, cada módulo en un intérprete limpio; el tiempo
acumulado incluye sus dependencias y no se debe sumar entre filas.

| Módulo post-login | Importación fría acumulada |
|---|---:|
| `database.consultas` | 1.950,100 ms |
| `database.conexion` | 904,737 ms |
| `ui.graficos` | 4.882,343 ms |
| `ui.arex` | 5.248,946 ms |
| `ui.dashboard` | 5.674,779 ms |
| `ui.datos_lineal` | 2.973,290 ms |
| `ui.estilos` | 1.826,177 ms |
| `ui.tablas_relacionadas` | 3.444,699 ms |
| `ui.en_vivo` | 3.220,763 ms |
| `ui.proyectado` | 3.488,972 ms |
| `core.estado` | 2.794,179 ms |

FCP/LCP en navegador y la latencia real de Render no se midieron localmente; requieren una sesión
de navegador contra el despliegue. AppTest usó un cliente Supabase simulado y no hizo llamadas remotas.

Para medir en navegador: abre DevTools → **Network** y **Performance**, deja **Disable cache**
desmarcado y anota FCP/LCP hasta ver el formulario tanto en carga fría como en una recarga normal.