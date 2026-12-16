"""Relaciones entre tablas: detección de llaves foráneas, relaciones manuales y uniones seguras.

* Las relaciones son diccionarios simples (se guardan con la persistencia de la app):

      {"esq_o", "tab_o", "cols_o"   tabla ORIGEN: la que contiene la llave (lado «muchos»)
       "esq_d", "tab_d", "cols_d"   tabla DESTINO: la referenciada (lado «uno»)
       "origen": "declarada" | "manual" | "sugerida", "card": "N:1" | "1:1" | "N:N", "nombre"}

* Las uniones (JOIN) se construyen con SQLAlchemy Core: nunca se concatena texto SQL, así que el
  resultado es siempre un único SELECT y los nombres se entrecomillan según el motor.
* Las funciones con lógica pura (sin base de datos) no importan SQLAlchemy hasta que lo necesitan.
"""
from __future__ import annotations

from decimal import Decimal

import pandas as pd

MAX_FILAS_UNION = 50_000

CARDINALIDADES = {
    "N:1": "Muchos a uno (la llave se repite en A y es única en B)",
    "1:1": "Uno a uno",
    "N:N": "Muchos a muchos",
}
# nombre visible -> (función SQL, sufijo de la columna resultante)
AGREGACIONES = {
    "Suma": ("sum", "suma"),
    "Promedio": ("avg", "prom"),
    "Mínimo": ("min", "min"),
    "Máximo": ("max", "max"),
    "Conteo": ("count", "cant"),
}
AGREGACIONES_TEXTO = ("Conteo", "Mínimo", "Máximo")  # las únicas válidas para columnas no numéricas
_TIPOS_NUMERICOS = ("INT", "NUMERIC", "DECIMAL", "FLOAT", "DOUBLE", "REAL", "MONEY", "NUMBER", "SERIAL")


# ============================================================================ lógica pura
def _esq(esquema: str | None) -> str | None:
    return esquema or None


def clave_tabla(esquema: str | None, tabla: str) -> str:
    return f"{esquema}.{tabla}" if esquema else tabla


def es_numerico(tipo: object) -> bool:
    t = str(tipo).upper()
    return any(x in t for x in _TIPOS_NUMERICOS)


def nueva_relacion(esq_o, tab_o, cols_o, esq_d, tab_d, cols_d, origen: str = "declarada",
                   cardinalidad: str = "N:1", nombre: str = "") -> dict:
    return {
        "esq_o": _esq(esq_o), "tab_o": tab_o, "cols_o": list(cols_o),
        "esq_d": _esq(esq_d), "tab_d": tab_d, "cols_d": list(cols_d),
        "origen": origen, "card": cardinalidad, "nombre": nombre or "",
    }


def firma(rel: dict) -> tuple:
    """Identifica una relación (para evitar duplicados)."""
    return (_esq(rel["esq_o"]), rel["tab_o"], tuple(c.lower() for c in rel["cols_o"]),
            _esq(rel["esq_d"]), rel["tab_d"], tuple(c.lower() for c in rel["cols_d"]))


def enlaces_de(tabla: str, esquema: str | None, relaciones: list[dict]) -> list[dict]:
    """Relaciones vistas desde ``tabla``.

    Cada enlace indica a qué otra tabla se llega, con qué columnas y si unir puede multiplicar filas:
    * ``depende_de``: ``tabla`` tiene la llave y apunta a otra (articulos → proveedores).
    * ``referenciada_por``: otra tabla apunta a ``tabla`` (articulos ← movimientos).
    """
    esquema = _esq(esquema)
    enlaces = []
    for r in relaciones:
        card = r.get("card", "N:1")
        if r["tab_o"] == tabla and _esq(r["esq_o"]) == esquema:
            enlaces.append({
                "rel": r, "sentido": "depende_de", "otra_esq": _esq(r["esq_d"]), "otra_tab": r["tab_d"],
                "cols_base": list(r["cols_o"]), "cols_otra": list(r["cols_d"]),
                "uno_a_muchos": card == "N:N",
            })
        if r["tab_d"] == tabla and _esq(r["esq_d"]) == esquema:
            enlaces.append({
                "rel": r, "sentido": "referenciada_por", "otra_esq": _esq(r["esq_o"]), "otra_tab": r["tab_o"],
                "cols_base": list(r["cols_d"]), "cols_otra": list(r["cols_o"]),
                "uno_a_muchos": card in ("N:1", "N:N"),
            })
    return enlaces


def etiqueta_enlace(e: dict) -> str:
    flecha = "→" if e["sentido"] == "depende_de" else "←"
    pares = ", ".join(f"{a} = {b}" for a, b in zip(e["cols_base"], e["cols_otra"]))
    marca = {"manual": " · manual", "sugerida": " · sugerida"}.get(e["rel"].get("origen"), "")
    return f"{flecha} {clave_tabla(e['otra_esq'], e['otra_tab'])}  ({pares}){marca}"


def nombres_unicos(nombres: list[str]) -> list[str]:
    vistos: dict[str, int] = {}
    salida = []
    for n in nombres:
        if n in vistos:
            vistos[n] += 1
            n = f"{n} ({vistos[n] + 1})"
        else:
            vistos[n] = 0
        salida.append(n)
    return salida


def valor_python(v):
    """Escalares de numpy/pandas -> tipos nativos que aceptan los controladores SQL. None si es nulo."""
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(v, "to_pydatetime"):
        return v.to_pydatetime()
    if hasattr(v, "item"):
        return v.item()
    return v


def _decimales_a_numero(df: pd.DataFrame) -> pd.DataFrame:
    for c in df.columns:
        if df[c].dtype == object:
            muestra = df[c].dropna().head(50)
            if len(muestra) and all(isinstance(v, Decimal) for v in muestra):
                df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def _nodo(esquema, tabla) -> tuple:
    return (_esq(esquema), tabla)


def vecindad(esquema: str | None, tabla: str, relaciones: list[dict], saltos: int = 1) -> tuple[set, list[dict]]:
    """Tablas alcanzables desde ``tabla`` en hasta ``saltos`` relaciones y las relaciones que las conectan."""
    alcanzadas = {_nodo(esquema, tabla)}
    frontera = set(alcanzadas)
    for _ in range(max(int(saltos), 0)):
        nuevas = set()
        for r in relaciones:
            o, d = _nodo(r["esq_o"], r["tab_o"]), _nodo(r["esq_d"], r["tab_d"])
            if o in frontera and d not in alcanzadas:
                nuevas.add(d)
            if d in frontera and o not in alcanzadas:
                nuevas.add(o)
        if not nuevas:
            break
        alcanzadas |= nuevas
        frontera = nuevas
    visibles = [r for r in relaciones
                if _nodo(r["esq_o"], r["tab_o"]) in alcanzadas and _nodo(r["esq_d"], r["tab_d"]) in alcanzadas]
    return alcanzadas, visibles


def dot_relaciones(relaciones: list[dict], foco: tuple | None = None) -> str:
    """Diagrama en formato DOT (lo dibuja ``st.graphviz_chart``). Flecha: tabla con la llave → tabla referenciada."""
    def esc(texto: object) -> str:
        return str(texto).replace("\\", "\\\\").replace('"', '\\"')

    nodos = {}
    for r in relaciones:
        nodos[_nodo(r["esq_o"], r["tab_o"])] = clave_tabla(r["esq_o"], r["tab_o"])
        nodos[_nodo(r["esq_d"], r["tab_d"])] = clave_tabla(r["esq_d"], r["tab_d"])
    foco_n = _nodo(*foco) if foco else None
    lineas = [
        "digraph relaciones {",
        'rankdir=LR; graph [bgcolor="transparent", pad="0.2", nodesep="0.35", ranksep="0.9"];',
        'node [shape=box, style="rounded,filled", fillcolor="#EEF2FF", color="#6366F1", '
        'fontname="Helvetica", fontsize=11, margin="0.18,0.08"];',
        'edge [color="#64748B", fontname="Helvetica", fontsize=9, arrowsize=0.7];',
    ]
    for nodo, nombre in sorted(nodos.items(), key=lambda kv: kv[1].lower()):
        extra = ' fillcolor="#4F46E5", fontcolor="white", color="#312E81"' if nodo == foco_n else ""
        lineas.append(f'"{esc(nombre)}" [label="{esc(nombre)}"{extra}];')
    for r in relaciones:
        etiqueta = ", ".join(f"{a} = {b}" for a, b in zip(r["cols_o"], r["cols_d"]))
        estilo = ", style=dashed" if r.get("origen") != "declarada" else ""
        lineas.append(f'"{esc(clave_tabla(r["esq_o"], r["tab_o"]))}" -> "{esc(clave_tabla(r["esq_d"], r["tab_d"]))}" '
                      f'[label="{esc(etiqueta)}"{estilo}];')
    lineas.append("}")
    return "\n".join(lineas)


# ============================================================================ detección
def esquema_defecto(engine) -> str | None:
    try:
        from sqlalchemy import inspect
        return inspect(engine).default_schema_name
    except Exception:
        return None


def detectar_relaciones(engine, esquema: str | None = None) -> list[dict]:
    """Lee las llaves foráneas declaradas en la base (un solo recorrido por el catálogo cuando el motor lo permite)."""
    from sqlalchemy import inspect

    insp = inspect(engine)
    defecto = insp.default_schema_name

    def norm(s):
        return None if (s is None or s == defecto) else s

    try:
        por_tabla = {t: fks for (_, t), fks in insp.get_multi_foreign_keys(schema=esquema).items()}
    except Exception:  # motor o versión sin lectura masiva: se recorre tabla por tabla
        por_tabla = {t: insp.get_foreign_keys(t, schema=esquema) for t in insp.get_table_names(schema=esquema)}

    relaciones, vistas = [], set()
    for tabla, fks in por_tabla.items():
        for fk in fks or []:
            if not fk.get("constrained_columns") or not fk.get("referred_table"):
                continue
            destino = fk.get("referred_schema") or esquema
            rel = nueva_relacion(norm(esquema), tabla, fk["constrained_columns"], norm(destino),
                                 fk["referred_table"], fk["referred_columns"], "declarada", "N:1",
                                 fk.get("name") or "")
            if firma(rel) not in vistas:
                vistas.add(firma(rel))
                relaciones.append(rel)
    return sorted(relaciones, key=lambda r: (r["tab_o"].lower(), r["tab_d"].lower()))


def sugerir_relaciones(engine, esquema: str | None = None, existentes: list[dict] | None = None) -> list[dict]:
    """Para bases sin llaves declaradas: propone A.x → B.x cuando x es la llave primaria (de una sola columna) de B."""
    from sqlalchemy import inspect

    insp = inspect(engine)
    defecto = insp.default_schema_name

    def norm(s):
        return None if (s is None or s == defecto) else s

    columnas = insp.get_multi_columns(schema=esquema)
    llaves = insp.get_multi_pk_constraint(schema=esquema)
    nombres = {k: {c["name"].lower(): c["name"] for c in cols} for k, cols in columnas.items()}
    conocidas = {firma(r) for r in (existentes or [])}
    sugeridas = []
    for (esq_b, tab_b), pk in llaves.items():
        cp = (pk or {}).get("constrained_columns") or []
        if len(cp) != 1 or cp[0].lower() in ("id", "uuid", "guid"):
            continue  # una llave genérica «id» coincidiría con todo
        x = cp[0]
        for (esq_a, tab_a), cols in nombres.items():
            if (esq_a, tab_a) == (esq_b, tab_b) or x.lower() not in cols:
                continue
            pk_a = ((llaves.get((esq_a, tab_a)) or {}).get("constrained_columns") or [])
            card = "1:1" if [c.lower() for c in pk_a] == [x.lower()] else "N:1"
            rel = nueva_relacion(norm(esq_a), tab_a, [cols[x.lower()]], norm(esq_b), tab_b, [x], "sugerida", card)
            if firma(rel) not in conocidas:
                sugeridas.append(rel)
    return sorted(sugeridas, key=lambda r: (r["tab_d"].lower(), r["tab_o"].lower()))[:200]


# ============================================================================ SQL con SQLAlchemy Core
def _reflejar(engine, tabla: str, esquema: str | None, memoria: dict):
    clave = (_esq(esquema), tabla)
    if clave not in memoria:
        from sqlalchemy import MetaData, Table
        memoria[clave] = Table(tabla, MetaData(), schema=esquema, autoload_with=engine)
    return memoria[clave]


def _familia(col) -> object:
    from sqlalchemy import Date, DateTime, Integer, Numeric, String
    afinidad = getattr(getattr(col, "type", None), "_type_affinity", None)
    if afinidad is None:
        return None
    for nombre, clases in (("num", (Integer, Numeric)), ("txt", (String,)), ("fecha", (Date, DateTime))):
        try:
            if issubclass(afinidad, clases):
                return nombre
        except TypeError:
            pass
    return afinidad


def _cond(a, b):
    """a = b; si las columnas son de familias distintas (p. ej. entero vs texto) se comparan como texto."""
    from sqlalchemy import String, cast
    fa, fb = _familia(a), _familia(b)
    if fa is not None and fb is not None and fa != fb:
        return cast(a, String(4000)) == cast(b, String(4000))
    return a == b


def _igual(col, valor):
    """col = valor tolerando diferencias de tipo (texto vs número)."""
    from sqlalchemy import String, cast
    fam = _familia(col)
    if isinstance(valor, str):
        if fam == "num":
            try:
                numero = Decimal(valor.strip())
                if not numero.is_finite():
                    raise ValueError("El valor no es un número finito.")
                if abs(numero.adjusted()) > 128:
                    raise ValueError("El valor numérico supera el rango seguro de comparación.")
                return col == (int(numero) if numero == numero.to_integral_value() else numero)
            except (ArithmeticError, ValueError):
                return cast(col, String(4000)) == valor
        return col == valor if fam in ("txt", None) else cast(col, String(4000)) == valor
    if fam == "txt":
        return col == str(valor)
    return col == valor


def consultar_exacto(engine, tabla: str, esquema: str | None = None, filtros: dict | None = None,
                     limite: int = 500, memoria: dict | None = None) -> pd.DataFrame:
    """Filas de una tabla cuyas columnas son IGUALES a los valores dados (navegación entre tablas)."""
    from sqlalchemy import and_, select

    t = _reflejar(engine, tabla, esquema, memoria if memoria is not None else {})
    stmt = select(*t.columns)
    condiciones = []
    for col, valor in (filtros or {}).items():
        if col not in t.c:
            raise ValueError(f"La columna «{col}» no existe en {tabla}.")
        condiciones.append(_igual(t.c[col], valor))
    if condiciones:
        stmt = stmt.where(and_(*condiciones))
    with engine.connect() as conn:
        return _decimales_a_numero(pd.read_sql(stmt.limit(int(limite)), conn))


def construir_union(engine, base: dict, uniones: list[dict], limite: int | None = None,
                    memoria: dict | None = None):
    """Arma el SELECT con las uniones pedidas. Devuelve ``(sentencia, nombres_de_columna)``.

    ``base``: ``{"esquema", "tabla", "columnas": [...]}``
    ``uniones``: ``[{"otra_esq", "otra_tab", "cols_base", "cols_otra", "tipo": "left"|"inner",
                    "columnas": [...], "agregar": {columna: "Suma"|...} | None}]``

    En SQL se usan alias cortos (c0, c1…) para evitar el límite de longitud de identificadores de cada motor;
    los nombres legibles se aplican después al DataFrame.
    """
    from sqlalchemy import and_, func, select

    memoria = memoria if memoria is not None else {}
    t_base = _reflejar(engine, base["tabla"], base.get("esquema"), memoria)
    for c in base["columnas"]:
        if c not in t_base.c:
            raise ValueError(f"La columna «{c}» no existe en {base['tabla']}.")

    columnas_sql, nombres = [], []
    for c in base["columnas"]:
        columnas_sql.append(t_base.c[c].label(f"c{len(columnas_sql)}"))
        nombres.append(c)

    origen = t_base
    for i, u in enumerate(uniones):
        if not u["columnas"]:
            continue
        otra = _reflejar(engine, u["otra_tab"], u.get("otra_esq"), memoria).alias(f"o{i}")
        for c in list(u["cols_otra"]) + list(u["columnas"]):
            if c not in otra.c:
                raise ValueError(f"La columna «{c}» no existe en {u['otra_tab']}.")
        externa = u["tipo"] == "left"

        if u.get("agregar"):
            llaves = [otra.c[c].label(f"k{n}") for n, c in enumerate(u["cols_otra"])]
            agregadas = []
            for j, c in enumerate(u["columnas"]):
                funcion, sufijo = AGREGACIONES[u["agregar"].get(c, "Conteo")]
                agregadas.append(getattr(func, funcion)(otra.c[c]).label(f"a{j}"))
                nombres.append(f"{u['otra_tab']}_{c}_{sufijo}")
            sub = select(*llaves, *agregadas).group_by(*[otra.c[c] for c in u["cols_otra"]]).subquery(f"s{i}")
            cond = and_(*[_cond(t_base.c[b], sub.c[f"k{n}"]) for n, b in enumerate(u["cols_base"])])
            origen = origen.join(sub, cond, isouter=externa)
            columnas_sql += [sub.c[f"a{j}"].label(f"c{len(columnas_sql) + j}") for j in range(len(agregadas))]
        else:
            cond = and_(*[_cond(t_base.c[b], otra.c[o]) for b, o in zip(u["cols_base"], u["cols_otra"])])
            origen = origen.join(otra, cond, isouter=externa)
            for c in u["columnas"]:
                columnas_sql.append(otra.c[c].label(f"c{len(columnas_sql)}"))
                nombres.append(f"{u['otra_tab']}_{c}")

    if not columnas_sql:
        raise ValueError("Selecciona al menos una columna.")
    stmt = select(*columnas_sql).select_from(origen)
    if limite:
        stmt = stmt.limit(int(limite))
    return stmt, nombres_unicos(nombres)


def contar_union(engine, base: dict, uniones: list[dict], memoria: dict | None = None) -> int:
    """Filas que devolvería la unión completa (sin límite)."""
    from sqlalchemy import func, select

    stmt, _ = construir_union(engine, base, uniones, None, memoria)
    with engine.connect() as conn:
        return int(conn.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())


def ejecutar_union(engine, base: dict, uniones: list[dict], limite: int = MAX_FILAS_UNION,
                   memoria: dict | None = None) -> pd.DataFrame:
    stmt, nombres = construir_union(engine, base, uniones, min(int(limite), MAX_FILAS_UNION), memoria)
    with engine.connect().execution_options(stream_results=True) as conn:
        df = pd.read_sql(stmt, conn)
    df.columns = nombres
    return _decimales_a_numero(df)


def sql_union(engine, base: dict, uniones: list[dict], limite: int | None = None,
              memoria: dict | None = None) -> str:
    """Texto del SELECT generado (solo para mostrarlo al usuario)."""
    stmt, _ = construir_union(engine, base, uniones, limite, memoria)
    try:
        return str(stmt.compile(engine, compile_kwargs={"literal_binds": True}))
    except Exception:
        return str(stmt.compile(engine))

# ============================================================================ integración encadenada

def buscar_ruta(esquema_base: str | None, tabla_base: str, esquema_objetivo: str | None,
                tabla_objetivo: str, relaciones: list[dict], max_saltos: int = 8) -> list[dict] | None:
    """Encuentra por BFS la ruta más corta entre dos tablas dentro de una misma conexión."""
    from collections import deque

    inicio = _nodo(esquema_base, tabla_base)
    fin = _nodo(esquema_objetivo, tabla_objetivo)
    if inicio == fin:
        return []
    cola = deque([(inicio, [])])
    visitados = {inicio}
    while cola:
        actual, camino = cola.popleft()
        if len(camino) >= max_saltos:
            continue
        for rel in relaciones:
            origen = _nodo(rel.get("esq_o"), rel["tab_o"])
            destino = _nodo(rel.get("esq_d"), rel["tab_d"])
            if actual == origen:
                siguiente, sentido = destino, "od"
            elif actual == destino:
                siguiente, sentido = origen, "do"
            else:
                continue
            if siguiente in visitados:
                continue
            paso = {"rel": rel, "desde": actual, "hasta": siguiente, "sentido": sentido}
            nuevo = camino + [paso]
            if siguiente == fin:
                return nuevo
            visitados.add(siguiente)
            cola.append((siguiente, nuevo))
    return None


def construir_union_encadenada(engine, base: dict, destinos: list[dict], relaciones: list[dict],
                               limite: int | None = None, memoria: dict | None = None):
    """Construye un SELECT multitabla usando rutas automáticas y relaciones intermedias.

    Cada destino contiene esquema, tabla, columnas y opcionalmente tipo (left/inner).
    Todas las tablas deben pertenecer a la misma conexión SQLAlchemy.
    """
    from sqlalchemy import and_, select

    memoria = memoria if memoria is not None else {}
    nodo_base = _nodo(base.get("esquema"), base["tabla"])
    tablas_alias = {nodo_base: _reflejar(engine, base["tabla"], base.get("esquema"), memoria).alias("t0")}
    pasos = []
    nodos_planificados = {nodo_base}
    for destino in destinos:
        nodo = _nodo(destino.get("esquema"), destino["tabla"])
        ruta = buscar_ruta(*nodo_base, *nodo, relaciones)
        if ruta is None:
            raise ValueError(f"No existe una ruta de relaciones entre {base['tabla']} y {destino['tabla']}.")
        for paso in ruta:
            if paso["hasta"] not in nodos_planificados:
                pasos.append(paso)
                nodos_planificados.add(paso["hasta"])
    origen = tablas_alias[nodo_base]
    for i, paso in enumerate(pasos, start=1):
        rel = paso["rel"]
        anterior, siguiente = paso["desde"], paso["hasta"]
        if siguiente in tablas_alias:
            continue
        alias = _reflejar(engine, siguiente[1], siguiente[0], memoria).alias(f"t{i}")
        tablas_alias[siguiente] = alias
        tabla_anterior = tablas_alias[anterior]
        if paso["sentido"] == "od":
            cols_a, cols_b = rel["cols_o"], rel["cols_d"]
        else:
            cols_a, cols_b = rel["cols_d"], rel["cols_o"]
        cond = and_(*[_cond(tabla_anterior.c[a], alias.c[b]) for a, b in zip(cols_a, cols_b)])
        tipo = next((d.get("tipo", "left") for d in destinos if _nodo(d.get("esquema"), d["tabla"]) == siguiente), "left")
        origen = origen.join(alias, cond, isouter=(tipo == "left"))

    base_alias = tablas_alias[nodo_base]
    seleccion, nombres = [], []
    for col in base.get("columnas", []):
        if col not in base_alias.c:
            raise ValueError(f"La columna «{col}» no existe en {base['tabla']}.")
        seleccion.append(base_alias.c[col].label(f"c{len(seleccion)}")); nombres.append(col)
    for destino in destinos:
        nodo = _nodo(destino.get("esquema"), destino["tabla"])
        alias = tablas_alias[nodo]
        for col in destino.get("columnas", []):
            if col not in alias.c:
                raise ValueError(f"La columna «{col}» no existe en {destino['tabla']}.")
            seleccion.append(alias.c[col].label(f"c{len(seleccion)}"))
            nombres.append(f"{destino['tabla']}_{col}")
    if not seleccion:
        raise ValueError("Selecciona al menos una columna.")
    stmt = select(*seleccion).select_from(origen)
    if limite:
        stmt = stmt.limit(int(limite))
    return stmt, nombres_unicos(nombres)


def ejecutar_union_encadenada(engine, base: dict, destinos: list[dict], relaciones: list[dict],
                              limite: int = MAX_FILAS_UNION, memoria: dict | None = None) -> pd.DataFrame:
    stmt, nombres = construir_union_encadenada(engine, base, destinos, relaciones,
                                                min(int(limite), MAX_FILAS_UNION), memoria)
    with engine.connect().execution_options(stream_results=True) as conn:
        df = pd.read_sql(stmt, conn)
    df.columns = nombres
    return _decimales_a_numero(df)


def sql_union_encadenada(engine, base: dict, destinos: list[dict], relaciones: list[dict],
                         limite: int | None = None, memoria: dict | None = None) -> str:
    stmt, _ = construir_union_encadenada(engine, base, destinos, relaciones, limite, memoria)
    try:
        return str(stmt.compile(engine, compile_kwargs={"literal_binds": True}))
    except Exception:
        return str(stmt.compile(engine))
