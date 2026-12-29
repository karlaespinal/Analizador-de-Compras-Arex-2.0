"""Controles F4 sin conexión. La batería real con RLS está en arex_f4_lab."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend.schemas.arex import ProjectRunRequest
from backend.services.arex_agent import project_runs as runs
from backend.tests.test_arex_project_preview import qa

BASE = "/api/v1/arex/project-runs"


def payload():
    return dict(request_id=str(uuid4()), project=dict(storage_mode="persistent", project_id=str(uuid4()),
                source_ids=[str(uuid4()), str(uuid4())], revision=1))


@pytest.mark.parametrize("extra", [
    {"api_key": "secret"}, {"history": []}, {"company_id": "a"}, {"channel": "voz"},
    {"voice_provider": "gemini"}, {"sales_options": {"expression": "unknown"}}, {"scope": "user"},
])
def test_closed_plan(extra):
    with pytest.raises(ValidationError):
        ProjectRunRequest(**payload(), **extra)


def test_no_implicit_save_or_remote_database(qa, monkeypatch):
    _, client = qa
    monkeypatch.delenv("AREX_F4_LOCAL", raising=False)
    valid = payload()
    assert client.post(BASE, json=valid).status_code == 404
    assert client.get(BASE, params={"project_id": valid["project"]["project_id"]}).json() == {"enabled": False, "runs": []}
    monkeypatch.setenv("AREX_F4_LOCAL", "1")
    for address in ("", "host=example.invalid", "host=127.0.0.1 hostaddr=192.0.2.1", "service=other host=127.0.0.1"):
        monkeypatch.setenv("AREX_AGENT_DATABASE_URL", address)
        assert not runs.enabled()
    for field, value in [("storage_mode", "temporary"), ("revision", 0), ("source_ids", [])]:
        with pytest.raises(ValidationError):
            ProjectRunRequest(**{**valid, "project": {**valid["project"], field: value}})


def test_reservation_is_bound_to_holder_step_plan_and_generation():
    ticket = dict(holder=uuid4(), step=1, generation=2, digest="approved")
    row = dict(**ticket, leased=True, status="running")
    assert runs._owns(row, ticket)
    for key, value in dict(step=0, generation=3, holder=uuid4(), digest="other", leased=False, status="cancelled").items():
        assert not runs._owns({**row, key: value}, ticket)


def test_ticket_integrity_and_channel(monkeypatch):
    user = str(uuid4())
    data = payload()
    request = ProjectRunRequest(**data, channel="voz", voice_provider="gemini")
    stored = dict(actor=user, request=request.model_dump(), version=runs.VERSION)
    row = dict(plan=stored, digest=runs.digest(stored), request_id=request.request_id, actor=user,
               project_id=request.project.project_id, revision=1)
    assert runs._plan(row, None) == request
    assert not runs._key_ready(user, request)
    assert runs._key_ready(user, ProjectRunRequest(**data))
    with pytest.raises(runs.RunError):
        runs._plan(row, str(uuid4()))
    stored["request"]["project"]["revision"] = 2
    with pytest.raises(runs.RunError):
        runs._plan(row, None)


def test_retries_are_bounded_and_do_not_leak_details(monkeypatch):
    receipt = []
    monkeypatch.setattr(runs, "claim", lambda *args, **kw: {"step": 0})
    def fail(*args):
        raise runs.storage.StorageError("PRIVATE", 503)
    def finish(*args):
        receipt.append(args[-2:])
        return .01 if len(receipt) < 3 else False
    monkeypatch.setattr(runs, "_work", fail)
    monkeypatch.setattr(runs, "finish", finish)
    runs.consume("a", None, "b")
    assert receipt == [("retry", None)] * 3


def test_reject_concurrent_submission_when_executor_is_full(monkeypatch):
    from threading import BoundedSemaphore
    semaphore = BoundedSemaphore(1)
    monkeypatch.setattr(runs, "_CAPACITY", semaphore)
    with semaphore:
        assert not runs.schedule("a", None, "b")
