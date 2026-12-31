"""Regression for AUD-02. No database or external service."""
from uuid import uuid4

from backend.services.consolidation import projects as p, storage


def test_persistent_cache_releases_idle_projects_only(monkeypatch):
    monkeypatch.setattr(p, "_projects", p.OrderedDict())
    clock = [1.]
    monkeypatch.setattr(p, "monotonic", lambda: clock[0])
    records = {}
    def load(key, owner, company):
        return records.get((key, owner, company))
    monkeypatch.setattr(storage, "load_project", load)
    for i in range(24):
        key, owner, company = [str(uuid4()) for _ in range(3)]
        records[key, owner, company] = dict(revision=7, sources=[], relationships=[],
            metadata=dict(name=str(i), created_at="date", updated_at="date"))
        p.get_project(key, owner, company)
    cached = list(p._projects.values())
    cached[0].active_readers = 1
    cached[1].pipelines["job"] = {"last_execution": {"status": "running"}}
    clock[0] += p.PROJECT_TTL_SECONDS + 1
    assert p.purge_expired_projects() == 22
    assert len(records) == 24
    assert p.create_project(owner, company, "nuevo")["storage_mode"] == "temporary"
    assert p.get_project(key, owner, company)["version"] == 7
    assert p.get_project(key, owner, company)["name"] == "23"
    cached[0].active_readers = 0
    cached[1].pipelines["job"]["last_execution"]["status"] = "failed"
    assert p.purge_expired_projects() == 2
