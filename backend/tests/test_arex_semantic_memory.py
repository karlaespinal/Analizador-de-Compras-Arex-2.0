from backend.services.arex_agent import semantic_memory


def setup_function():
    semantic_memory.clear()


def teardown_function():
    semantic_memory.clear()


def test_memory_is_scoped_to_user_company_project_and_conversation():
    state = {"query_summary": {"measures": ["Ventas"]}, "temporary_measures": []}
    assert semantic_memory.save("u1", "c1", "p1", "chat1", 4, ["s1", "s2"], state)

    loaded, status = semantic_memory.load("u1", "c1", "p1", "chat1", 4, ["s1", "s2"])
    assert status == "reused" and loaded == state
    loaded["query_summary"]["measures"].append("Mutación local")
    assert semantic_memory.load("u1", "c1", "p1", "chat1", 4, ["s1", "s2"])[0] == state

    for owner, company, project, conversation in (
        ("u2", "c1", "p1", "chat1"), ("u1", "c2", "p1", "chat1"),
        ("u1", "c1", "p2", "chat1"), ("u1", "c1", "p1", "chat2"),
    ):
        assert semantic_memory.load(owner, company, project, conversation, 4, ["s1", "s2"]) == (None, "empty")


def test_revision_or_source_changes_invalidate_context():
    assert semantic_memory.save("u", None, "p", "chat", 3, ["s1", "s2"], {"query": {}})
    assert semantic_memory.load("u", None, "p", "chat", 4, ["s1", "s2"]) == (None, "invalidated")

    assert semantic_memory.save("u", None, "p", "chat", 4, ["s1", "s2"], {"query": {}})
    assert semantic_memory.load("u", None, "p", "chat", 4, ["s2", "s1"]) == (None, "invalidated")


def test_memory_expiry_lru_and_size_limits(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(semantic_memory, "_clock", lambda: now[0])
    monkeypatch.setattr(semantic_memory, "MAX_ENTRIES", 2)
    assert semantic_memory.save("u", None, "p", "first", 1, [], {"query": {}})
    assert semantic_memory.save("u", None, "p", "second", 1, [], {"query": {}})
    semantic_memory.load("u", None, "p", "first", 1, [])
    assert semantic_memory.save("u", None, "p", "third", 1, [], {"query": {}})
    assert semantic_memory.load("u", None, "p", "second", 1, []) == (None, "empty")

    now[0] = semantic_memory.TTL_SECONDS + 1
    assert semantic_memory.load("u", None, "p", "first", 1, []) == (None, "expired")
    monkeypatch.setattr(semantic_memory, "MAX_STATE_CHARS", 20)
    assert not semantic_memory.save("u", None, "p", "large", 1, [], {"query": "x" * 100})
    assert not semantic_memory.save("u", None, "p", None, 1, [], {"query": {}})
    assert semantic_memory.load("u", None, "p", None, 1, []) == (None, "unavailable")