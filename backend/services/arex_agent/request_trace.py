"""Traza temporal, acotada y sin datos empresariales para solicitudes AREX."""

from contextvars import ContextVar, Token
import json
import logging
import re


_LOGGER = logging.getLogger(__name__)
_TRACE: ContextVar[dict | None] = ContextVar("arex_request_trace", default=None)
_MAX_EVENTS = 48
_ALIAS = re.compile(r"^[SDMHNR][1-9][0-9]{0,2}$")
_FIELD_PATH = re.compile(r"^[A-Za-z0-9_.\[\]-]{1,80}$")
_STAGES = {
    "request.received", "project.context", "intent.classified", "tool.selected",
    "authorization.checked", "sources.selected", "manifest.resolved", "catalog.validated",
    "semantic.discovery", "memory.recovered", "provider.planning", "provider.proposal",
    "plan.alias_resolution", "plan.measure_validation", "plan.dimension_validation",
    "plan.relationship_validation", "plan.compiled", "query.executed", "query.reconciled",
    "result.assembled", "presentation.generated", "request.failed", "http.response",
}
_OUTCOMES = {"started", "completed", "failed", "blocked", "skipped", "recovered"}
_SAFE_FIELDS = {
    "channel", "intent", "tool", "revision", "source_count", "selected_source_count",
    "profiled_source_count", "candidate_count", "dimension_count", "measure_count",
    "relationship_count", "confirmed_relationship_count", "memory_status", "repair_count",
    "temporary_dimension_count", "source_scope", "source_resolution",
    "proposal_status", "failure_category", "contract", "requested_dimension_count",
    "requested_measure_count", "temporary_measure_count", "result_row_count",
    "result_column_count", "chart_type", "reconciliation", "certification", "http_status",
    "alias_counts", "alias_refs", "rejected_paths",
}
_ENUM_FIELDS = {
    "channel": {"chat", "voice", "project_panel"},
    "intent": {"local", "semantic_analytics", "sources", "profile", "discovery", "relationships",
               "quality", "sales_by_family", "sales_analysis", "model", "consolidation", "dashboard",
               "publication_request", "measure_persistence", "export_request"},
    "memory_status": {"started", "reused", "invalidated", "invalidated_and_restarted", "unavailable",
                      "disabled", "empty", "expired"},
    "source_scope": {"project_selected", "explicit_restricted"},
    "source_resolution": {"not_requested", "resolved", "not_selected", "ambiguous"},
    "proposal_status": {"ready", "clarification", "blocked", "schema_mismatch", "invalid_json",
                        "response_too_large"},
    "failure_category": {"measure_or_catalog_reference", "formula_scope_or_numeric_column_validation",
                          "unsupported_query_or_unconfirmed_relationship", "query_contract_mismatch",
                          "unknown_reference_or_parameter", "invalid_reference", "source_not_in_selection",
                          "ambiguous_source_name", "provider_error", "semantic_planning_error",
                          "catalog_or_project_error", "authorization_error", "analytics_engine_error"},
    "contract": {"AnalyticsQueryRequest"},
    "chart_type": {"table", "kpi", "bar_horizontal", "column", "line", "area", "grouped_bar",
                    "stacked_bar", "matrix", "none"},
    "reconciliation": {"not_applicable", "reconciled", "partially_reconciled", "not_reconciled"},
    "certification": {"engine_validated", "not_certified"},
}
_COUNT_FIELDS = {
    "revision", "source_count", "selected_source_count", "profiled_source_count", "candidate_count",
    "dimension_count", "measure_count", "relationship_count", "confirmed_relationship_count",
    "temporary_dimension_count",
    "repair_count", "requested_dimension_count", "requested_measure_count", "temporary_measure_count",
    "result_row_count", "result_column_count", "http_status",
}


def bind(request_ref: str) -> Token:
    return _TRACE.set({"request_id": request_ref, "events": []})


def reset(token: Token) -> None:
    _TRACE.reset(token)


def request_ref() -> str | None:
    current = _TRACE.get()
    return current["request_id"] if current else None


def _safe_detail(name: str, value):
    if name not in _SAFE_FIELDS:
        return None
    if name in _COUNT_FIELDS:
        return value if type(value) is int and 0 <= value <= 10_000_000 else None
    if name in _ENUM_FIELDS:
        return value if isinstance(value, str) and value in _ENUM_FIELDS[name] else None
    if name == "tool":
        return value if isinstance(value, str) and re.fullmatch(r"[a-z_]{1,48}", value) else None
    if name in {"alias_refs", "rejected_paths"}:
        if not isinstance(value, (list, tuple)):
            return None
        pattern = _ALIAS if name == "alias_refs" else _FIELD_PATH
        return [item for item in value[:30] if isinstance(item, str) and pattern.fullmatch(item)]
    if name == "alias_counts" and isinstance(value, dict):
        return {key: count for key, count in value.items()
                if key in {"sources", "dimensions", "measures", "hierarchies"}
                and type(count) is int and 0 <= count <= 10_000}
    return None


def mark(stage: str, outcome: str = "completed", **details) -> None:
    current = _TRACE.get()
    if current is None or stage not in _STAGES or outcome not in _OUTCOMES:
        return
    event = {"stage": stage, "outcome": outcome}
    for name, value in details.items():
        safe = _safe_detail(name, value)
        if safe is not None:
            event[name] = safe
    events = current["events"]
    if len(events) >= _MAX_EVENTS:
        return
    events.append(event)
    _LOGGER.info("AREX_TRACE request=%s event=%s", current["request_id"],
                 json.dumps(event, ensure_ascii=True, separators=(",", ":"), allow_nan=False))


def snapshot() -> dict | None:
    current = _TRACE.get()
    if current is None:
        return None
    return {"request_id": current["request_id"], "events": [dict(item) for item in current["events"]]}