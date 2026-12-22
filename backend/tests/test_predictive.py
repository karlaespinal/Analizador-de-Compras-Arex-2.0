from datetime import date
from time import perf_counter
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest

from backend.schemas.predictive import PredictiveRequest
from backend.services.predictive_context import prepare, suggest
from backend.services.predictive_evaluation import evaluate, features, metrics, span


def spec(**kwargs):
    return PredictiveRequest(**dict(dict(model_id=uuid4(),version=1,source_id=uuid4(),snapshot="a"*64,
        unit="ud",cutoff=date(2026,1,31),days=60,layout="periods",mapping={"codigo":"SKU","fecha":"Date","cantidad":"Qty"}),**kwargs))


def forecast(y, **opts):
    cfg = spec(**opts)
    raw = pd.DataFrame({"SKU":"000-A", "Date":pd.period_range(end=cfg.cutoff, periods=len(y),
                       freq=cfg.frequency).to_timestamp(), "Qty":y})
    series = prepare(raw,cfg,{})[0]
    return evaluate(series,cfg,perf_counter()+25)


def test_exact_horizon_and_holdout():
    result = forecast([31]*12)
    assert result["method"] == "naive"
    assert result["total"] == pytest.approx(62+31/30)
    assert [p["days"] for p in result["periods"]] == [28,31,1]
    assert result["scores"][0]["mae"] == 0 and result["scores"][0]["mase"] is None
    assert result["holdout"]["error"] == 0
    assert sum(w for _,_,w in span(pd.Period("2024-02","M"),90)) == 3


@pytest.mark.parametrize("frequency,cutoff,n", [("D","2026-01-31",200),("W-SUN","2026-02-01",40),("M","2026-01-31",24)])
@pytest.mark.parametrize("days",[30,60,90])
def test_frequencies(frequency,cutoff,n,days):
    r = forecast([5.]*n,frequency=frequency,cutoff=cutoff,days=days)
    assert sum(p["days"] for p in r["periods"]) == days
    assert r["method"] == "naive"
    if frequency != "M":
        assert r["total"] == pytest.approx(5*days/(7 if frequency=="W-SUN" else 1))


def test_no_holdout_leakage_or_full_series_selection():
    first = forecast(list(range(1,25)))
    other = forecast([*range(1,24),9999])
    assert first["scores"] == other["scores"]
    assert first["method"] == other["method"]
    assert first["holdout"]["estimate"] == other["holdout"]["estimate"]
    assert first["holdout"]["actual"] != other["holdout"]["actual"]
    assert other["warnings"] and first["classification"] == "Tendencial"
    assert forecast(list(range(24,0,-1)))["total"] >= 0


def test_metrics_independent():
    assert metrics([10,20],[8,24],[2,4]) == pytest.approx(
        dict(mae=3,rmse=10**.5,wape=20,bias=1,error_sum=2,mase=1))
    assert metrics([0],[1],[0])["wape"] is None


def test_seasonality_and_intermittence():
    y = [11,12,13,14,15,16,15,14,13,12,11,10]*4
    result = forecast(y)
    assert {"seasonal","holt_winters"} <= {s["method"] for s in result["scores"]}
    assert result["classification"] == "Estacional"
    sparse = forecast([2,0,0]*12)
    assert sparse["classification"] == "Intermitente"
    assert {"croston","sba"} <= {s["method"] for s in sparse["scores"]}
    assert features(np.array([1,2]),"M")[0] == "Insuficiente"


@pytest.mark.parametrize("y",[[5]*3, [0]*18, [1,None]+[2]*12, [-1]+[2]*15])
def test_abstention(y):
    r = forecast(y)
    assert r["blockers"] and "total" not in r


def test_transaction_scope_and_quality():
    cfg=spec(layout="transactions",mapping=dict(codigo="SKU",fecha="Date",cantidad="Qty",
        unidad="Unit",devolucion="Returns",inventario="Stock",almacen="Location"),warehouses=["A"])
    raw=pd.DataFrame(dict(SKU=["001"]*4,Date=["2025-11-05","2026-01-04","2026-01-10","2026-02-01"],
                          Qty=[0,10,4,100],Unit=["ud"]*4,Returns=[0,1,2,0],Stock=[2,0,3,4],Location=["A"]*4))
    s=prepare(raw,cfg,{})[0]
    assert s["values"] == [0,None,11] and len(s["blockers"]) == 2
    raw.loc[1,"Unit"]="kg"
    with pytest.raises(ValueError,match="unidades"):
        prepare(raw,cfg,{})
    with pytest.raises(ValueError,match="incompleto"):
        prepare(raw,spec(cutoff="2026-01-20"),{})


def test_suggestion_requires_type_and_money_is_blocked():
    meta=dict(columns=["SKU","Qty"],source_id="x",dtype_manifest=[{"name":"SKU","dtype":"string"}])
    hints=suggest(meta,{})
    assert "cantidad" not in hints and hints["codigo"][0]["column"]=="SKU"
    cfg=spec(mapping={"codigo":"SKU","fecha":"Date","cantidad":"Amount"})
    with pytest.raises(ValueError,match="monetario"):
        prepare(pd.DataFrame([dict(SKU="0001",Date="2026-01-31",Amount=100)]),cfg,{})


def test_wide_aggregate_and_duplicates():
    cfg=spec(layout="wide",level="marca",mapping=dict(codigo="SKU",marca="Brand"))
    raw=pd.DataFrame(dict(SKU=["01","02"],Brand=["A","A"],M3=[2,3],M1=[4,5]))
    assert prepare(raw,cfg,{})[0]["values"] == [5,None,9]
    with pytest.raises(ValueError,match="repetidos"):
        prepare(pd.concat([raw,raw],ignore_index=True),cfg,{})


def test_interval_is_calibrated_without_holdout():
    baseline = forecast([12]*80)
    shifted = forecast([12]*79+[500])
    assert baseline["interval"]["lower"] == baseline["interval"]["upper"]
    assert baseline["interval"]["holdout_covered"]
    assert not shifted["interval"]["holdout_covered"]
    assert "interval" not in forecast([12]*12)
