from uuid import uuid4
from time import perf_counter

import pandas as pd
import pytest

from backend.schemas.projected import ProjectedCalculateRequest
from backend.services import projected_procurement as sources, procurement_context as context
from backend.services.projected import calculate_projected, validate_projected_source
from backend.services.projected_sessions import get_projected_result, delete_projected_result
from core.proyectado import calcular_proyectado, ajustar_lote_pedido


@pytest.fixture
def scenario(monkeypatch):
    sku = "000-A/1"
    frames = {
        "base": pd.DataFrame(dict(codigo=[sku]*3, almacen=["A", "B", "B"], stock=[2, 3, 900],
                                  fecha_snapshot=["2026-03-31", "2026-03-31", "2026-01-31"])),
        "articulos": pd.DataFrame([dict(codigo=sku, maestro="M-001", identidad="confirmed", proveedor="P01",
                                        familia="Grupo", marca="Marca A", costo=2, unidad="ud")]),
        "proveedores": pd.DataFrame([dict(proveedor="P01", nombre="Proveedor", min_pedido_proveedor=40,
                                          multiplo_proveedor=6, leadtime=10)]),
        "ventas": pd.DataFrame(dict(codigo=[sku]*4, fecha=["2026-01-10", "2026-02-20", "2026-03-01", "2026-03-04"],
                                    cantidad=[30, 30, 34, 4], tipo=["venta"]*3 + ["devolucion"])),
        "ordenes": pd.DataFrame(dict(codigo=[sku]*2, orden=["P-1", "P-2"], linea=["01", "01"],
                                     ordenada=[11, 50], recibida=[4, 0], estado=["parcial", "cancelada"])),
        "envios": pd.DataFrame([dict(codigo=sku, orden="P-1", linea="01", transito=5)]),
    }
    ids = {k: str(uuid4()) for k in frames}
    feeds = {k: dict(source_id=ids[k], fields={c: c for c in v}) for k, v in frames.items() if k != "base"}
    request = ProjectedCalculateRequest(
        source_type="published_model", source_id=ids["base"], model_id=uuid4(), model_version=1,
        expected_snapshot_sha256="a"*64, mapping={k: k for k in frames["base"]}, confirmar_diagnostico=True,
        config=dict(feeds=feeds, unidad="ud", moneda="USD", hist=3, fecha_corte="2026-03-31",
                    confirmar_granularidad_aditiva=True, politica_snapshot="exact_cutoff"))
    def load(model, version, sid, owner, company, digest):
        assert version == 1 and digest == "a"*64
        frame = frames[next(k for k in ids if ids[k] == sid)]
        return frame, {}, dict(model_version=version)
    for module in (sources, context):
        monkeypatch.setattr(module, "_load_published_source", load)
    return request, frames


def test_enterprise_equivalent(scenario):
    request, frames = scenario
    before = {k: v.copy() for k, v in frames.items()}
    owner = str(uuid4())
    start = perf_counter()
    payload = calculate_projected(request, owner)
    print("Integration ms", round(1000*(perf_counter()-start), 1))
    try:
        result = get_projected_result(payload["result_id"], owner).dataframe
        row = result.iloc[0]
        assert row["Código"] == "000-A/1" and row.maestro == "M-001"
        assert row["Stock actual"] == 5 and row["Disponibilidad proyectada"] == 12
        assert row["Venta promedio mensual"] == 30 and row["Necesidad antes de múltiplos"] == 30
        assert row["Sugerido original"] == 42 and row["Inversión sugerida (USD)"] == 84
        assert ajustar_lote_pedido(result, {}, pd.Series([43]))[0] == 48
        assert payload["planning_diagnostics"]["returns"] == 1
        flat = pd.DataFrame([dict(codigo="000-A/1", stock=5, transito=5, pendiente_despacho=2,
                                  min_pedido_proveedor=40, multiplo_proveedor=6, leadtime=10,
                                  M3=30, M2=30, M1=30)])
        traditional = calcular_proyectado(flat, {c: c for c in flat}, request.config.model_dump())
        for col in ["Disponibilidad proyectada", "Necesidad antes de múltiplos", "Sugerido de compra", "Tendencia"]:
            pd.testing.assert_series_equal(result[col], traditional[col], check_dtype=False)
        for k in frames:
            pd.testing.assert_frame_equal(before[k], frames[k])
    finally:
        delete_projected_result(payload["result_id"], owner)


@pytest.mark.parametrize("role,key,value", [
    ("articulos", "unidad", "kg"), ("articulos", "identidad", "candidate"),
    ("articulos", "identidad", "equivalencia comercial"), ("base", "fecha_snapshot", "2026-02-28"),
    ("envios", "transito", 8), ("envios", "orden", "P-2"), ("ordenes", "recibida", 12),
    ("ventas", "fecha", "XYZ"), ("base", "stock", -1), ("ventas", "codigo", "otro"),
])
def test_reject_incompatible(scenario, role, key, value):
    req, frames = scenario
    frames[role].loc[0, key] = value
    with pytest.raises(sources.ProcurementSourceError):
        validate_projected_source(req, "test")


def test_duplicate_order(scenario):
    req, frames = scenario
    frames["ordenes"].loc[1, "orden"] = "P-1"
    with pytest.raises(ValueError, match="duplicada"):
        validate_projected_source(req, "test")


def test_missing_is_not_zero(scenario):
    req, frames = scenario
    frames["ventas"] = frames["ventas"].iloc[1:]
    validation = validate_projected_source(req, "test")
    assert not validation["valid"]
    assert validation["model"]["planning_diagnostics"]["missing_periods"] == 1


def test_inherited_oldest_window_and_negative_net():
    raw = pd.DataFrame([dict(codigo="01", stock=0, M4=3, M3=-1, M2=6, M1=100)])
    row = calcular_proyectado(raw, {"codigo": "codigo", "stock": "stock"}, {"hist": 3}).iloc[0]
    assert row["Venta promedio mensual"] == 3


def test_published_master_evidence():
    raw = pd.DataFrame([dict(master_id="M01", mdm_domain_id="dom", mdm_revision=5,
                             mdm_status="active", mdm_attribute_provenance="{}")])
    part = pd.DataFrame([dict(codigo="00001")])
    trace = {"mdm_reference": {"domain_id": "dom"}}
    context.published_master(raw, part, trace, "articulos")
    assert part.loc[0, "maestro"] == "M01" and part.loc[0, "codigo"] == "00001"
    raw.loc[0, "mdm_status"] = "candidate"
    with pytest.raises(ValueError):
        context.published_master(raw, part, trace, "articulos")
