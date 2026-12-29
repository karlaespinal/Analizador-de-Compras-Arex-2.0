"""Pruebas de aislamiento y minimización de la traza temporal AREX."""

from backend.services.arex_agent import request_trace


def test_request_trace_is_scoped_bounded_and_excludes_unapproved_fields():
    token = request_trace.bind("a" * 32)
    try:
        request_trace.mark("request.received", "started", channel="chat")
        request_trace.mark(
            "query.executed", "completed", result_row_count=3,
            alias_refs=["S1", "D2", "ROW_SECRET"],
            user_id="private-user", prompt="private prompt", rows=[{"secret": "value"}],
        )
        trace = request_trace.snapshot()
    finally:
        request_trace.reset(token)

    assert trace["request_id"] == "a" * 32
    assert trace["events"] == [
        {"stage": "request.received", "outcome": "started", "channel": "chat"},
        {"stage": "query.executed", "outcome": "completed", "result_row_count": 3,
         "alias_refs": ["S1", "D2"]},
    ]
    assert request_trace.snapshot() is None