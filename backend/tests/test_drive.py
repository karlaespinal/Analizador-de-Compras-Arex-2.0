"""No live Google access. Integration cases use the disposable space_lab database only."""
from io import BytesIO
import json
import os
from uuid import uuid4
from urllib.parse import parse_qs, urlsplit

import httpx
import pandas as pd
import psycopg
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from backend.main import app
from backend.security import get_current_user
from backend.services import drive_google as g, drive_sources as links
from backend.services.arex_agent.storage import StorageError
from backend.services.data_sessions import delete_owner_data_sessions
from backend.tests.space_lab import A, B, C, ADMIN, CO, OTHER, lab_dsn
from backend.tests.test_projected import _request, _source

ORIGIN = "http://localhost:8010"
BASE = "/api/v1/drive"
AUTH = "/api/v1/integrations/google"


@pytest.fixture
def config(monkeypatch):
    values = dict(CLIENT_ID="461995327043-lab.apps.googleusercontent.com", CLIENT_SECRET="fake-secret",
                  PICKER_API_KEY="browser-key", PROJECT_NUMBER="461995327043", REDIRECT_URI=ORIGIN+g.CALLBACK)
    for name, value in values.items():
        monkeypatch.setenv("GOOGLE_" + name, value)
    monkeypatch.setenv("AREX_GOOGLE_CONNECTOR_ENABLED","true")
    monkeypatch.setenv("AREX_CONNECTOR_ENCRYPTION_KEYS",Fernet.generate_key().decode())
    return g.Settings.load()


def test_registry_and_origins(config, monkeypatch):
    from backend.services.connectors import REGISTRY
    for origin in g.ORIGINS:
        monkeypatch.setenv("GOOGLE_REDIRECT_URI",origin+g.CALLBACK)
        with monkeypatch.context() as env:
            if origin.startswith("https://"):
                assert g.Settings.load() is None
                env.setenv("GOOGLE_PROJECT_NUMBER", "123456789012")
                assert g.Settings.load() is None
                env.setenv("GOOGLE_CLIENT_ID", "123456789012-test.apps.googleusercontent.com")
                assert g.Settings.load() is None
                env.setenv("GOOGLE_PROJECT_NUMBER", g.PRODUCTION_PROJECT)
                env.setenv("GOOGLE_CLIENT_ID", g.PRODUCTION_PROJECT + "-test.apps.googleusercontent.com")
                assert g.Settings.load() is None
                env.setenv("AREX_GOOGLE_OWNER_PILOT", "true")
                assert g.Settings.load() is None
                env.setenv("AREX_GOOGLE_CONNECTOR_ENABLED", "false")
            assert REGISTRY["google"].settings().redirect == origin+g.CALLBACK
            env.setenv("GOOGLE_REDIRECT_URI", "https://arexanalytics.com"+g.CALLBACK
                       if origin.startswith("http://") else ORIGIN+g.CALLBACK)
            assert g.Settings.load() is None
    for uri in (ORIGIN,ORIGIN+g.CALLBACK+"/","https://other.invalid"+g.CALLBACK):
        monkeypatch.setenv("GOOGLE_REDIRECT_URI",uri)
        assert not g.Settings.load()
    monkeypatch.setenv("GOOGLE_REDIRECT_URI",config.redirect)
    monkeypatch.setenv("AREX_GOOGLE_CONNECTOR_ENABLED","false")
    assert not g.Settings.load()


def test_cipher_tenant_and_config(config, monkeypatch):
    secret = config.seal((A, CO), {"refresh": "private-refresh"})
    assert b"private-refresh" not in secret
    assert config.unseal((A, CO), secret)["refresh"] == "private-refresh"
    for ctx in ((B, CO), (A, OTHER)):
        with pytest.raises(StorageError):
            config.unseal(ctx, secret)
    old = os.environ["AREX_CONNECTOR_ENCRYPTION_KEYS"]
    monkeypatch.setenv("AREX_CONNECTOR_ENCRYPTION_KEYS",Fernet.generate_key().decode()+","+old)
    assert g.Settings.load().unseal((A,CO),secret)["refresh"]=="private-refresh"
    monkeypatch.delenv("AREX_CONNECTOR_ENCRYPTION_KEYS")
    assert g.Settings.load() is None


@pytest.mark.parametrize("status,error,accepted", [
    (200, None, True), (400, "invalid_token", True),
    (400, "invalid_request", False), (400, None, False), (503, None, False),
])
def test_revocation_requires_confirmation(monkeypatch, status, error, accepted):
    calls = []

    def stream(method, url, **opts):
        calls.append((method, url))
        transport = httpx.MockTransport(lambda _: httpx.Response(status, json={"error": error}))
        return httpx.Client(transport=transport).stream(method, url)

    monkeypatch.setattr(g.httpx, "stream", stream)
    if accepted:
        assert g.google(g.REVOKE, form={"token": "synthetic"}) == {}
    else:
        with pytest.raises(StorageError):
            g.google(g.REVOKE, form={"token": "synthetic"})
    assert calls == [("POST", g.REVOKE)]


def test_container_callback_requires_private_hop_attestation(lab, monkeypatch):
    from infra.start import GoogleCallbackScheme
    client, user, _ = lab
    origin = "https://arexanalytics.com"
    monkeypatch.setenv("AREX_GOOGLE_OWNER_PILOT", "true")
    monkeypatch.setenv("AREX_GOOGLE_CONNECTOR_ENABLED", "false")
    monkeypatch.setenv("GOOGLE_PROJECT_NUMBER", g.PRODUCTION_PROJECT)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", g.PRODUCTION_PROJECT + "-test.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", origin + g.CALLBACK)
    with TestClient(GoogleCallbackScheme(app), base_url=origin, headers={
        "Origin": origin, "X-Requested-With": "XMLHttpRequest", "X-AREX-Company": OTHER
    }) as browser:
        for uid, company in [(A, CO), (C, OTHER), (ADMIN, CO)]:
            user["id"] = uid
            browser.headers["X-AREX-Company"] = company
            status = browser.get(AUTH + "/status")
            assert status.status_code == 403 or status.json() == {"enabled":False, "status":"disabled"}
            registry = browser.get("/api/v1/connectors/providers")
            assert registry.status_code == 403 or registry.json()[0]["enabled"] is False
            assert browser.get(BASE).status_code == 403
            for endpoint in ("connect","finish","picker-token","disconnect"):
                assert browser.post(AUTH + "/" + endpoint, headers={"X-AREX-Google-Consent":"drive-read-v1"}).status_code == 403
        user["id"] = ADMIN
        browser.headers["X-AREX-Company"] = OTHER
        assert browser.get(AUTH + "/status").json()["enabled"]
        assert browser.get(BASE).status_code == 200
        assert browser.post(AUTH + "/connect").status_code == 403
        browser.headers["X-AREX-Google-Consent"] = "drive-read-v1"
        start = browser.post(AUTH + "/connect")
        query = parse_qs(urlsplit(start.json()["authorization_url"]).query)
        assert query["redirect_uri"] == [origin + g.CALLBACK]
        assert "secure" in start.headers["set-cookie"].lower()
        headers = {"Cookie": start.headers["set-cookie"].split(";")[0], "X-Forwarded-Proto": "https"}
        url = "http://arexanalytics.com" + g.CALLBACK
        kwargs = dict(params={"state": query["state"][0], "code": "synthetic"}, follow_redirects=False)
        assert browser.get(url, headers=headers, **kwargs).status_code == 400
        headers["X-AREX-Google-Callback"] = "https"
        assert browser.get(url, headers={**headers,"Host":"example.invalid"}, **kwargs).status_code == 400
        assert browser.get(url, headers=headers, **kwargs).status_code == 303
        assert browser.get(url, headers=headers, **kwargs).status_code == 400


def test_google_bounds_and_redirects(monkeypatch):
    monkeypatch.setattr(g,"sleep",lambda _:None)
    def response(status, raw):
        def stream(method, url, **opts):
            assert not opts["follow_redirects"] and not opts["trust_env"]
            return httpx.Client(transport=httpx.MockTransport(
                lambda request: httpx.Response(status, content=raw))).stream(method, url)
        monkeypatch.setattr(g.httpx, "stream", stream)
    for status, expected in ((429, 429), (302, 403), (404, 404), (200, 413)):
        response(status, b"private")
        with pytest.raises(StorageError) as err:
            g.google(g.FILES + "test", limit=6)
        assert err.value.status_code == expected and "private" not in str(err.value)


def test_sheets_typed_range_and_duplicate_headers(monkeypatch):
    monkeypatch.setattr(g, "grids", lambda *_: {"O'Brien": {"rowCount": 6000, "columnCount": 30}})
    fetched = []
    def read(url, **kw):
        fetched.append(url)
        assert kw["params"]["valueRenderOption"] == "UNFORMATTED_VALUE"
        return {"values": [["SKU","Stock"],["001",0],["002"]] if len(fetched)==1 else [["003",10]]}
    monkeypatch.setattr(g, "google", read)
    frame = g.sheet_frame("fake", "sheet", "O'Brien", "B1:C6000", 2)
    assert frame.SKU.tolist()==["001","002","003"] and frame.Stock[0] == 0
    assert len(fetched)==2 and "B2%3AC5001" in fetched[0] and "B5002%3AC6000" in fetched[1]
    for area in ("A:C", "A1:Z6001", "A3:B1", "A1:Z9999999"):
        with pytest.raises(StorageError):
            g.sheet_frame("fake","sheet","O'Brien",area,1)
    monkeypatch.setattr(g,"google",lambda *a,**k: {"values":[["SKU","sku"],["a","b"]]})
    with pytest.raises(StorageError, match="único"):
        g.sheet_frame("fake","sheet","O'Brien","A1:B2",1)


def test_xlsx_and_csv(monkeypatch):
    excel = BytesIO()
    with pd.ExcelWriter(excel,engine="openpyxl") as book:
        _source().to_excel(book,index=False,sheet_name="Inventario")
        _source().to_excel(book,index=False,sheet_name="Otra")
    for name, raw, sheet in (("inv.xlsx",excel.getvalue(),"Inventario"),
                             ("inv.csv",_source().to_csv(index=False).encode(),"")):
        meta = {"name":name,"native":False,"version":"1"}
        monkeypatch.setattr(g,"metadata",lambda *a: meta)
        monkeypatch.setattr(g,"download",lambda *a:raw)
        assert g.inspect("fake","file")["sheets"] == ([sheet,"Otra"] if sheet else [])
        spec = dict(file_id="file",selection="",sheet=sheet,header_row=1)
        assert len(g.read_frame("fake",spec,meta))==3
        monkeypatch.setattr(g,"metadata",lambda *a: dict(meta,version="2"))
        with pytest.raises(StorageError,match="cambió"):
            g.read_frame("fake",spec,meta)


@pytest.fixture
def lab(config, monkeypatch, tmp_path):
    if not os.getenv("AREX_SPACE_TEST_DSN"):
        pytest.skip("Requires space_lab")
    dsn = lab_dsn()
    with psycopg.connect(dsn) as db:
        assert db.execute("select email from auth.users where id=%s",(A,)).fetchone()==("lab@example.invalid",)
    monkeypatch.setenv("AREX_AGENT_DATABASE_URL",dsn)
    monkeypatch.setattr("backend.services.arex_agent.storage.connection",lambda: psycopg.connect(dsn))
    monkeypatch.setenv("AREX_SPACE_DIR",str(tmp_path))
    monkeypatch.setenv("AREX_ENV","test")
    monkeypatch.setenv("AREX_SPACE_STORE","local")
    for mod in ("backend.api.routes.workspace","backend.dataset_access","backend.api.routes.projected"):
        monkeypatch.setattr(mod+".verify_projected_company",lambda *a:None)
    monkeypatch.setattr("backend.api.routes.workspace.verify_projected_company_write",lambda *a:None)
    monkeypatch.setattr("backend.api.routes.projected.record_projected_run",lambda *a:None)
    user={"id":A,"access_token":"test"}
    monkeypatch.setitem(app.dependency_overrides,get_current_user,lambda:user)
    version = {"current":"1"}
    def google(url, *, token=None, form=None, **opts):
        if url.endswith("/about"):
            return {"user":{"permissionId":"account","displayName":"Prueba"}}
        if url==g.TOKEN:
            if "code" in form:
                assert form["redirect_uri"]==ORIGIN+g.CALLBACK and len(form["code_verifier"])>=43
            if version.get("revoked"):
                raise StorageError("Reconecta",409)
            return dict(refresh_token="private-refresh",access_token="picker-only",scope=g.SCOPE,expires_in=3600)
        if url==g.REVOKE:
            assert form["token"]=="private-refresh"
            return {}
        assert token=="picker-only"
        if url.startswith(g.FILES):
            return dict(name="Libro",mimeType=g.SHEET,version=version["current"],capabilities={"canDownload":True})
        if "/values/" not in url:
            return {"sheets":[{"properties":dict(title=name, gridProperties=dict(rowCount=5,columnCount=22))}
                              for name in ("Inventario","Ventas")]}
        if "Ventas" in url:
            return {"values":[["Fecha","SKU","Cantidad"],["2026-01-01","A1",2],["2026-01-02","B2",1]]}
        frame=_source()
        frame["Fecha de Ultima Venta"]="2026-01-03"
        if version["current"]=="3":
            frame=frame.rename(columns={"SKU":"Otro"})
        return {"values":[list(frame.columns),*frame.values.tolist()]}
    monkeypatch.setattr(g,"google",google)
    headers={"Origin":ORIGIN,"X-Requested-With":"XMLHttpRequest","X-AREX-Company":CO}
    with TestClient(app,headers=headers,base_url=ORIGIN) as client:
        yield client,user,version
    delete_owner_data_sessions(A)
    with psycopg.connect(dsn) as db:
        db.execute("delete from arex_space.active_sources where owner_id=%s and company_id=%s", (A, CO))
        db.execute("delete from arex_drive.connections where owner_id=%s",(A,))


def begin(client):
    response=client.post(AUTH+"/connect")
    assert response.status_code==200, response.text[:80]
    params=parse_qs(urlsplit(response.json()["authorization_url"]).query)
    assert params["scope"]==[g.SCOPE] and params["code_challenge_method"]==["S256"]
    assert params["redirect_uri"]==[ORIGIN+g.CALLBACK]
    return params["state"][0]


def callback(client,state,**args):
    return client.get(g.CALLBACK,params={"state":state,**args},follow_redirects=False)


def login(client):
    state=begin(client)
    assert callback(client,state,code="private-code").status_code==303
    assert client.post(AUTH+"/finish").status_code==200


def test_oauth_state_and_tenant_isolation(lab,config,caplog):
    client,user,version=lab
    assert client.post(AUTH+"/connect",headers={"Origin":"https://other.invalid"}).status_code==403
    state=begin(client)
    assert callback(client,"bad",code="private-code").status_code==400
    with psycopg.connect(lab_dsn()) as db:
        db.execute("update arex_drive.oauth_states set expires_at=now()-interval '1 minute'")
        assert not db.execute("select has_table_privilege('authenticated','arex_drive.connections','select')").fetchone()[0]
    assert callback(client,state,code="private-code").status_code==400
    assert callback(client,begin(client),error="access_denied").status_code==303
    assert client.post(AUTH+"/finish").status_code==403
    state=begin(client)
    assert callback(client,state,code="private-code").status_code==303
    assert client.get(AUTH+"/status").json()["status"] in ("available","disconnected")
    assert callback(client,state,code="private-code").status_code==400
    user["id"]=B
    assert client.post(AUTH+"/finish").status_code==400
    user["id"]=A
    user["access_token"]="another"
    assert client.post(AUTH+"/finish").status_code==400
    user["access_token"]="test"
    assert client.post(AUTH+"/finish").status_code==200
    assert client.post(AUTH+"/finish").status_code==400
    assert client.get(AUTH+"/status").json()["account_label"]=="Prueba"
    for revoked in (False,True):
        row,grant=links.connection((A,CO),config)
        grant["expires"]=0
        with psycopg.connect(lab_dsn()) as db:
            db.execute("update arex_drive.connections set credentials=%s where id=%s",(config.seal((A,CO),grant),row["id"]))
        version["revoked"]=revoked
        assert client.post(AUTH+"/picker-token").status_code==(409 if revoked else 200)
    assert client.get(AUTH+"/status").json()["status"]=="expired"
    version["revoked"]=False
    login(client)
    assert client.post(AUTH+"/disconnect").status_code==204
    assert client.get(AUTH+"/status").json()["revoked_at"]
    for value in ("private-code","private-refresh","fake-secret","picker-only",state):
        assert value not in caplog.text


def test_oauth_drive_flow_and_tenant_isolation(lab, monkeypatch):
    client,user,version=lab
    assert client.get(BASE).json()["connected"] is False
    login(client)
    assert "private-refresh" not in client.get(BASE).text
    assert client.post(AUTH+"/picker-token").json()=={"access_token":"picker-only"}
    assert client.post(BASE+"/inspect",json={"file_id":"../x"}).status_code==422
    assert client.post(BASE+"/inspect",json={"file_id":"doc"}).json()["sheets"]==["Inventario","Ventas"]
    spec=dict(file_id="doc",sheet="Inventario",expected_version="1",link=True)
    preview=client.post(BASE+"/preview",json=spec)
    assert preview.status_code==200 and "dataset_id" not in preview.json()
    assert not client.get(BASE).json()["sources"]
    src=client.post(BASE+"/open",json=spec).json()
    dataset=src["dataset_id"]
    assert client.get("/api/v1/data/metadata/"+dataset).json()["rows"]==3
    with monkeypatch.context() as limited:
        limited.setattr("backend.services.data_sessions.MAX_USER_DATASETS",1)
        assert client.post(BASE+"/open",json={**spec,"link":False}).status_code==503
        assert client.get("/api/v1/data/metadata/"+dataset).status_code==200
    sid=src["provenance"]["drive"]["id"]
    path=BASE+"/sources/"+sid
    user["id"]=B
    assert not client.get(BASE).json()["connected"]
    assert client.post(path+"/open",json={}).status_code==404
    assert client.delete(path).status_code==404
    assert client.get("/api/v1/data/metadata/"+dataset).status_code==404
    user["id"]=C
    assert client.post(path+"/open",json={},headers={"X-AREX-Company":OTHER}).status_code==404
    user["id"]=A
    view = dict(tab="ventas",granularity="Mensual",include_transit=False)
    assert client.patch(path,json={"refresh_minutes":0,"dashboard":dict(view, tab="otro")}).status_code==422
    assert client.patch(path,json={"refresh_minutes":0,"dashboard":view}).status_code==204
    assert client.patch(path,json={"refresh_minutes":0,"mapping":{"codigo":"SKU"}}).status_code==204
    assert client.get(BASE).json()["sources"][0]["dashboard"] == view
    assert client.post(path+"/open",json={"current":dataset}).json()["unchanged"]
    assert client.post("/api/v1/live/analyze",json=dict(source_type="dataset",dataset_id=dataset)).status_code==422
    saved_runs = []
    monkeypatch.setattr("backend.api.routes.projected.record_projected_run", lambda *args: saved_runs.append(True))
    result=client.post("/api/v1/projected/calculate",json={**_request(dataset),"company_id":CO})
    assert result.status_code==200,result.text[:180]
    assert result.json()["google_data"] and not saved_runs
    pub=client.post("/api/v1/projected/results/"+result.json()["result_id"]+"/publish")
    assert pub.status_code==200,pub.text[:180]
    dash=client.post("/api/v1/dashboard/analysis",json={"dataset_id":pub.json()["dataset_id"]})
    assert dash.json()["categories"]["compras"]["kpis"]["suggested_units"]==result.json()["summary"]["suggested_units"]
    command = dict(name="Drive", confirm=True, request_id=str(uuid4()))
    def store(**fields):
        return client.post("/api/v1/space/save", data={"command":json.dumps({**command, **fields})})
    assert pub.json()["provenance"]["google_data"]
    assert store(dataset_id=dataset).status_code == 403
    assert store(result_id=result.json()["result_id"]).status_code == 403
    assert store(dataset_id=pub.json()["dataset_id"]).status_code == 403
    assert store(dataset_id=dataset, google_copy_authorized="true").status_code == 422
    with monkeypatch.context() as prod:
        prod.setenv("GOOGLE_REDIRECT_URI", "https://arexanalytics.com" + g.CALLBACK)
        prod.setenv("GOOGLE_CLIENT_ID", g.PRODUCTION_PROJECT + "-test.apps.googleusercontent.com")
        prod.setenv("GOOGLE_PROJECT_NUMBER", g.PRODUCTION_PROJECT)
        prod.setenv("AREX_GOOGLE_OWNER_PILOT", "true")
        prod.setenv("AREX_GOOGLE_CONNECTOR_ENABLED", "false")
        assert g.Settings.load().project == g.PRODUCTION_PROJECT
        assert store(dataset_id=dataset, google_copy_authorized=True).status_code == 403
        assert store(result_id=result.json()["result_id"], google_copy_authorized=True).status_code == 403
    assert not client.get("/api/v1/space").json()["sources"]
    reply=store(dataset_id=dataset, google_copy_authorized=True)
    assert reply.status_code==201,reply.text[:180]
    sales=client.post(BASE+"/open",json={**spec,"sheet":"Ventas","link":False}).json()
    live=client.post("/api/v1/live/analyze",json=dict(source_type="dataset",dataset_id=sales["dataset_id"]))
    assert live.json()["summary"]["unidades"]==3
    from backend.services.arex_agent.context import verify_origin
    from backend.services.data_sessions import access_data_session
    for key in (dataset,pub.json()["dataset_id"]):
        with access_data_session(key,A) as item, pytest.raises(ValueError,match="privacidad"):
            verify_origin(item,A,CO)
    from backend.services.data_editor import apply_editor_operation
    apply_editor_operation(dataset,A,"convertir_tipo",{"columna":"SKU","tipo_destino":"Texto"},0)
    version["current"]="2"
    updated=client.post(path+"/open",json={"current":dataset,"staged":True})
    assert updated.status_code==200,updated.text[:160]
    assert updated.json()["dataset_id"]!=dataset
    assert updated.json()["provenance"]["transformations"][0]["operation"]=="convertir_tipo"
    assert client.get(BASE).json()["sources"][0]["version"]=="1"
    for _ in range(2):
        assert client.post(path+"/commit",json={"dataset_id":updated.json()["dataset_id"]}).status_code==204
    assert client.get(BASE).json()["sources"][0]["version"]=="2"
    assert sum(e["status"]=="changed" for e in client.get(path+"/history").json()["events"])==1
    version["current"]="3"
    assert client.post(path+"/open",json={"current":dataset}).status_code==409
    assert client.get(BASE).json()["sources"][0]["last_status"]=="failed"
    version["current"]="2"
    assert client.post(path+"/open",json={"current":updated.json()["dataset_id"]}).json()["unchanged"]
    assert client.get(BASE).json()["sources"][0]["last_status"]!="failed"
    assert client.get("/api/v1/data/metadata/"+dataset).status_code==200
    assert client.post(AUTH+"/disconnect").status_code==204
    assert not client.get(BASE).json()["sources"]
    assert client.get("/api/v1/space").json()["sources"][0]["versions"][0]["info"]["origin"]=="Google Sheets"
    assert client.get("/api/v1/space").json()["sources"][0]["versions"][0]["info"]["google_copy_notice"] == "owner-authorized-v1"
    # Disconnecting must not remove the privacy restriction on an independent copy.
    copy_id = reply.json()["id"]
    delete_owner_data_sessions(A)
    reopened = client.post(f"/api/v1/space/{copy_id}/1/open")
    assert reopened.status_code == 200
    with access_data_session(reopened.json()["dataset_id"], A) as item:
        assert item.provenance["google_data"] is True
        with pytest.raises(ValueError, match="privacidad"):
            verify_origin(item, A, CO)


@pytest.mark.parametrize("channel", ["texto", "voz"])
def test_google_provenance_blocks_provider_before_stream(monkeypatch, channel):
    from types import SimpleNamespace
    from backend.api.routes import arex
    from backend.services.data_sessions import create_data_session

    owner = str(uuid4())
    targets = [SimpleNamespace(name=name, label=name, key="synthetic", model="test")
               for name in ("gemini", "openai", "claude")]
    monkeypatch.setattr(arex, "_settings", lambda _: SimpleNamespace(targets=lambda: targets))
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: {"id": owner})
    calls = []

    def provider(*args, **kwargs):
        calls.append(kwargs.get("provider", "gemini"))
        yield {"type": "text", "text": "synthetic"}

    monkeypatch.setattr(arex, "stream_arex_response_with_tools", provider)
    try:
        with TestClient(app) as client:
            for origin in ({"drive": {"id": "synthetic"}}, {"google_data": True}, None):
                dataset = create_data_session(owner, "synthetic.csv", pd.DataFrame({"item": [1]}),
                                              provenance=origin)
                response = client.post("/api/v1/arex/chat/stream", json={
                    "dataset_id": dataset, "data_enabled": True, "message": "Describe la tabla",
                    "channel": channel, "section": "datos-lineal",
                })
                if origin:
                    assert response.status_code == 409 and "privacidad" in response.json()["detail"]
                    assert not calls
                else:
                    assert response.status_code == 200 and calls == ["gemini"]
    finally:
        delete_owner_data_sessions(owner)


def test_reference_survives_loss_of_temporary_data_without_copy(lab):
    from backend.services.data_editor import apply_editor_operation
    client, user, version = lab
    login(client)
    before = [s["id"] for s in client.get("/api/v1/space").json()["sources"]]
    spec = dict(file_id="doc", sheet="Inventario", expected_version="1", link=True)
    data = client.post(BASE+"/open", json=spec).json()
    sid = data["provenance"]["drive"]["id"]
    apply_editor_operation(data["dataset_id"], A, "convertir_tipo",
                           {"columna":"SKU", "tipo_destino":"Texto", "preview":["unused-row"]}, 0)
    delete_owner_data_sessions(A)
    assert client.get("/api/v1/data/metadata/"+data["dataset_id"]).status_code == 404
    assert client.get(BASE).json()["sources"][0]["id"] == sid
    assert [s["id"] for s in client.get("/api/v1/space").json()["sources"]] == before
    version["current"] = "2"
    opened = client.post(BASE+"/sources/"+sid+"/open", json={})
    assert opened.status_code == 200
    origin = opened.json()["provenance"]
    assert origin["drive"]["version"] == "2"
    assert origin["transformations"] == [{"operation":"convertir_tipo",
                                         "parameters":{"columna":"SKU", "tipo_destino":"Texto"}}]
    assert [s["id"] for s in client.get("/api/v1/space").json()["sources"]] == before
    assert client.delete(BASE+"/sources/"+sid).status_code == 204
    assert client.post(BASE+"/sources/"+sid+"/open",json={}).status_code == 404


def test_denied_without_session():
    with TestClient(app,base_url=ORIGIN) as client:
        for path in (AUTH+"/connect",AUTH+"/finish",AUTH+"/picker-token",AUTH+"/disconnect",BASE+"/open"):
            assert client.post(path,json={}).status_code in (401,403)
        assert client.get(AUTH+"/status").status_code in (401,403)
        assert client.get("/api/v1/connectors/providers").status_code in (401,403)


@pytest.mark.parametrize("sep,encoding", [(";","latin1"),(",","utf-8-sig"),("\t","utf-8")])
def test_csv_rows_and_encoding(monkeypatch,sep,encoding):
    meta=dict(name="libro.csv",version="2",native=False)
    raw=_source().to_csv(index=False,sep=sep).encode(encoding)
    monkeypatch.setattr(g,"metadata",lambda *args:meta)
    monkeypatch.setattr(g,"download",lambda *args:raw)
    spec=dict(file_id="doc",sheet="",header_row=1,first_row=2,last_row=2,selection="")
    frame=g.read_frame("token",spec,meta)
    assert frame["Descripción"].tolist()==["Tuerca"]
    with pytest.raises(StorageError):
        g.read_frame("token",dict(spec,last_row=1),meta)


@pytest.mark.parametrize("patch,status", [
    (dict(trashed=True),403),(dict(capabilities={"canDownload":False}),403),
    (dict(name="x.pdf"),415),(dict(size=20971521),413)])
def test_forbidden_files(monkeypatch,patch,status):
    meta={"name":"x.csv","version":"1","capabilities":{"canDownload":True},**patch}
    monkeypatch.setattr(g,"google",lambda *a,**k:meta)
    with pytest.raises(StorageError) as exc:
        g.metadata("token","id")
    assert exc.value.status_code==status


def test_network_retry_bounded(monkeypatch):
    calls=[]
    def offline(*a,**kw):
        calls.append(1)
        raise httpx.ReadTimeout("private")
    monkeypatch.setattr(g.httpx,"stream",offline)
    monkeypatch.setattr(g,"sleep",lambda _:None)
    with pytest.raises(StorageError) as exc:
        g.metadata("token","id")
    assert "private" not in str(exc.value) and len(calls)==3
    with pytest.raises(StorageError):
        g.google(g.TOKEN,form={"code":"private"})
    assert len(calls)==4


def test_calculated_sheet_and_empty(monkeypatch):
    monkeypatch.setattr(g,"grids",lambda *_:{"Ventas":{"rowCount":2,"columnCount":4}})
    def calculated(url,**kw):
        assert kw["params"]["valueRenderOption"]=="UNFORMATTED_VALUE"
        assert kw["params"]["dateTimeRenderOption"]=="FORMATTED_STRING"
        # Simulate the response for a date, a currency cell, a percent and =B2*C2.
        return {"values":[["Fecha","Importe","Tasa","Total"],["2026-12-01",50.50,0.5,25.25]]}
    monkeypatch.setattr(g,"google",calculated)
    assert g.sheet_frame("token","doc","Ventas","",1).values.tolist()==[["2026-12-01",50.50,0.5,25.25]]
    monkeypatch.setattr(g,"google",lambda *a,**kw:{})
    with pytest.raises(StorageError):
        g.sheet_frame("token","doc","Ventas","",1)


def test_same_projection_and_concurrent_commits(lab):
    from concurrent.futures import ThreadPoolExecutor
    from backend.services.data_sessions import create_data_session,delete_data_session
    from backend.services.data_preview import cargar_dataframe_temporal
    client,user,version=lab
    login(client)
    spec=dict(file_id="doc",sheet="Inventario",expected_version="1",link=True)
    source=client.post(BASE+"/open",json=spec).json()
    from backend.services.consolidation.projects import add_data_lineal_source, ConsolidationError
    with pytest.raises(ConsolidationError,match="trazabilidad"):
        add_data_lineal_source("unused",A,CO,source["dataset_id"],"Google","current")
    data=_source()
    data["Fecha de Ultima Venta"]="2026-01-03"
    frame=cargar_dataframe_temporal("local.csv",data.to_csv(index=False).encode())[3]
    local=create_data_session(A,"local.csv",frame,CO)
    def calculate(dataset):
        result=client.post("/api/v1/projected/calculate",json={**_request(dataset),"company_id":CO})
        assert result.status_code==200
        return result.json()["summary"]
    assert calculate(local)==calculate(source["dataset_id"])
    delete_data_session(local,A)
    assert client.post(BASE+"/open",json=spec).status_code==409
    path=BASE+"/sources/"+source["provenance"]["drive"]["id"]
    assert client.post(path+"/open",json={"check_version":"1"}).json()=={"unchanged":True}
    version["current"]="2"
    candidates=[client.post(path+"/open",json={"current":source["dataset_id"],"staged":True}).json()
                for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda item:client.post(path+"/commit",json={"dataset_id":item["dataset_id"]}).status_code,
                              candidates))
    assert sorted(results)==[204,409]
    assert len(client.get(path+"/history").json()["events"])==2
    assert client.get("/api/v1/data/metadata/"+source["dataset_id"]).status_code==200
