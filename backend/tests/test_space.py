"""Opt-in disposable loopback integration tests. See docs/AREX_MI_ESPACIO.md."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
import os
from types import SimpleNamespace
from uuid import uuid4

import pandas as pd
import psycopg
import pytest

from backend.tests.space_lab import lab_dsn,A,B,C,CO,OTHER,ADMIN
from backend.services import workspace as w, space_maintenance as maintenance
from backend.services.space_objects import provider
from backend.services.arex_agent.storage import StorageError

pytestmark = pytest.mark.skipif(not os.getenv("AREX_SPACE_TEST_DSN"),reason="Local scratch PostgreSQL only")


@pytest.fixture
def lab(monkeypatch,tmp_path):
    dsn = lab_dsn()
    with psycopg.connect(dsn) as db:
        assert db.execute("select verified_email from arex_admin.owner_account where user_id=%s",(ADMIN,)).fetchone()==("lab@example.invalid",)
    monkeypatch.setenv("AREX_AGENT_DATABASE_URL",dsn)
    monkeypatch.setenv("AREX_SPACE_MAINTENANCE_DSN",dsn)
    monkeypatch.setenv("AREX_SPACE_DIR",str(tmp_path))
    monkeypatch.setenv("AREX_ENV","test")
    monkeypatch.setenv("AREX_SPACE_STORE","local")
    monkeypatch.setattr(w.pg,"connection",lambda: psycopg.connect(dsn))
    yield
    with psycopg.connect(dsn) as db:
        db.execute("truncate arex_space.active_sources,arex_space.versions,arex_space.sources,arex_space.orphans,arex_space.quotas,arex_space.events")
        db.execute("update arex_space.settings set capacity=100000000000,anomalies=0")
        db.execute("update auth.users set banned_until=null where id=%s",(A,))


def sample():
    return pd.DataFrame({"SKU":["0012","0023"],"cost":[Decimal("9.21"),None],
                         "date":[date(2026,12,2),None],"qty":pd.Series([1,None],dtype="Int64")})


def cmd(sid=None,version=None):
    rid = uuid4()
    return SimpleNamespace(source_id=sid,expected_version=version,name="sample",category="Otros",description="",
                           request_id=rid,model_dump=lambda **kw:{"request_id":str(rid)})


def put(c=None,user=A,company=CO):
    return w.save(user,company,c or cmd(),sample(),{"origin":"Datos Lineal"})


def test_active_source_is_per_module_and_tracks_saved_version(lab):
    sid=put()["id"]
    assert w.active(A,CO,"shared") is None
    w.activate(A,CO,sid,1,"shared")
    w.activate(A,CO,sid,1,"projected")
    assert w.active(A,CO,"shared")["source_id"]==sid
    assert w.active(A,CO,"projected")["version"]==1

    put(cmd(sid,1))

    assert w.active(A,CO,"shared")["version"]==2
    assert w.active(A,CO,"projected")["version"]==2
    operations=[{"operation":"limpiar_espacios","parameters":{"columnas":["SKU"]}}]
    w.replace_transformations(A,CO,sid,2,operations)
    assert w.active(A,CO,"shared")["transformations"]==operations
    assert w.active(A,CO,"projected")["transformations"]==[]
    w.activate(A,CO,sid,2,"shared")
    assert w.active(A,CO,"shared")["transformations"]==operations
    assert w.deactivate(A,CO,"shared") is True
    assert w.active(A,CO,"shared") is None
    assert w.active(A,CO,"projected")["version"]==2


def change(sid,action,number=1):
    return w.edit(A,CO,sid,SimpleNamespace(action=action,number=number,confirm=True))


def quota(size,company=CO):
    w.configure(ADMIN,SimpleNamespace(company_id=company,capacity=size,extra=0,warning=80,critical=95,
                                      model_dump=lambda **kw:{"capacity":size}))


def test_container_binding_and_startup(lab, monkeypatch):
    import httpx
    from backend.api.routes import health
    from infra.start import check_space_startup

    monkeypatch.setenv("AREX_SPACE_STORE", "binding")
    monkeypatch.setenv("AREX_SPACE_TOKEN", "test-only")
    monkeypatch.setattr(health, "space_startup", None)
    objects = {}

    def dispatch(method, url, **kwargs):
        assert url.startswith("http://space.internal/workspace/v1/")
        assert kwargs["headers"]["X-Arex-Storage"] == "test-only"
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        if method == "HEAD":
            return httpx.Response(200 if url in objects else 404, headers={"X-Arex-Store": "v1"})
        if method == "PUT":
            objects[url] = kwargs["content"]
            return httpx.Response(201)
        if method == "DELETE":
            del objects[url]
            return httpx.Response(204)
        return httpx.Response(200, content=objects[url])

    monkeypatch.setattr(httpx, "request", dispatch)
    check_space_startup()
    assert health.space_startup == "ready"
    sid = put()["id"]
    assert w.read(A, CO, sid, 1, download=True)[0]
    change(sid, "trash")
    change(sid, "purge")
    assert not objects


def test_missing_settings_fails_closed(lab):
    with psycopg.connect(lab_dsn()) as db:
        db.execute("delete from arex_space.settings")
    try:
        with pytest.raises(StorageError, match="cuota") as error:
            w.listing(A, CO)
        assert error.value.status_code == 503
    finally:
        with psycopg.connect(lab_dsn()) as db:
            db.execute("insert into arex_space.settings default values")


def test_missing_store_keeps_trash_recoverable(lab, monkeypatch):
    sid = put(cmd())["id"]
    change(sid, "trash")
    monkeypatch.delenv("AREX_SPACE_STORE")
    with pytest.raises(StorageError, match="modo de consulta"):
        change(sid, "purge")
    result = w.listing(A, CO)
    assert result["storage_configured"] is False
    assert result["sources"][0]["versions"][0]["state"] == "ready"
    monkeypatch.setenv("AREX_SPACE_STORE", "local")
    change(sid, "restore")


def test_scope_history_trash_and_integrity(lab):
    c=cmd()
    first=put(c)
    assert first==put(c)
    sid=first["id"]
    for user,company in ((B,CO),(C,OTHER),(A,OTHER),(ADMIN,OTHER)):
        with pytest.raises(StorageError):
            w.read(user,company,sid,1)
    assert not w.listing(B,CO)["sources"]
    assert "sample" not in str(w.admin_report(ADMIN))
    with pytest.raises(StorageError):
        w.admin_report(A)
    with psycopg.connect(lab_dsn()) as db:
        db.execute("update auth.users set banned_until=now()+interval '1 day' where id=%s",(A,))
    with pytest.raises(StorageError):
        w.listing(A,CO)
    with psycopg.connect(lab_dsn()) as db:
        db.execute("update auth.users set banned_until=null where id=%s",(A,))
    pd.testing.assert_frame_equal(sample(),w.read(A,CO,sid,1)[0])
    for i in range(1,5):
        assert put(cmd(sid,i))["number"]==i+1
    with pytest.raises(StorageError):
        put(cmd(sid,5))
    change(sid,"activate",2)
    change(sid,"remove_version",1)
    before=w.listing(A,CO)["summary"]["used"]
    change(sid,"trash")
    assert w.listing(A,CO)["summary"]["used"]==before
    with pytest.raises(StorageError):
        w.read(A,CO,sid,2)
    change(sid,"restore")
    assert w.read(A,CO,sid,2)[1]["current_version"]==2
    quota(1)
    with pytest.raises(StorageError):
        put()
    assert w.read(A,CO,sid,2,download=True)[0]
    change(sid,"trash")
    change(sid,"purge")
    assert w.listing(A,CO)["summary"]["used"]==0


@pytest.mark.parametrize("global_limit",[False,True])
def test_race(lab,global_limit):
    size=len(w.encode(sample(),{},None)[0])
    quota(size,None if global_limit else CO)
    def attempt(actor):
        try:
            put(user=actor,company=OTHER if actor==C else CO)
            return 201
        except StorageError as e:
            return e.status_code
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(attempt,[A,C if global_limit else B]))==[201,507 if global_limit else 413]
    assert w.admin_report(ADMIN)["all_used"]==size


def test_failures_orphans_and_expiry(lab,monkeypatch):
    store=provider()
    with monkeypatch.context() as patch:
        patch.setattr(type(store),"put",lambda *args: (_ for _ in ()).throw(OSError()))
        with pytest.raises(StorageError):
            put()
    assert w.listing(A,CO)["summary"]["used"]>0
    assert maintenance.reconcile()["failures"]==0
    assert w.listing(A,CO)["summary"]["used"]==0
    sid=put()["id"]
    key=next(iter(store.inventory()))
    data=store.get(key)
    store.put(key,b"x"*len(data))
    store.put("workspace/v1/"+str(uuid4())+".table",b"orphan")
    assert maintenance.reconcile(deep=True)=={"orphans":1,"failures":1}
    with pytest.raises(StorageError):
        w.read(A,CO,sid,1)
    store.put(key,data)
    assert maintenance.reconcile(deep=True)["failures"]==0
    change(sid,"trash")
    with psycopg.connect(lab_dsn()) as db:
        db.execute("update arex_space.sources set trash_until=now()-interval '1 day' where id=%s",(sid,))
    maintenance.reconcile()
    assert not w.listing(A,CO)["sources"]
    assert w.admin_report(ADMIN)["all_used"]==6


def test_api_end_to_end(lab,monkeypatch):
    import json
    from fastapi.testclient import TestClient
    from backend.main import app
    from backend.security import get_current_user
    from backend.tests.test_projected import _source, _request
    from backend.services.data_sessions import delete_owner_data_sessions
    for module in ("backend.api.routes.workspace","backend.dataset_access","backend.api.routes.projected"):
        monkeypatch.setattr(module+".verify_projected_company",lambda *a:None)
    monkeypatch.setattr("backend.api.routes.workspace.verify_projected_company_write",lambda *a:None)
    monkeypatch.setattr("backend.api.routes.projected.record_projected_run",lambda *a:None)
    monkeypatch.setitem(app.dependency_overrides,get_current_user,lambda:{"id":A,"access_token":"test"})
    client=TestClient(app,headers={"X-AREX-Company":CO})
    content=_source().to_csv(index=False).encode()
    response=client.post("/api/v1/data/preview",data={"company_id":CO},files={"file":("lab.csv",content)})
    assert response.status_code==200,response.text[:180]
    dataset=response.json()["dataset_id"]
    base="/api/v1/space"
    assert client.get(base+"/storage/status").json() == {"storage_configured": True}
    with monkeypatch.context() as m:
        m.delenv("AREX_SPACE_STORE")
        assert client.get(base+"/storage/status").json() == {"storage_configured": False}
        assert client.get(base).json()["can_write"] is False
    save={"confirm":True,"request_id":str(uuid4()),"name":"Ordenes","dataset_id":dataset,"keep_original":True}
    for raw,status in ((b"unrelated",422),(content,201)):
        reply=client.post(base+"/save",data={"command":json.dumps(save)},files={"original":("lab.csv",raw)})
        assert reply.status_code==status,reply.text[:220]
    sid=reply.json()["id"]
    assert client.get(f"{base}/{sid}/1/download?original=true").content==content
    delete_owner_data_sessions(A)
    reply=client.post(f"{base}/{sid}/1/open")
    assert reply.status_code==200,reply.text[:200]
    copy=reply.json()
    assert copy["dataset_id"]!=dataset
    req={**_request(copy["dataset_id"]),"company_id":CO}
    valid=client.post("/api/v1/projected/validate",json=req)
    assert valid.status_code==200 and valid.json()["valid"],valid.text[:300]
    result=client.post("/api/v1/projected/calculate",json=req)
    assert result.status_code==200,result.text[:300]
    saved=client.post(base+"/save",data={"command":json.dumps({"name":"Proyectado","confirm":True,
        "request_id":str(uuid4()),"result_id":result.json()["result_id"]})})
    assert saved.status_code==201,saved.text[:300]
    assert saved.json()["id"]!=sid
    versions=client.get(base).json()["sources"][0]["versions"]
    assert versions[0]["info"]["input_version"]["id"]==sid
    assert versions[0]["info"]["parameters"]["hist"]==12
    missing=client.post("/api/v1/data/preview",data={"company_id":CO},files={"file":("bad.csv",b"SKU,Color\nA,red\n")})
    check=client.post("/api/v1/projected/validate",json={**req,"dataset_id":missing.json()["dataset_id"],"mapping":{}})
    assert not check.json()["valid"] and check.json()["missing_required"]
    delete_owner_data_sessions(A)
