"""Test-only overrides. Mount read-only in a disposable Docker test; never included in the image."""
import os
from uuid import UUID

if (os.getenv("AREX_ENV")!="test" or os.getenv("AREX_SPACE_STORE")!="local"
        or os.getenv("AREX_AGENT_DATABASE_URL","").split("@")[-1]!="arex-space-lab-2774:5432/space_test"):
    raise SystemExit("Isolated test network required")

import uvicorn
from backend.main import app,FRONTEND_DIR
from backend.security import get_current_user
from backend import dataset_access
from backend.api.routes import workspace, projected
from infra.start import install_frontend, ApiConcurrency
from fastapi import HTTPException,Header
from backend.services.projected_settings import ProjectedSettingsError

user_id = str(UUID(int=1))
company_id = str(UUID(int=10))


def synthetic(authorization:str=Header("")):
    if authorization!="Bearer synthetic-lab":
        raise HTTPException(401,"Lab only")
    return {"id":user_id,"access_token":"synthetic-lab"}


def check(user,company):
    if company!=company_id:
        raise ProjectedSettingsError("Test company only",403)


app.dependency_overrides[get_current_user]=synthetic
dataset_access.verify_projected_company=workspace.verify_projected_company=check
workspace.verify_projected_company_write=projected.verify_projected_company=check
projected.record_projected_run=lambda *args:None
install_frontend(app,FRONTEND_DIR,"https://example.invalid","sb_publishable_mock")
app.add_middleware(ApiConcurrency,limit=16)
uvicorn.run(app,host="0.0.0.0",port=8080,access_log=False,limit_concurrency=144)
