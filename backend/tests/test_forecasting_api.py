import pandas as pd
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.routes.forecasting import router as forecasting_router
from backend.security import get_current_user
from backend.services.data_sessions import create_data_session, delete_data_session

app = FastAPI()
app.include_router(forecasting_router, prefix="/api/v1")


def _forecast_mapping() -> dict[str, str | None]:
    return {
        "codigo": "SKU",
        "descripcion": "Descripción",
        "grupo": "Familia",
        "marca": "Marca",
        "fecha_venta": None,
        "unidades_venta": None,
        "ventas_ultimo": None,
        "ventas_actual": None,
    }


def _product_frame(missing_period: bool = False) -> pd.DataFrame:
    rows = []
    for code, description, family, brand, multiplier in (
        ("A-1", "Filtro principal", "Filtros", "Marca A", 1),
        ("A-1", "Duplicado inconsistente", "Filtros", "Marca A", 100),
        ("B-1", "Filtro secundario", "Filtros", "Marca A", 2),
    ):
        row = {"SKU": code, "Descripción": description, "Familia": family, "Marca": brand}
        for month in range(12, 0, -1):
            row[f"M.{month}"] = (13 - month) * multiplier
        rows.append(row)
    dataframe = pd.DataFrame(rows)
    if missing_period:
        dataframe.loc[0, "M.11"] = None
        dataframe["M.11"] = dataframe["M.11"].astype("Int64")
    return dataframe


def test_forecast_routes_require_authenticated_session() -> None:
    response = TestClient(app).post(
        "/api/v1/dashboard/forecast/search",
        json={"dataset_id": "missing", "level": "codigo", "query": "A-1"},
    )

    assert response.status_code == 401


def test_arex_interpretation_reports_when_gemini_is_not_configured(monkeypatch) -> None:
    owner_id = "forecast-arex-unconfigured"
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": "forecast@example.com"}
    monkeypatch.setattr("backend.api.routes.forecasting.get_gemini_api_key", lambda: "")
    dataset_id = create_data_session(owner_id, "ventas.csv", _product_frame().iloc[[0]])
    try:
        response = TestClient(app).post(
            "/api/v1/dashboard/forecast/interpretation",
            json={
                "dataset_id": dataset_id,
                "mapping": _forecast_mapping(),
                "level": "codigo",
                "selection": "A-1",
            },
        )
    finally:
        delete_data_session(dataset_id, owner_id)
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 503
    assert "no está configurado" in response.json()["detail"]


def test_search_and_family_forecast_deduplicate_product_codes() -> None:
    owner_id = "forecast-family-user"
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": "forecast@example.com"}
    dataset_id = create_data_session(owner_id, "ventas.csv", _product_frame())
    client = TestClient(app)
    try:
        search = client.post(
            "/api/v1/dashboard/forecast/search",
            json={"dataset_id": dataset_id, "mapping": _forecast_mapping(), "level": "familia", "query": "filt"},
        )
        code_search = client.post(
            "/api/v1/dashboard/forecast/search",
            json={"dataset_id": dataset_id, "mapping": _forecast_mapping(), "level": "codigo", "query": "principal"},
        )
        missing_code_search = client.post(
            "/api/v1/dashboard/forecast/search",
            json={"dataset_id": dataset_id, "mapping": _forecast_mapping(), "level": "codigo", "query": "does-not-exist"},
        )
        brand_search = client.post(
            "/api/v1/dashboard/forecast/search",
            json={"dataset_id": dataset_id, "mapping": _forecast_mapping(), "level": "marca", "query": "marca"},
        )
        analysis = client.post(
            "/api/v1/dashboard/forecast",
            json={
                "dataset_id": dataset_id,
                "mapping": _forecast_mapping(),
                "level": "familia",
                "selection": "Filtros",
                "method": "sma",
                "window": 3,
                "horizon": 1,
            },
        )
        analysis_two_periods = client.post(
            "/api/v1/dashboard/forecast",
            json={
                "dataset_id": dataset_id,
                "mapping": _forecast_mapping(),
                "level": "familia",
                "selection": "Filtros",
                "method": "sma",
                "window": 3,
                "horizon": 2,
            },
        )
        code_analysis = client.post(
            "/api/v1/dashboard/forecast",
            json={
                "dataset_id": dataset_id,
                "mapping": _forecast_mapping(),
                "level": "codigo",
                "selection": "A-1",
                "method": "sma",
                "window": 3,
            },
        )
        brand_analysis = client.post(
            "/api/v1/dashboard/forecast",
            json={
                "dataset_id": dataset_id,
                "mapping": _forecast_mapping(),
                "level": "marca",
                "selection": "Marca A",
                "method": "sma",
                "window": 3,
            },
        )
    finally:
        delete_data_session(dataset_id, owner_id)
        app.dependency_overrides.pop(get_current_user, None)

    assert search.status_code == 200, search.text
    assert search.json()["results"] == [{"value": "Filtros", "label": "Filtros"}]
    assert code_search.status_code == 200, code_search.text
    assert code_search.json()["results"][0]["code"] == "A-1"
    assert missing_code_search.status_code == 200
    assert missing_code_search.json()["results"] == []
    assert brand_search.status_code == 200, brand_search.text
    assert brand_search.json()["results"] == [{"value": "Marca A", "label": "Marca A"}]
    assert analysis.status_code == 200, analysis.text
    payload = analysis.json()
    assert payload["product_count"] == 2
    assert payload["history"][0]["period"] == "M.12"
    assert payload["history"][0]["value"] == 3
    assert payload["history"][0]["type"] == "real"
    assert payload["history"][-1]["period"] == "M.1"
    assert payload["forecast"][0]["value"] == 33
    assert len(payload["forecast"]) == 1
    assert payload["horizon"] == 1
    assert payload["kpis"]["ventas_12_periodos"] == 234
    assert payload["kpis"]["pronostico_proximo_mes"] == 33
    assert payload["kpis"]["demanda_60_dias"] == 66
    assert payload["kpis"]["demanda_90_dias"] == 99
    assert payload["kpis"]["mae_validacion"] is not None
    assert payload["kpis"]["precision_wape"] is not None
    assert payload["kpis"]["forecast_bias"] is not None
    assert analysis_two_periods.status_code == 200, analysis_two_periods.text
    assert len(analysis_two_periods.json()["forecast"]) == 2
    assert analysis_two_periods.json()["horizon"] == 2
    assert payload["selected_method"] == "sma"
    assert payload["history"][-1]["forecast"] == 30
    assert payload["history"][-1]["difference"] == -6
    assert any("filas repetidas" in warning for warning in payload["warnings"])
    assert code_analysis.status_code == 200, code_analysis.text
    assert code_analysis.json()["product_count"] == 1
    assert code_analysis.json()["history"][0]["value"] == 101
    assert brand_analysis.status_code == 200, brand_analysis.text
    assert brand_analysis.json()["product_count"] == 2
    assert brand_analysis.json()["history"][0]["value"] == 3


def test_forecast_does_not_impute_missing_months() -> None:
    owner_id = "forecast-missing-user"
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": "forecast@example.com"}
    dataset_id = create_data_session(owner_id, "ventas.csv", _product_frame(missing_period=True).iloc[[0]])
    try:
        response = TestClient(app).post(
            "/api/v1/dashboard/forecast",
            json={
                "dataset_id": dataset_id,
                "mapping": _forecast_mapping(),
                "level": "codigo",
                "selection": "A-1",
                "method": "sma",
            },
        )
    finally:
        delete_data_session(dataset_id, owner_id)
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["forecast"] == []
    assert payload["history"][1]["value"] is None
    assert payload["kpis"]["ventas_12_periodos"] is None
    assert payload["kpis"]["promedio_mensual"] is None
    assert "periodos faltantes" in payload["forecast_error"]


def test_forecast_uses_twelve_sales_columns_even_with_dates_and_mixed_order() -> None:
    owner_id = "forecast-months"
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id}
    row = {f"M.{month}": 12 - month for month in (1, 10, 11, 12, 2, 3, 4, 5, 6, 7, 8, 9)}
    row.update({"SKU": "A", "M.13": 999, "Fecha de venta": "2025-01-01", "Unidades vendidas": 888})
    frame = pd.DataFrame([row])
    frame.insert(1, "Stock", 777)
    dataset_id = create_data_session(owner_id, "mixed.csv", frame)
    try:
        response = TestClient(app).post("/api/v1/dashboard/forecast", json={
            "dataset_id": dataset_id, "level": "codigo", "selection": "A", "method": "sma",
            "mapping": {"codigo": "SKU", "ventas_ultimo": "M.12", "ventas_actual": "M.1"},
        })
    finally:
        delete_data_session(dataset_id, owner_id)
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert [point["value"] for point in payload["history"]] == list(range(12))
    assert payload["kpis"]["ventas_12_periodos"] == 66
    assert payload["kpis"]["promedio_mensual"] == 5.5
    assert payload["kpis"]["menor_venta"] == 0
    assert payload["kpis"]["mayor_venta"] == 11
    assert payload["kpis"]["pronostico_proximo_mes"] == 5.5
    assert payload["kpis"]["demanda_90_dias"] == 16.5


def test_family_forecast_uses_calendar_dates_and_keeps_transaction_rows() -> None:
    owner_id = "forecast-dated-family-user"
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": "forecast@example.com"}
    rows = []
    for month in range(1, 7):
        for code, units in (("A-1", month), ("B-1", month + 2)):
            rows.append({
                "SKU": code,
                "Descripción": f"Filtro {code}",
                "Familia": "Filtros",
                "Marca": "Marca A",
                "Fecha de venta": pd.Timestamp(2025, month, 5),
                "Unidades vendidas": units,
            })
    dataset_id = create_data_session(owner_id, "ventas-fechadas.csv", pd.DataFrame(rows))
    mapping = _forecast_mapping() | {
        "fecha_venta": "Fecha de venta",
        "unidades_venta": "Unidades vendidas",
    }
    try:
        response = TestClient(app).post(
            "/api/v1/dashboard/forecast",
            json={
                "dataset_id": dataset_id,
                "mapping": mapping,
                "level": "familia",
                "selection": "Filtros",
                "method": "sma",
                "window": 3,
            },
        )
    finally:
        delete_data_session(dataset_id, owner_id)
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["history_source"] == "fechas de venta"
    assert payload["product_count"] == 2
    assert payload["history"][0]["period"] == "2025-01"
    assert payload["history"][0]["value"] == 4
    assert payload["history"][0]["type"] == "real"
    assert payload["forecast"][0]["value"] == 12


def test_forecast_session_is_isolated_by_authenticated_owner() -> None:
    owner_id = "forecast-owner"
    dataset_id = create_data_session(owner_id, "ventas.csv", _product_frame().iloc[[0]])
    app.dependency_overrides[get_current_user] = lambda: {"id": "different-owner", "email": "other@example.com"}
    try:
        response = TestClient(app).post(
            "/api/v1/dashboard/forecast",
            json={
                "dataset_id": dataset_id,
                "mapping": _forecast_mapping(),
                "level": "codigo",
                "selection": "A-1",
            },
        )
    finally:
        delete_data_session(dataset_id, owner_id)
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 404


def test_forecast_search_handles_twenty_thousand_products() -> None:
    owner_id = "forecast-large-user"
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": "forecast@example.com"}
    dataframe = pd.DataFrame({
        "SKU": [f"SKU-{index:05}" for index in range(20_000)],
        "Descripción": [f"Repuesto {index:05}" for index in range(20_000)],
    })
    dataset_id = create_data_session(owner_id, "catalogo.csv", dataframe)
    try:
        response = TestClient(app).post(
            "/api/v1/dashboard/forecast/search",
            json={
                "dataset_id": dataset_id,
                "mapping": {"codigo": "SKU", "descripcion": "Descripción"},
                "level": "codigo",
                "query": "SKU-19999",
            },
        )
    finally:
        delete_data_session(dataset_id, owner_id)
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200, response.text
    assert response.json()["results"][0]["value"] == "SKU-19999"
