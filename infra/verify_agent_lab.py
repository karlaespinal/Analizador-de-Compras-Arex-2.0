"""Comprobación manual antes y después del reinicio del laboratorio local."""
import argparse
import json
from io import BytesIO
from uuid import uuid4

import httpx
from openpyxl import Workbook
from infra.agent_lab import API, ORIGIN, LAB, config


def checked(response):
    if not response.is_success:
        raise RuntimeError(f"{response.request.url.path} devolvió HTTP {response.status_code}")
    return response.json()


def login():
    with httpx.Client(base_url=API, trust_env=False, headers={"apikey": config()["SUPABASE_ANON_KEY"]}) as auth:
        account = json.loads((LAB / "test-user.json").read_text())
        session = checked(auth.post("/auth/v1/token?grant_type=password", json=account))
        token = session["access_token"]
        auth.headers["Authorization"] = "Bearer " + token
        info = checked(auth.post("/rest/v1/rpc/obtener_contexto_usuario", json={}))
        company = info["membresias"][0]["empresa_id"]
        assert info["membresias"][0]["rol"]["codigo"] == "admin_empresa"
        return token, company


def verify(prepare):
    token, company = login()
    with httpx.Client(base_url=ORIGIN + "/api/v1/", timeout=30, trust_env=False,
                      headers={"Authorization": "Bearer " + token, "X-AREX-Company": company}) as api:
        params = {"company_id": company}
        endpoint = "arex/configuration/capabilities"
        path = LAB / "verification.json"
        capabilities = checked(api.get(endpoint, params=params))
        assert capabilities["storage"] == "supabase" and capabilities["editable"]
        if prepare:
            options = dict(capabilities["options"], delete=False, history=True, edit=True, query=True)
            capabilities = checked(api.put(endpoint, params={**params, "revision": capabilities["revision"]},
                                           json=options))
            book = Workbook()
            book.active.append(["SKU", "Stock", "M.3", "M.2", "M.1"])
            code = "LAB-" + uuid4().hex[:8]
            book.active.append([code, 8, 4, 7, 5])
            book.active.append(["LAB-2", 10, 3, 5, 2])
            contents = BytesIO()
            book.save(contents)
            data = checked(api.post("data/preview", files={"file": ("ensayo.xlsx", contents.getvalue())}, data=params))
            calc = checked(api.post("projected/calculate", json={**params, "source_type": "dataset",
                           "dataset_id": data["dataset_id"], "mapping": {"codigo": "SKU", "stock": "Stock"},
                           "config": {"hist": 3, "leadtime": 7, "seguridad": 20, "servicio": 95}}))
            p = checked(api.post("arex/projected/preview", json={**params, "result_id": calc["result_id"], "version": 0,
                        "operaciones": [{"op": "update_row", "where_column": "Código", "where_value": code,
                                        "column": "Sugerido de compra", "value": 47}]}))
            result = checked(api.post("arex/actions/" + p["proposal_id"] + "/apply", json=params))
            assert result["version"] == 1
            path.write_text(json.dumps({"capabilities": capabilities, "proposal": p["proposal_id"], "code": code}))
        expected = json.loads(path.read_text())
        assert expected["capabilities"] == capabilities and not capabilities["options"]["delete"]
        events = checked(api.get("arex/history", params=params))
        match = [e for e in events if e["operation_id"] == expected["proposal"] and e["status"] == "applied"]
        assert len(match) == 1 and match[0]["company"] == company
        sample = match[0]["after_sample"][0]
        assert sample["Código"] == expected["code"] and sample["Cantidad ajustada"] == 47
        print("Supabase local verificado", "revision", capabilities["revision"], "opciones", len(capabilities["options"]),
              "eliminar", capabilities["options"]["delete"], "eventos", len(events), "codigo", expected["code"],
              "cantidad", sample["Cantidad ajustada"], "operacion", expected["proposal"][:8])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare", action="store_true", help="Generar una revisión y una operación de prueba locales")
    verify(parser.parse_args().prepare)
