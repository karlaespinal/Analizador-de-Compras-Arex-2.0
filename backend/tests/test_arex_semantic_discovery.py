import json

import pandas as pd

from backend.services.arex_agent import semantic_discovery


def test_profiled_candidates_distinguish_identifiers_units_totals_and_dates():
    frame = pd.DataFrame({
        "CustomerID": [101, 101, 102, 102],
        "Net Amount": [10.5, 15.0, 20.0, 25.0],
        "Unit Cost": [2.0, 2.5, 3.0, 3.5],
        "Total Cost": [4.0, 5.0, 6.0, 7.0],
        "Invoice Date": ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"],
        "Brand": ["SECRET_BRAND", "SECRET_BRAND", "OTHER", "OTHER"],
    })

    result = semantic_discovery.discover_source(frame, "S1")
    candidates = {item["column"]: item for item in result["candidates"]}

    assert candidates["CustomerID"]["role_candidate"] == "identifier"
    assert candidates["CustomerID"]["concept_candidates"] == ["identificador de cliente"]
    assert candidates["Net Amount"]["concept_candidates"] == ["ventas netas"]
    assert candidates["Unit Cost"]["concept_candidates"] == ["costo unitario"]
    assert candidates["Total Cost"]["concept_candidates"] == ["costo total"]
    assert candidates["Invoice Date"]["concept_candidates"] == ["fecha de factura"]
    assert candidates["Invoice Date"]["role_candidate"] == "temporal"
    assert candidates["Brand"]["role_candidate"] == "dimension"
    assert all(item["status"] in {"candidate", "ambiguous"} for item in candidates.values())
    assert "SECRET_BRAND" not in json.dumps(result)


def test_conflicting_header_remains_ambiguous_and_profile_never_approves():
    frame = pd.DataFrame({"Net Sales Gross Amount": [10.0, 20.0]})

    candidate = semantic_discovery.discover_source(frame, "S2")["candidates"][0]

    assert candidate["status"] == "ambiguous"
    assert set(candidate["concept_candidates"]) == {"ventas netas", "ventas brutas"}
    assert candidate["confidence"] < 1


def test_profile_limits_are_explicit_and_duplicate_headers_are_handled():
    large = pd.DataFrame({"Net Sales": [1.0, 2.0]})
    large = pd.concat([large] * (semantic_discovery.MAX_PROFILE_ROWS // 2 + 1), ignore_index=True)
    assert semantic_discovery.discover_source(large, "S1")["status"] == "profile_limit_exceeded"

    duplicate_columns = pd.DataFrame([[1.0, 2.0], [3.0, 4.0]], columns=["Net Sales", "Net Sales"])
    result = semantic_discovery.discover_source(duplicate_columns, "S1")
    assert len(result["candidates"]) == 2
    assert all(item["concept_candidates"] == ["ventas netas"] for item in result["candidates"])


def test_unrecognized_object_numeric_values_are_candidates_not_confirmed_business_measures():
    frame = pd.DataFrame({
        "Net": pd.Series(["10.25", "14.75"], dtype=object),
        "ID Movimiento": pd.Series(["1001", "1002"], dtype=object),
        "Indicador Activo": pd.Series([True, False], dtype=object),
    })

    result = semantic_discovery.discover_source(frame, "S3")
    candidates = {item["column"]: item for item in result["candidates"]}

    assert candidates["Net"]["role_candidate"] == "measure_candidate"
    assert candidates["Net"]["status"] == "ambiguous"
    assert "ID Movimiento" not in candidates
    assert "Indicador Activo" not in candidates
    assert "10.25" not in json.dumps(result)


def test_temporary_dimensions_are_revision_scoped_and_exclude_measures_and_private_values():
    frame = pd.DataFrame({
        "Vendedor_ID": [101, 202, 101, 303],
        "Familia": ["Filtros", "Bombas", "Filtros", "Frenos"],
        "Fecha de venta": ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"],
        "Venta_Neta_RD": [20.0, 30.0, 40.0, 50.0],
        "Nota privada": ["SECRET_ROW_A", "SECRET_ROW_B", "SECRET_ROW_C", "SECRET_ROW_D"],
    })

    dimensions = semantic_discovery.temporary_dimensions(frame, "source-1", "01_Ventas", 7)
    by_column = {item["column"]: item for item in dimensions}

    assert {"Vendedor_ID", "Familia", "Fecha de venta", "Nota privada"}.issubset(by_column)
    assert "Venta_Neta_RD" not in by_column
    assert by_column["Vendedor_ID"]["temporary"] is True
    assert by_column["Vendedor_ID"]["validation_status"] == "validated"
    assert by_column["Vendedor_ID"]["project_revision"] == 7
    assert by_column["Vendedor_ID"]["profile_evidence"]["distinct"] == 3
    assert by_column["Fecha de venta"]["data_type"] == "date"
    assert "SECRET_ROW_A" not in json.dumps(dimensions)
    assert semantic_discovery.temporary_dimensions(
        frame, "source-1", "01_Ventas", 7,
        [{"source_id": "source-1", "column": "Vendedor_ID", "name": "Vendedor"}],
    ) == [item for item in dimensions if item["column"] != "Vendedor_ID"]


def test_verified_currency_requires_explicit_complete_single_iso_currency_column():
    assert semantic_discovery.verified_currency(pd.DataFrame({
        "Venta_Neta_RD": [10, 20], "Moneda": ["dop", "DOP"],
    })) == {"currency": "DOP", "column": "Moneda", "rows": 2, "distinct": 1, "complete": True}
    assert semantic_discovery.verified_currency(pd.DataFrame({"Venta_Neta_RD": [10]})) is None
    assert semantic_discovery.verified_currency(pd.DataFrame({"Moneda": ["RD", "RD"]})) is None
    assert semantic_discovery.verified_currency(pd.DataFrame({"Moneda": ["DOP", "USD"]})) is None
    assert semantic_discovery.verified_currency(pd.DataFrame({"Moneda": ["DOP", None]})) is None