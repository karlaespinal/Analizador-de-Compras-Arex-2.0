# Anexo C · Evidencia de ejecución local

[Volver al informe](AREX_AUDITORIA_AUTOMATIZACION_IA.md)

23 de diciembre de 2026 · Windows, Python 3.14 local con -B, Node, árbol de trabajo de analizador_compra. Sin conexión a Supabase ni claves de proveedor para estas pruebas. Se usaron las dependencias instaladas. El Dockerfile parte de Python 3.12 y no se ejecutó esa imagen en esta revisión. Las diferencias de versión quedan pendientes de validación.

## 1. Regresión

El siguiente bloque reproduce el lanzador usado desde la raíz de la aplicación. Solo en entorno local de prueba sin credenciales. La salida se acotó a los resúmenes. El conjunto de Python incluye pruebas de navegador con dobles de servicio. No se asigna una tasa de cobertura por líneas.

```python
from pathlib import Path
import subprocess,sys,os
env=dict(os.environ,PYTHON_DOTENV_DISABLED='1')
for k in list(env):
 if any(x in k for x in ['SUPABASE','DATABASE_URL','API_KEY','AREX_CONSOLIDATION','AREX_AGENT','CLOUDFLARE']):env.pop(k)
env.update(SUPABASE_URL='',SUPABASE_ANON_KEY='',AREX_AGENT_DATABASE_URL='',AREX_CONSOLIDATION_INTEGRATION_TESTS='0')
for cmd in [['node','--test',*[str(f) for f in Path('frontend/native/tests').glob('*.test.mjs')],'infra/cloudflare.test.mjs','infra/proxy.test.mjs'],[sys.executable,"-B","-m","pytest","-p","no:cacheprovider","-q","--tb=short","-rs","backend/tests","infra/test_cloudflare.py"]]:
 p=subprocess.run(cmd,env=env,capture_output=True,text=True,encoding='utf8',errors='replace')
 print(p.returncode,p.stdout[-850:],p.stderr[-130:],flush=True)
```

| Serie | Resultado obtenido | Alcance |
|---|---|---|
| Node, módulos nativos e infraestructura | 54 aprobadas, salida 0 | Contratos y lógica de cliente y proxy. Sin despliegue |
| pytest backend/tests e infra/test_cloudflare.py | 485 aprobadas, 3 omitidas, 7 advertencias en 70,85 s, salida 0 | Incluye test_ai75.py, test_arex_agent.py, test_consolidation_analytics.py, test_dashboard_intelligence.py y pruebas de privacidad |
| PostgreSQL | Omitidas en test_consolidation_postgres_integration.py, líneas 47, 290 y 665 | Requieren integración activada y usuarios de prueba autorizados. No se validaron RLS, migraciones ni recuperación reales aquí |

Se observó un aviso de compatibilidad futura de pandas asociado al cálculo de una ventana de fechas. Las pruebas auxiliares también mostraron un aviso de obsolescencia de Starlette TestClient con httpx. No se atribuyen las siete advertencias a una causa única.

### Repetición tras cambios locales de interfaz

Se repitió la orden Node anterior sobre el árbol actualizado. Pasaron 54 de 54 pruebas. Se repitió la orden Python con los destinos backend/tests/test_ai75.py e infra/test_cloudflare.py en el mismo entorno aislado. Pasaron 20 pruebas en 5,83 s, con una advertencia de Starlette. Estas 20 forman parte del conjunto anterior y no se suman al total. No se modificó el chat ni su CSS como parte de la auditoría. No se verificó con un proveedor real qué indica el estado de conexión.

## 2. Experimentos independientes

Los bloques siguientes corresponden a comprobaciones puntuales de esta revisión, fuera del recuento pytest. Se muestran como documentación reproducible. Ejecutar cada uno en un proceso nuevo, con el entorno limpio de la sección anterior, sin cargar .env y sin credenciales. Los dobles sustituyen solo los elementos señalados.

### E1 · Herramientas habilitadas y texto sin fundamento

Se sustituyó Chat.turn. No se abrieron conversaciones reales ni se llamó al proveedor. Se probó el generador de servicio directamente, sin pasar la API de autenticación. La publicación aquí es una referencia sintética. El caso prueba la selección de herramientas y el tránsito de texto, no la autorización de una publicación.

```python
from unittest.mock import patch
from backend.services.arex import stream_arex_response_with_tools as stream
from backend.services.arex_agent.context import Context
from backend.schemas.dashboard_intelligence import DashboardDefinition
from pydantic import ValidationError
def turn(self,allowed):
 print('allowed',len(allowed),sorted(allowed) if len(allowed)<6 else '')
 return 'Las ventas ascendieron a 999 USD.',[]
with patch('backend.services.arex_agent.transport.Chat.turn',turn):
 for pub,ds in [(None,None),({'model_id':'qa','version':1,'snapshot_sha256':'0'*64},None),(None,'demo')]:
  ctx=Context('qa',ds,None,'consolidacion',conversation_id='demo',publication=pub)
  print(list(stream('Calcula ventas',[],'fake','gpt-4o-mini',owner_id='qa',dataset_id=ds,company_id=None,context=ctx,provider='openai')))
for k in ['table','kpi','combo','heatmap','pie','line','matrix']:
 try:
  DashboardDefinition(widgets=[dict(title="X",query=dict(measure_ids=['m'],dimension_ids=['d'],visualization={'type':k}))])
  print(k,'ok')
 except ValidationError as e:print(k,[(x['loc'],x['type']) for x in e.errors()][:2])
```

- Conversación sin sesión ni publicación y con sección consolidacion → 1 herramienta, navegar.
- Con publicación → 4 herramientas, analizar_publicacion, catalogo_publicado, navegar y recursos_publicados.
- Con dataset sintético y sin publicación → 26 herramientas ofrecidas. La oferta no ejecuta esas herramientas.
- En los tres casos se emitió un evento text con «Las ventas ascendieron a 999 USD.» sin llamar al motor. Esto demuestra la ausencia de una exigencia de evidencia en esa rama. No mide la frecuencia de invenciones de ningún proveedor.
- El esquema aceptó table, kpi, line y matrix. Rechazó combo, heatmap y pie con literal_error. Es validación de estructura, sin afirmar que toda combinación de medidas sea ejecutable.

### E2 · Relaciones y contraste numérico

```python
from backend.tests.test_consolidation_analytics import _frames,_catalog,_relationship,_sources,run_query
from backend.services.consolidation.relationships import validate_key_relationship as check
from backend.services.consolidation.analytics.indicators import _TEMPLATES
import pandas as pd
from decimal import Decimal
print('template count',len(_TEMPLATES))
for a,b,card in [(list(range(6))*48,list(range(6)),'N:1'),([1,1,2,3],[1,2],'N:1'),([1,1,2],[1,2,2],'N:1'),([1,2],[1,2,2],'1:N')]:
 v=check(pd.DataFrame({'key':a}),['key'],pd.DataFrame({'key':b}),['key'],card)
 print({k:v.get(k) for k in ['valid','cardinality','source_duplicates','target_duplicates','matched_records','unmatched_records','risk_of_multiplication']},v['warnings'])
frames=_frames()
q=dict(measure_ids=['sales','margin','profit'],dimension_ids=['family'],fact_source_id='fact')
def compute(**kwargs):
 return run_query(catalog=_catalog(),relationships=[_relationship()],sources=_sources(),request={**q,**kwargs},source_loader=frames.get,owner_id='qa',company_id='qa_co',project_id='ia-audit',revision=1,use_cache=False)
tot=compute()['totals']
print(tot)
f=frames['fact']
net=f.Sales.sum()
gp=(f.Sales-f.Cost).sum()
assert (net,gp,gp/net)==(tot['Ventas'],tot['Margen bruto'],tot['Margen porcentual'])
b=f.loc[f.ProductID=='B','Sales']
for mode in ['general','filtered','parent']:
 r=compute(measure_ids=['sales'],dimension_ids=['family','date'],filters=[dict(dimension_id='family',operator='eq',value='B')],share_scope=mode)
 actual=sorted(row[r['share']['column']] for row in r['records'])
 expected=sorted(f'{Decimal(str(x))*100/Decimal(str(net if mode=="general" else b.sum())):.6f}' for x in b)
 print(mode,actual,expected,actual==expected)
 assert actual==expected
```

| Claves sintéticas | Observado | Interpretación |
|---|---|---|
| Seis valores repetidos 48 veces contra seis maestros | N:1 válida, 288 coincidencias, 282 repeticiones, riesgo falso | Advierte «duplicados» aunque la repetición sea propia de ventas. No demuestra duplicación de filas completas |
| [1,1,2,3] contra [1,2] | N:1 válida, 3 coincidencias, 1 huérfano, riesgo falso | Cobertura por filas 3/4 y por valores 2/3. Bloquear aceptación automática |
| [1,1,2] contra [1,2,2] | N:N inválida, riesgo verdadero | Sin incorporación automática al modelo |
| [1,2] contra [1,2,2] | 1:N válida, riesgo verdadero | El indicador depende del destino y de la orientación. Elegir el lado de los hechos antes de decidir |

Se contaron 57 plantillas. Sobre las cuatro filas del fixture se obtuvieron ventas 1.000, costos 870, beneficio 130 y margen 0,13. Pandas calculó el mismo total sobre la columna de ventas y la diferencia de importes. Para B con ventas 400 y 500 en dos fechas, el denominador general fue 1.000 y el filtrado y padre 900. Las participaciones respectivas coincidieron con Decimal a seis decimales. El caso con un único padre no separa los dos últimos ámbitos. test_consolidation_analytics.py:1019–1041 añade varios padres, paginación, subtotales y denominador cero.

### E3 · Misma consulta desde Dashboard y herramienta, dirección 1:1

El fixture de test_ai75.py:48–81 sustituye acceso a la publicación y sus fuentes. El esquema, la validación del plan, la ejecución pandas, el despacho por Plan y el cálculo de Dashboard son reales. La segunda parte reduce el caso a dos claves únicas por lado y cambia la orientación con el mismo filtro de familia.

```python
import pytest
from backend.tests import test_ai75 as fx
from backend.services import dashboard_intelligence as dashboard
from backend.services.arex_agent.orchestrator import Plan
from backend.schemas.dashboard_intelligence import DashboardDefinition
from backend.services.consolidation.analytics.engine import _unique_path
from backend.tests.test_consolidation_analytics import _frames,_catalog,_relationship,_sources,run_query
with pytest.MonkeyPatch.context() as mp:
 ctx=fx.ctx.__wrapped__(mp)
 pub=fx.publication.__wrapped__(ctx,mp)
 scope=(ctx.publication['model_id'],1,ctx.owner,None,ctx.publication['snapshot_sha256'])
 definition=DashboardDefinition.model_validate({"widgets":[{"widget_id":"ventas","title":"Ventas por familia","query":{"fact_source_id":"fact","dimension_ids":["family"],"measure_ids":["sales"],"visualization":{"type":"column","dimension_id":"family","measure_id":"sales"}}}],"layout":[{"widget_id":"ventas","x":0,"y":0,"width":6,"height":3}],"shared_filters":[]})
 verified=dashboard._validated_definition(*scope,definition.model_dump(mode='json'))
 query=verified['widgets'][0]['query']
 totals=dashboard.execute_published_query(*scope,query)['result']['totals']
 facts=Plan(ctx).run('analizar_publicacion',{'query':query})['facts']
 print('totals',totals,facts['totals'])
 assert totals==facts['totals']=={'Ventas':1000.0}
frames=_frames()
frames['fact']=frames['fact'].iloc[:2].copy()
frames['product']=frames['product'].iloc[:2].copy()
for s,t in [('fact','product'),('product','fact')]:
 rel=dict(_relationship(),source_id=s,target_id=t,cardinality='1:1')
 print(s,t,len(_unique_path('fact','product',[rel],{'fact':{'classification':'fact'},'product':{'classification':'dimension'}})))
 r=run_query(catalog=_catalog(),relationships=[rel],sources=_sources(),request=dict(measure_ids=['sales'],dimension_ids=['family'],fact_source_id='fact',filters=[dict(dimension_id='family',operator='eq',value='B')]),source_loader=frames.get,owner_id='qa',company_id='qa_co',project_id='ia-audit',revision=2,use_cache=False)
 print(r['totals'])
```

Ambas vías devolvieron ventas de 1.000. Comparten motor, por lo que la comprobación externa es E2. Con 1:1 y dirección single hubo un camino y ventas de 400 para B en **las dos orientaciones**. El Modelador dibuja una sola dirección de propagación para 1:1. La prueba identifica una discrepancia de semántica, sin demostrar una diferencia de importes en producción. Falta acordar la dirección normativa y repetir por API, persistencia y vista.

## 3. Qué falta para certificar

No se simuló una publicación autónoma exitosa. No existen todavía sus contratos. Faltan el flujo con usuario autenticado y DB de desarrollo, la persistencia real de una aprobación, audio con proveedor autorizado, pruebas de saturación y caída de réplica, reanudación y reconexión del navegador, auditoría de tráfico saliente y comparación de filtros y exportaciones del tablero final. Los ensayos no acreditan un SLA ni una precisión predictiva.
