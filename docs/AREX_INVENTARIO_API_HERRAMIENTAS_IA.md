# Anexo A · API y herramientas de AREX IA
[Volver al informe](AREX_AUDITORIA_AUTOMATIZACION_IA.md)

Corte del 23 de diciembre de 2026. Inspección local de backend.main.app.openapi(), cruce por método y ruta con los routers y lectura de backend.services.arex_tools.TOOLS. Los números de línea incluyen decoradores. Se excluyen rutas fuera de OpenAPI, recursos estáticos y funciones internas sin declaración. La columna de interfaz orienta la revisión por familia en frontend/native/js/modules/*.js. El registro de una ruta no prueba que la pantalla la invoque ni que el agente tenga permiso.

## Cobertura

| Router | Operaciones | Módulos de referencia |
|---|---:|---|
| arex | 15 | arex-chat, arex-page |
| companies | 4 | companies |
| consolidation | 73 | consolidation, consolidation-modeler, consolidation-transformations, consolidation-analytics, consolidation-mdm |
| dashboard | 12 | dashboard, dashboard-intelligence |
| data | 11 | data-editor, data-lineal |
| forecasting | 8 | predictive, arex-chat |
| health | 1 | Transversal, sin atribuir una pantalla |
| integration | 9 | integration |
| live | 1 | live |
| model_registry | 12 | consolidation-model-registry |
| preferences | 2 | configurations |
| privacy | 2 | Transversal, sin atribuir una pantalla |
| projected | 19 | projected, predictive, procurement |
| related_tables | 12 | related-tables |
| reports | 1 | reports |
| sellers | 2 | sellers |

Total de 184 operaciones sobre 155 rutas distintas. 47 herramientas registradas. La lista disponible en un turno depende de su contexto.

## Herramientas

El contrato se resuelve en arex_agent/registry.py. Se informa la reversibilidad declarada, sin asumir un mecanismo de reversión transaccional. Los manejadores parciales se muestran por su función base. Las líneas corresponden a backend/services/.

| Nombre | Módulo | Tipo | Argumentos | Salida | Confirmar | Reversible | Manejador |
|---|---|---|---|---|---|---|---|
| `analizar_publicacion` | business | CALCULATE | Analysis | json | No | No | `arex_agent/intelligence.py:50 analyze` |
| `catalogo_publicado` | business | READ | Args | json | No | No | `arex_agent/business.py:48 catalog` |
| `recursos_publicados` | business | READ | Resource | json | No | No | `arex_agent/intelligence.py:79 resources` |
| `abrir_pronostico` | dashboard | NAVIGATE | ForecastView | json | No | Sí | `arex_agent/analytics.py:141 forecast_view` |
| `analizar_compras` | dashboard | READ | Args | json | No | No | `arex_agent/analytics.py:73 category` |
| `analizar_dashboard` | dashboard | READ | Args | json | No | No | `arex_tools.py:61 _legacy_handler` |
| `analizar_inventario` | dashboard | READ | Args | json | No | No | `arex_agent/analytics.py:73 category` |
| `analizar_ventas` | dashboard | READ | Args | json | No | No | `arex_agent/analytics.py:73 category` |
| `aplicar_filtros_dashboard` | dashboard | NAVIGATE | Visual | json | No | Sí | `arex_agent/analytics.py:171 visual` |
| `buscar_articulos` | dashboard | READ | Search | table | No | No | `arex_agent/analytics.py:93 search` |
| `comparar_periodos` | dashboard | READ | Series | chart | No | No | `arex_agent/analytics.py:232 <lambda>` |
| `consultar_columna_dashboard` | dashboard | READ | Column | json | No | No | `arex_tools.py:61 _legacy_handler` |
| `consultar_grafico` | dashboard | READ | ChartArgs | chart | No | No | `arex_agent/analytics.py:73 category` |
| `consultar_kpi` | dashboard | READ | CategoryArgs | json | No | No | `arex_agent/analytics.py:73 category` |
| `detectar_anomalias` | dashboard | READ | Column | json | No | No | `arex_agent/analytics.py:199 anomalies` |
| `generar_grafico` | dashboard | READ | Series | chart | No | No | `arex_agent/analytics.py:112 chart` |
| `listar_graficos` | dashboard | READ | Args | json | No | No | `arex_agent/analytics.py:151 catalogue` |
| `mostrar_grafico` | dashboard | NAVIGATE | ChartArgs | json | No | Sí | `arex_agent/analytics.py:158 show_chart` |
| `proponer_grafico_dashboard` | dashboard | WRITE | Series | proposal | Sí | No | `arex_agent/analytics.py:119 pin` |
| `duplicados_lineal` | data | CALCULATE | DuplicateKeys | json | No | No | `arex_agent/intelligence.py:149 duplicates` |
| `editar_datos` | data | WRITE | Changes | proposal | Sí | Sí | `arex_agent/proposals.py:142 propose_editor` |
| `transformar_datos` | data | WRITE | EditorArgs | proposal | Sí | Sí | `arex_agent/proposals.py:142 propose_editor` |
| `pronosticar` | forecasting | READ | Forecast | json | No | No | `arex_agent/modules.py:76 forecast` |
| `consultar_fuentes` | integration | READ | Args | json | No | No | `arex_agent/integration.py:12 sources` |
| `diagnosticar_integracion` | integration | READ | IntegrationOperationRequest | json | No | No | `arex_agent/integration.py:19 diagnose` |
| `proponer_integracion` | integration | WRITE | IntegrationOperationRequest | proposal | Sí | No | `arex_agent/integration.py:26 propose` |
| `analizar_en_vivo` | live | READ | Live | json | No | No | `arex_agent/modules.py:147 live` |
| `navegar` | navigation | NAVIGATE | Navigate | json | No | Sí | `arex_agent/analytics.py:167 navigate` |
| `analizar_proyectado` | projected | READ | Args | json | No | No | `arex_tools.py:61 _legacy_handler` |
| `consultar_columna_proyectado` | projected | READ | Column | json | No | No | `arex_tools.py:61 _legacy_handler` |
| `deshacer_proyectado` | projected | WRITE | Undo | proposal | Sí | No | `arex_agent/proposals.py:297 propose_undo` |
| `explicar_sugerido` | projected | READ | Code | table | No | No | `arex_agent/intelligence.py:165 explain` |
| `exportar_proyectado` | projected | READ | Export | export | No | No | `arex_agent/modules.py:159 export` |
| `filtrar_proyectado` | projected | NAVIGATE | ProjectionView | json | No | Sí | `arex_agent/analytics.py:130 projected_filters` |
| `historial_proyectado` | projected | READ | Args | table | No | No | `arex_agent/analytics.py:204 recent_changes` |
| `incorporar_datos_lineal` | projected | WRITE | ImportItems | proposal | Sí | Sí | `arex_agent/lineal.py:71 import_items` |
| `priorizar_quiebres` | projected | READ | Risk | table | No | No | `arex_agent/planning.py:47 risk` |
| `proponer_cambios_proyectado` | projected | WRITE | ProjectedChanges | proposal | Sí | Sí | `arex_tools.py:61 _legacy_handler` |
| `proponer_compra_por_riesgo` | projected | WRITE | RiskPurchase | proposal | Sí | Sí | `arex_agent/planning.py:78 plan_purchase` |
| `proponer_compra_pronosticada` | projected | WRITE | Purchase | proposal | Sí | Sí | `arex_agent/modules.py:83 purchase` |
| `ranking_ventas` | projected | READ | Ranking | json | No | No | `arex_agent/sales.py:51 ranking` |
| `resumir_ajustes` | projected | READ | Args | table | No | No | `arex_agent/planning.py:106 review` |
| `simular_compra` | projected | SUGGEST | Scenario | json | No | No | `arex_agent/modules.py:115 simulate` |
| `consultar_relaciones` | related | READ | Args | json | No | No | `arex_agent/integration.py:46 relations` |
| `preparar_reporte` | reports | READ | Report | pdf | No | No | `arex_agent/reporting.py:8 prepare` |
| `analizar_vendedores` | sellers | READ | Sellers | json | No | No | `arex_agent/modules.py:130 sellers` |
| `enviar_a_proyectado` | transfer | WRITE | Args | proposal | Sí | No | `arex_agent/modules.py:58 transfer` |

## arex

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| DELETE | `/api/v1/arex/actions/{proposal_id}` | `cancel_projected_action` | backend/api/routes/arex.py:340 |
| DELETE | `/api/v1/arex/configuration/session-key` | `clear_arex_session_key` | backend/api/routes/arex.py:427 |
| GET | `/api/v1/arex/configuration/capabilities` | `agent_capabilities` | backend/api/routes/arex.py:487 |
| GET | `/api/v1/arex/configuration` | `arex_configuration` | backend/api/routes/arex.py:379 |
| GET | `/api/v1/arex/history` | `action_history` | backend/api/routes/arex.py:438 |
| POST | `/api/v1/arex/actions/{proposal_id}/apply` | `confirm_projected_action` | backend/api/routes/arex.py:317 |
| POST | `/api/v1/arex/chat/stream` | `stream_chat` | backend/api/routes/arex.py:92 |
| POST | `/api/v1/arex/configuration/preferences` | `select_provider` | backend/api/routes/arex.py:386 |
| POST | `/api/v1/arex/configuration/test` | `test_arex_configuration` | backend/api/routes/arex.py:395 |
| POST | `/api/v1/arex/data/undo` | `undo_data` | backend/api/routes/arex.py:450 |
| POST | `/api/v1/arex/projected/preview` | `preview_projected_template` | backend/api/routes/arex.py:293 |
| POST | `/api/v1/arex/projected/undo` | `undo_arex_projected_action` | backend/api/routes/arex.py:354 |
| POST | `/api/v1/arex/reports/pdf` | `download_report` | backend/api/routes/arex.py:469 |
| POST | `/api/v1/arex/voice/transcribe` | `transcribe_voice` | backend/api/routes/arex.py:245 |
| PUT | `/api/v1/arex/configuration/capabilities` | `agent_capabilities` | backend/api/routes/arex.py:487 |

## companies

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| GET | `/api/v1/companies/context` | `context` | backend/api/routes/companies.py:26 |
| GET | `/api/v1/companies/{company_id}/members` | `members` | backend/api/routes/companies.py:34 |
| PATCH | `/api/v1/companies/{company_id}/members` | `update_member` | backend/api/routes/companies.py:54 |
| POST | `/api/v1/companies/{company_id}/members` | `add_member` | backend/api/routes/companies.py:42 |

## consolidation

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| DELETE | `/api/v1/consolidation/projects/{project_id}/analytics/saved-queries/{query_id}` | `delete_analytics_query` | backend/api/routes/consolidation.py:1291 |
| DELETE | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/dictionary/{entry_id}` | `deactivate_mdm_dictionary_entry` | backend/api/routes/consolidation.py:2103 |
| DELETE | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/golden-records/{master_id}/members/{source_id}/{record_key}` | `remove_mdm_golden_member` | backend/api/routes/consolidation.py:1985 |
| DELETE | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/relations/{relation_id}` | `remove_mdm_relation` | backend/api/routes/consolidation.py:2025 |
| DELETE | `/api/v1/consolidation/projects/{project_id}/pipelines/{pipeline_id}` | `remove_pipeline` | backend/api/routes/consolidation.py:803 |
| DELETE | `/api/v1/consolidation/projects/{project_id}/relationships/{relationship_id}` | `remove_project_relationship` | backend/api/routes/consolidation.py:567 |
| DELETE | `/api/v1/consolidation/projects/{project_id}/sources/{source_id}` | `remove_project_source` | backend/api/routes/consolidation.py:662 |
| DELETE | `/api/v1/consolidation/projects/{project_id}` | `remove_project` | backend/api/routes/consolidation.py:285 |
| GET | `/api/v1/consolidation/projects/{project_id}/analytics/catalog` | `read_analytics_catalog` | backend/api/routes/consolidation.py:966 |
| GET | `/api/v1/consolidation/projects/{project_id}/analytics/indicators` | `read_analytics_indicators` | backend/api/routes/consolidation.py:978 |
| GET | `/api/v1/consolidation/projects/{project_id}/analytics/saved-queries` | `read_saved_analytics_queries` | backend/api/routes/consolidation.py:1242 |
| GET | `/api/v1/consolidation/projects/{project_id}/executions/{execution_id}` | `read_pipeline_execution` | backend/api/routes/consolidation.py:867 |
| GET | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/audit` | `read_mdm_audit` | backend/api/routes/consolidation.py:2123 |
| GET | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/dictionary` | `read_mdm_dictionary` | backend/api/routes/consolidation.py:2045 |
| GET | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/golden-records/{master_id}/members` | `read_mdm_golden_members` | backend/api/routes/consolidation.py:1934 |
| GET | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/golden-records` | `read_mdm_golden_records` | backend/api/routes/consolidation.py:1916 |
| GET | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/publication` | `read_mdm_publication` | backend/api/routes/consolidation.py:2238 |
| GET | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/relations` | `read_mdm_relations` | backend/api/routes/consolidation.py:2008 |
| GET | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/runs/{run_id}/candidates` | `read_mdm_candidates` | backend/api/routes/consolidation.py:1850 |
| GET | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/runs/{run_id}` | `read_mdm_run` | backend/api/routes/consolidation.py:1796 |
| GET | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/runs` | `read_mdm_runs` | backend/api/routes/consolidation.py:1769 |
| GET | `/api/v1/consolidation/projects/{project_id}/mdm/domains` | `read_mdm_domains` | backend/api/routes/consolidation.py:1645 |
| GET | `/api/v1/consolidation/projects/{project_id}/model` | `read_data_model` | backend/api/routes/consolidation.py:312 |
| GET | `/api/v1/consolidation/projects/{project_id}/pipelines` | `read_pipelines` | backend/api/routes/consolidation.py:750 |
| GET | `/api/v1/consolidation/projects/{project_id}/quality/rules` | `read_quality_rules` | backend/api/routes/consolidation.py:912 |
| GET | `/api/v1/consolidation/projects/{project_id}/relationships` | `read_project_relationships` | backend/api/routes/consolidation.py:382 |
| GET | `/api/v1/consolidation/projects/{project_id}/sources/data-lineal` | `read_data_lineal_sources` | backend/api/routes/consolidation.py:582 |
| GET | `/api/v1/consolidation/projects/{project_id}/sources/{source_id}/export` | `export_source` | backend/api/routes/consolidation.py:1189 |
| GET | `/api/v1/consolidation/projects/{project_id}/sources/{source_id}/preview` | `preview_project_source` | backend/api/routes/consolidation.py:677 |
| GET | `/api/v1/consolidation/projects/{project_id}/sources/{source_id}/profile` | `profile_project_source` | backend/api/routes/consolidation.py:704 |
| GET | `/api/v1/consolidation/projects/{project_id}/sources` | `read_project_sources` | backend/api/routes/consolidation.py:649 |
| GET | `/api/v1/consolidation/projects/{project_id}` | `read_project` | backend/api/routes/consolidation.py:255 |
| GET | `/api/v1/consolidation/projects` | `read_projects` | backend/api/routes/consolidation.py:243 |
| PATCH | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/golden-records/{master_id}/attributes` | `override_mdm_golden_attribute` | backend/api/routes/consolidation.py:1953 |
| PATCH | `/api/v1/consolidation/projects/{project_id}/relationships/{relationship_id}` | `update_project_relationship` | backend/api/routes/consolidation.py:516 |
| PATCH | `/api/v1/consolidation/projects/{project_id}` | `update_project` | backend/api/routes/consolidation.py:268 |
| POST | `/api/v1/consolidation/projects/{project_id}/analytics/drill-through` | `analytics_drill_through` | backend/api/routes/consolidation.py:1080 |
| POST | `/api/v1/consolidation/projects/{project_id}/analytics/export` | `export_analytics` | backend/api/routes/consolidation.py:1205 |
| POST | `/api/v1/consolidation/projects/{project_id}/analytics/indicators/preview` | `preview_analytics_indicator` | backend/api/routes/consolidation.py:1001 |
| POST | `/api/v1/consolidation/projects/{project_id}/analytics/indicators` | `configure_analytics_indicator` | backend/api/routes/consolidation.py:1049 |
| POST | `/api/v1/consolidation/projects/{project_id}/analytics/query` | `execute_analytics_query` | backend/api/routes/consolidation.py:1157 |
| POST | `/api/v1/consolidation/projects/{project_id}/analytics/saved-queries` | `save_analytics_query` | backend/api/routes/consolidation.py:1255 |
| POST | `/api/v1/consolidation/projects/{project_id}/analytics/validate` | `validate_analytics_query` | backend/api/routes/consolidation.py:1136 |
| POST | `/api/v1/consolidation/projects/{project_id}/executions/{execution_id}/cancel` | `cancel_pipeline_execution` | backend/api/routes/consolidation.py:881 |
| POST | `/api/v1/consolidation/projects/{project_id}/joins/diagnose` | `diagnose_project_join` | backend/api/routes/consolidation.py:895 |
| POST | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/dictionary` | `create_mdm_dictionary_entry` | backend/api/routes/consolidation.py:2062 |
| POST | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/preview` | `preview_mdm_normalization` | backend/api/routes/consolidation.py:1697 |
| POST | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/publish` | `publish_mdm_dataset` | backend/api/routes/consolidation.py:2140 |
| POST | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/runs/{run_id}/cancel` | `cancel_mdm_run` | backend/api/routes/consolidation.py:1819 |
| POST | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/runs/{run_id}/candidates/{candidate_id}/decision` | `decide_mdm_candidate` | backend/api/routes/consolidation.py:1890 |
| POST | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/runs` | `run_mdm_resolution` | backend/api/routes/consolidation.py:1729 |
| POST | `/api/v1/consolidation/projects/{project_id}/mdm/domains` | `create_mdm_domain` | backend/api/routes/consolidation.py:1660 |
| POST | `/api/v1/consolidation/projects/{project_id}/model/validate` | `validate_data_model` | backend/api/routes/consolidation.py:348 |
| POST | `/api/v1/consolidation/projects/{project_id}/pipelines/{pipeline_id}/execute` | `execute_pipeline` | backend/api/routes/consolidation.py:844 |
| POST | `/api/v1/consolidation/projects/{project_id}/pipelines/{pipeline_id}/preview` | `preview_pipeline` | backend/api/routes/consolidation.py:819 |
| POST | `/api/v1/consolidation/projects/{project_id}/pipelines` | `create_pipeline` | backend/api/routes/consolidation.py:763 |
| POST | `/api/v1/consolidation/projects/{project_id}/profile` | `profile_project` | backend/api/routes/consolidation.py:718 |
| POST | `/api/v1/consolidation/projects/{project_id}/quality/run` | `run_quality_checks` | backend/api/routes/consolidation.py:945 |
| POST | `/api/v1/consolidation/projects/{project_id}/relationships/detect` | `detect_project_relationships` | backend/api/routes/consolidation.py:361 |
| POST | `/api/v1/consolidation/projects/{project_id}/relationships/{relationship_id}/decision` | `decide_project_relationship` | backend/api/routes/consolidation.py:487 |
| POST | `/api/v1/consolidation/projects/{project_id}/relationships/{relationship_id}/validate` | `validate_project_relationship` | backend/api/routes/consolidation.py:460 |
| POST | `/api/v1/consolidation/projects/{project_id}/relationships` | `create_project_relationship` | backend/api/routes/consolidation.py:400 |
| POST | `/api/v1/consolidation/projects/{project_id}/save` | `save_consolidation_project` | backend/api/routes/consolidation.py:299 |
| POST | `/api/v1/consolidation/projects/{project_id}/sources/from-dataset` | `import_data_lineal_source` | backend/api/routes/consolidation.py:596 |
| POST | `/api/v1/consolidation/projects/{project_id}/sources/inspect` | `inspect_project_sources` | backend/api/routes/consolidation.py:613 |
| POST | `/api/v1/consolidation/projects/{project_id}/sources` | `add_project_sources` | backend/api/routes/consolidation.py:628 |
| POST | `/api/v1/consolidation/projects` | `create_project` | backend/api/routes/consolidation.py:228 |
| PUT | `/api/v1/consolidation/projects/{project_id}/analytics/catalog` | `update_analytics_catalog` | backend/api/routes/consolidation.py:1113 |
| PUT | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/dictionary/{entry_id}` | `update_mdm_dictionary_entry` | backend/api/routes/consolidation.py:2082 |
| PUT | `/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}` | `update_mdm_domain` | backend/api/routes/consolidation.py:1679 |
| PUT | `/api/v1/consolidation/projects/{project_id}/model` | `update_data_model` | backend/api/routes/consolidation.py:325 |
| PUT | `/api/v1/consolidation/projects/{project_id}/pipelines/{pipeline_id}` | `update_pipeline` | backend/api/routes/consolidation.py:781 |
| PUT | `/api/v1/consolidation/projects/{project_id}/quality/rules` | `update_quality_rules` | backend/api/routes/consolidation.py:929 |

## dashboard

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| DELETE | `/api/v1/dashboard/saved/{dashboard_id}` | `delete_dashboard_definition` | backend/api/routes/dashboard.py:246 |
| GET | `/api/v1/dashboard/models/{model_id}/versions/{version}` | `dashboard_model_context` | backend/api/routes/dashboard.py:124 |
| GET | `/api/v1/dashboard/models/{model_id}/versions` | `dashboard_model_versions` | backend/api/routes/dashboard.py:108 |
| GET | `/api/v1/dashboard/models` | `dashboard_published_models` | backend/api/routes/dashboard.py:90 |
| GET | `/api/v1/dashboard/saved/{dashboard_id}` | `get_dashboard_definition` | backend/api/routes/dashboard.py:214 |
| GET | `/api/v1/dashboard/saved` | `list_dashboard_definitions` | backend/api/routes/dashboard.py:178 |
| POST | `/api/v1/dashboard/analysis` | `dashboard_analysis` | backend/api/routes/dashboard.py:54 |
| POST | `/api/v1/dashboard/models/{model_id}/versions/{version}/drillthrough` | `dashboard_published_drillthrough` | backend/api/routes/dashboard.py:158 |
| POST | `/api/v1/dashboard/models/{model_id}/versions/{version}/query` | `dashboard_published_query` | backend/api/routes/dashboard.py:140 |
| POST | `/api/v1/dashboard/saved` | `create_dashboard_definition` | backend/api/routes/dashboard.py:197 |
| POST | `/api/v1/dashboard/summary` | `dashboard_summary` | backend/api/routes/dashboard.py:68 |
| PUT | `/api/v1/dashboard/saved/{dashboard_id}` | `update_dashboard_definition` | backend/api/routes/dashboard.py:227 |

## data

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| DELETE | `/api/v1/data/sources` | `clear_user_sources` | backend/api/routes/data.py:101 |
| DELETE | `/api/v1/data/{dataset_id}` | `clear_data_session` | backend/api/routes/data.py:215 |
| GET | `/api/v1/data/editor/{dataset_id}` | `read_editor_state` | backend/api/routes/data.py:228 |
| GET | `/api/v1/data/metadata/{dataset_id}` | `read_data_metadata` | backend/api/routes/data.py:140 |
| GET | `/api/v1/data/sources` | `active_sources` | backend/api/routes/data.py:96 |
| POST | `/api/v1/data/editor/{dataset_id}/operations` | `edit_data` | backend/api/routes/data.py:249 |
| POST | `/api/v1/data/editor/{dataset_id}/reset` | `reset_data_edit` | backend/api/routes/data.py:280 |
| POST | `/api/v1/data/editor/{dataset_id}/undo` | `undo_data_edit` | backend/api/routes/data.py:268 |
| POST | `/api/v1/data/export` | `export_data` | backend/api/routes/data.py:168 |
| POST | `/api/v1/data/preview` | `upload_data_preview` | backend/api/routes/data.py:53 |
| POST | `/api/v1/data/query` | `query_data` | backend/api/routes/data.py:112 |

## forecasting

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| GET | `/api/v1/dashboard/forecast/predictive/context` | `context` | backend/api/routes/forecasting.py:112 |
| GET | `/api/v1/dashboard/forecast/predictive/runs/{run_id}` | `get_run` | backend/api/routes/forecasting.py:143 |
| GET | `/api/v1/dashboard/forecast/predictive/runs` | `runs` | backend/api/routes/forecasting.py:137 |
| POST | `/api/v1/dashboard/forecast/interpretation` | `interpret_forecast` | backend/api/routes/forecasting.py:49 |
| POST | `/api/v1/dashboard/forecast/predictive/preview` | `preview` | backend/api/routes/forecasting.py:125 |
| POST | `/api/v1/dashboard/forecast/predictive/runs` | `create_run` | backend/api/routes/forecasting.py:131 |
| POST | `/api/v1/dashboard/forecast/search` | `search_forecast_options` | backend/api/routes/forecasting.py:23 |
| POST | `/api/v1/dashboard/forecast` | `forecast_sales` | backend/api/routes/forecasting.py:36 |

## health

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| GET | `/api/v1/health` | `health_check` | backend/api/routes/health.py:10 |

## integration

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| DELETE | `/api/v1/integrations/sessions/{integration_id}` | `clear_session` | backend/api/routes/integration.py:182 |
| GET | `/api/v1/integrations/sessions/{integration_id}/export` | `export_result` | backend/api/routes/integration.py:161 |
| GET | `/api/v1/integrations/sessions/{integration_id}/result` | `read_result_page` | backend/api/routes/integration.py:135 |
| GET | `/api/v1/integrations/sessions/{integration_id}` | `read_session` | backend/api/routes/integration.py:71 |
| PATCH | `/api/v1/integrations/sessions/{integration_id}/sources/{source_id}` | `update_source_reading` | backend/api/routes/integration.py:82 |
| POST | `/api/v1/integrations/sessions/{integration_id}/diagnose` | `diagnose_session` | backend/api/routes/integration.py:105 |
| POST | `/api/v1/integrations/sessions/{integration_id}/execute` | `execute_session` | backend/api/routes/integration.py:121 |
| POST | `/api/v1/integrations/sessions/{integration_id}/publish` | `publish_session_result` | backend/api/routes/integration.py:150 |
| POST | `/api/v1/integrations/sessions` | `create_session` | backend/api/routes/integration.py:38 |

## live

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| POST | `/api/v1/live/analyze` | `run_live_analysis` | backend/api/routes/live.py:14 |

## model_registry

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| GET | `/api/v1/consolidation/models/{model_id}/versions/{version}/context` | `get_registered_model_context` | backend/api/routes/model_registry.py:193 |
| GET | `/api/v1/consolidation/models/{model_id}/versions/{version}/sources/{source_id}/preview` | `preview_registered_model_source` | backend/api/routes/model_registry.py:222 |
| GET | `/api/v1/consolidation/models/{model_id}/versions/{version}/sources` | `list_registered_model_sources` | backend/api/routes/model_registry.py:207 |
| GET | `/api/v1/consolidation/models/{model_id}/versions/{version}` | `get_registered_model_version` | backend/api/routes/model_registry.py:179 |
| GET | `/api/v1/consolidation/models/{model_id}/versions` | `list_registered_model_versions` | backend/api/routes/model_registry.py:166 |
| GET | `/api/v1/consolidation/models/{model_id}` | `get_registered_model` | backend/api/routes/model_registry.py:91 |
| GET | `/api/v1/consolidation/models` | `list_registered_models` | backend/api/routes/model_registry.py:51 |
| POST | `/api/v1/consolidation/models/projects/{project_id}` | `create_model_draft` | backend/api/routes/model_registry.py:73 |
| POST | `/api/v1/consolidation/models/{model_id}/archive` | `archive_registered_model` | backend/api/routes/model_registry.py:150 |
| POST | `/api/v1/consolidation/models/{model_id}/publish` | `publish_registered_model` | backend/api/routes/model_registry.py:133 |
| POST | `/api/v1/consolidation/models/{model_id}/validate` | `validate_registered_model` | backend/api/routes/model_registry.py:104 |
| POST | `/api/v1/consolidation/models/{model_id}/versions/{version}/sources/{source_id}/consume` | `consume_registered_model_source` | backend/api/routes/model_registry.py:249 |

## preferences

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| GET | `/api/v1/preferences/appearance` | `get_appearance` | backend/api/routes/preferences.py:12 |
| PUT | `/api/v1/preferences/appearance` | `put_appearance` | backend/api/routes/preferences.py:20 |

## privacy

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| GET | `/api/v1/privacy/status` | `status` | backend/api/routes/privacy.py:29 |
| POST | `/api/v1/privacy/accept` | `accept` | backend/api/routes/privacy.py:34 |

## projected

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| DELETE | `/api/v1/projected/results/{result_id}` | `delete_result` | backend/api/routes/projected.py:366 |
| GET | `/api/v1/projected/companies` | `companies` | backend/api/routes/projected.py:69 |
| GET | `/api/v1/projected/plans/{plan_id}` | `read_plan` | backend/api/routes/projected.py:406 |
| GET | `/api/v1/projected/plans` | `list_plans` | backend/api/routes/projected.py:400 |
| GET | `/api/v1/projected/published-models/{model_id}/versions/{version}/sources/{source_id}/mapping-suggestions` | `published_source_suggestions` | backend/api/routes/projected.py:124 |
| GET | `/api/v1/projected/published-models/{model_id}/versions/{version}/sources/{source_id}/preview` | `published_source_rows` | backend/api/routes/projected.py:142 |
| GET | `/api/v1/projected/published-models/{model_id}/versions/{version}` | `published_model_version` | backend/api/routes/projected.py:110 |
| GET | `/api/v1/projected/published-models/{model_id}/versions` | `published_model_versions` | backend/api/routes/projected.py:97 |
| GET | `/api/v1/projected/published-models` | `published_models` | backend/api/routes/projected.py:82 |
| GET | `/api/v1/projected/settings` | `read_settings` | backend/api/routes/projected.py:163 |
| POST | `/api/v1/projected/calculate` | `calculate` | backend/api/routes/projected.py:207 |
| POST | `/api/v1/projected/inspect-sql` | `inspect_sql_source` | backend/api/routes/projected.py:196 |
| POST | `/api/v1/projected/results/{result_id}/adjust` | `adjust_plan` | backend/api/routes/projected.py:383 |
| POST | `/api/v1/projected/results/{result_id}/export` | `export_result` | backend/api/routes/projected.py:303 |
| POST | `/api/v1/projected/results/{result_id}/plans` | `save_plan` | backend/api/routes/projected.py:394 |
| POST | `/api/v1/projected/results/{result_id}/publish` | `publish_result` | backend/api/routes/projected.py:291 |
| POST | `/api/v1/projected/results/{result_id}/query` | `query_result` | backend/api/routes/projected.py:267 |
| POST | `/api/v1/projected/validate` | `validate_source` | backend/api/routes/projected.py:239 |
| PUT | `/api/v1/projected/settings` | `update_settings` | backend/api/routes/projected.py:185 |

## related_tables

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| DELETE | `/api/v1/related-tables/connections/{connection_id}/manual-relations/{relation_key}` | `remove_manual_relation` | backend/api/routes/related_tables.py:159 |
| DELETE | `/api/v1/related-tables/connections/{connection_id}` | `close_database_connection` | backend/api/routes/related_tables.py:47 |
| GET | `/api/v1/related-tables/connections/{connection_id}/catalog` | `read_catalog` | backend/api/routes/related_tables.py:59 |
| GET | `/api/v1/related-tables/connections/{connection_id}/tables/{table}/columns` | `read_table_columns` | backend/api/routes/related_tables.py:83 |
| GET | `/api/v1/related-tables/connections` | `read_connections` | backend/api/routes/related_tables.py:25 |
| POST | `/api/v1/related-tables/connections/{connection_id}/catalog/refresh` | `force_catalog_refresh` | backend/api/routes/related_tables.py:71 |
| POST | `/api/v1/related-tables/connections/{connection_id}/join-preview` | `preview_related_join` | backend/api/routes/related_tables.py:173 |
| POST | `/api/v1/related-tables/connections/{connection_id}/manual-relations` | `create_manual_relation` | backend/api/routes/related_tables.py:147 |
| POST | `/api/v1/related-tables/connections/{connection_id}/navigate` | `navigate_table` | backend/api/routes/related_tables.py:117 |
| POST | `/api/v1/related-tables/connections/{connection_id}/suggestions` | `read_suggestions` | backend/api/routes/related_tables.py:135 |
| POST | `/api/v1/related-tables/connections/{connection_id}/tables/rows` | `read_table_rows` | backend/api/routes/related_tables.py:96 |
| POST | `/api/v1/related-tables/connections` | `connect_database` | backend/api/routes/related_tables.py:30 |

## reports

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| POST | `/api/v1/reports/pdf` | `generate_pdf` | backend/api/routes/reports.py:12 |

## sellers

| Método | Ruta | Función | Archivo y línea |
|---|---|---|---|
| POST | `/api/v1/sellers/analyze` | `analyze` | backend/api/routes/sellers.py:26 |
| POST | `/api/v1/sellers/mapping` | `suggest_mapping` | backend/api/routes/sellers.py:14 |
