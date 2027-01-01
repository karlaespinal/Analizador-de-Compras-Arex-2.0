"""OAuth return is only a handoff. A fresh authenticated request must redeem the code."""
import base64
import hashlib
import json
import secrets
from urllib.parse import urlencode

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from backend.api.routes.drive import context
from backend.api.routes.workspace import scope
from backend.services import drive_google as google, drive_sources as links
from backend.services.arex_agent.storage import StorageError
from backend.services.connectors import REGISTRY

router = APIRouter(tags=["AREX Data Connectors"])
callback_router = APIRouter(tags=["Autorización Google"])
BASE = "/integrations/google"
COOKIE = "arex_google_flow"
PROVIDER = REGISTRY["google"]


class Authorization(BaseModel):
    authorization_url: str


class PickerToken(BaseModel):
    access_token: str


def digest(value):
    return hashlib.sha256(value.encode()).digest()


def invalid():
    return StorageError("La solicitud de Google expiró o no corresponde a esta sesión. Vuelve a conectar.",400)


@router.get("/connectors/providers")
def providers(principal=Depends(scope)):
    ctx = (principal[0]["id"], principal[1])
    result = []
    for key, item in REGISTRY.items():
        config = item.settings()
        enabled = bool(config) and (key != "google" or links.allowed(ctx, config))
        result.append({"id": key, "name": item.name, "enabled": enabled})
    return result


@router.get(BASE+"/status")
def status(principal=Depends(scope)):
    config = PROVIDER.settings()
    if not config or not links.allowed((principal[0]["id"], principal[1]), config):
        return {"enabled":False,"status":"disabled"}
    return {"enabled":True,"origin":config.origin,**PROVIDER.status((principal[0]["id"],principal[1]))}


@router.post(BASE+"/connect",response_model=Authorization)
def start(request: Request, response: Response, principal=Depends(scope), auth=Depends(context)):
    ctx, config = auth
    if config.project == google.PRODUCTION_PROJECT and request.headers.get("x-arex-google-consent") != "drive-read-v1":
        raise StorageError("Revisa el aviso de privacidad antes de continuar con Google.", 403)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(digest(verifier)).decode().rstrip("=")
    with links.cursor(ctx,True) as cur:
        cur.execute("delete from oauth_states where owner_id=%s and company_id=%s",ctx)
        cur.execute("""insert into oauth_states(owner_id,company_id,state_hash,session_hash,verifier)
                    values(%s,%s,%s,%s,%s)""",(*ctx,digest(state),digest(principal[0]["access_token"]),
                    config.seal(ctx,verifier)))
        links.audit(cur,ctx,"started")
    cookie = config.vault.encrypt(json.dumps([*ctx,state]).encode()).decode()
    response.set_cookie(COOKIE,cookie,max_age=300,httponly=True,samesite="lax",
                        secure=config.origin.startswith("https:"),path="/api/v1"+BASE)
    params = dict(client_id=config.client,redirect_uri=config.redirect,response_type="code",
                  access_type="offline",prompt="consent select_account",scope=google.SCOPE,state=state,
                  code_challenge=challenge,code_challenge_method="S256",include_granted_scopes="false")
    return {"authorization_url":"https://accounts.google.com/o/oauth2/v2/auth?"+urlencode(params)}


def flow_cookie(request,config):
    try:
        owner,company,state = json.loads(config.vault.decrypt(request.cookies.get(COOKIE,"").encode(),ttl=300))
        return (owner,company),state
    except (InvalidToken,ValueError,TypeError):
        raise invalid() from None


@callback_router.get(BASE+"/callback",response_class=RedirectResponse,status_code=303)
def callback(request: Request):
    config = PROVIDER.settings()
    params = request.state.google_query
    if not config or str(request.url).split("?")[0] != config.redirect:
        raise invalid()
    ctx,state = flow_cookie(request,config)
    if params.getlist("state") != [state] or not links.allowed(ctx, config):
        raise invalid()
    codes = params.getlist("code")
    denied = "error" in params
    if not denied and (len(codes)!=1 or not 0<len(codes[0])<=4096):
        raise invalid()
    with links.cursor(ctx,True) as cur:
        cur.execute("""update oauth_states set reply=%s where owner_id=%s and company_id=%s and
                    state_hash=%s and expires_at>now() and reply is null""",
                    (config.seal(ctx,None if denied else codes[0]),*ctx,digest(state)))
        if not cur.rowcount:
            raise invalid()
        if denied:
            links.audit(cur,ctx,"denied")
    return RedirectResponse("/api/v1"+BASE+"/complete",303,headers={"Referrer-Policy":"no-referrer"})


@callback_router.get(BASE+"/complete",response_class=HTMLResponse,include_in_schema=False)
def complete():
    nonce = secrets.token_urlsafe(24)
    return HTMLResponse(f"""<!doctype html><html lang="es"><meta charset="utf-8"><title>AREX</title>
        <p>Vuelve a AREX para consultar el estado de la conexión.</p>
        <script nonce="{nonce}">new BroadcastChannel('arex-google-return').postMessage('finish')
        window.close()</script></html>""",headers={"Referrer-Policy":"no-referrer",
        "Content-Security-Policy":f"default-src 'none'; script-src 'nonce-{nonce}'; frame-ancestors 'none'"})


@router.post(BASE+"/finish")
def finish(request: Request, response: Response, principal=Depends(scope), auth=Depends(context)):
    ctx,config = auth
    bound,state = flow_cookie(request,config)
    if ctx!=bound:
        raise invalid()
    with links.cursor(ctx,True) as cur:
        row = cur.execute("""delete from oauth_states where owner_id=%s and company_id=%s
            and state_hash=%s and session_hash=%s and expires_at>now() and reply is not null
            returning verifier,reply""",(*ctx,digest(state),digest(principal[0]["access_token"]))).fetchone()
    if not row:
        raise invalid()
    response.delete_cookie(COOKIE,path="/api/v1"+BASE)
    code = config.unseal(ctx,row["reply"])
    if not code:
        raise StorageError("No se autorizó el acceso a Google Drive.",403)
    try:
        PROVIDER.connect(ctx,config,code,config.unseal(ctx,row["verifier"]))
    except StorageError:
        links.log(ctx,"failed")
        raise
    return {"connected":True}


@router.post(BASE+"/picker-token",response_model=PickerToken)
def picker(auth=Depends(context)):
    token = PROVIDER.access(*auth)[1]
    links.log(auth[0],"picker")
    return {"access_token":token}


@router.post(BASE+"/disconnect",status_code=204)
def disconnect(auth=Depends(context)):
    PROVIDER.disconnect(*auth)
