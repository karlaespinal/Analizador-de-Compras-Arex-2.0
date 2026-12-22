"""Synthetic model diagnostics benchmark; it never enables or contacts PostgreSQL."""

from __future__ import annotations

from time import perf_counter

import pandas as pd

from backend.services.consolidation import modeler, projects


COLUMNS_PER_TABLE = 10
BENCHMARK_CASES = ((6, 1_000), (6, 10_000), (6, 50_000), (20, 1_000), (40, 1_000))


def run() -> None:
    for table_count, rows_per_table in BENCHMARK_CASES:
        owner_id = f"modeler-benchmark-{table_count}-{rows_per_table}"
        project = projects.create_project(owner_id, None, f"Synthetic {table_count} x {rows_per_table}")
        project_id = project["project_id"]
        try:
            definitions = []
            input_bytes = 0
            for table_index in range(table_count):
                frame = pd.DataFrame({
                    "row_key": range(rows_per_table),
                    "amount": [float((row + table_index) % 97) for row in range(rows_per_table)],
                    "period": pd.date_range("2025-01-01", periods=rows_per_table, freq="h"),
                    "category": [f"group-{row % 12}" for row in range(rows_per_table)],
                    **{
                        f"value_{column_index}": [(row * (column_index + 1)) % 101 for row in range(rows_per_table)]
                        for column_index in range(COLUMNS_PER_TABLE - 4)
                    },
                })
                input_bytes += int(frame.memory_usage(index=True, deep=True).sum())
                definitions.append((f"table-{table_index}.csv", None, f"Table {table_index + 1}", frame))
            sources = projects.add_uploaded_sources(project_id, owner_id, None, definitions)
            for source in sources[1:min(6, len(sources))]:
                projects.create_relationship(project_id, owner_id, None, {
                    "relationship_id": f"benchmark-{sources[0]['source_id']}-{source['source_id']}",
                    "source_id": sources[0]["source_id"],
                    "source_columns": ["row_key"],
                    "target_id": source["source_id"],
                    "target_columns": ["row_key"],
                    "cardinality": "1:1",
                    "filter_direction": "single",
                    "status": "confirmed",
                    "created_by": "manual",
                    "validation_state": "full",
                })
            model = {
                "tables": [
                    {"source_id": source["source_id"], "x": index * 10, "y": index * 10,
                     "expanded": True, "classification": "unclassified"}
                    for index, source in enumerate(sources)
                ],
                "viewport": {"x": 0, "y": 0, "zoom": 1},
            }
            model_revision = projects.get_model_configuration(project_id, owner_id, None)["revision"]
            projects.update_model_configuration(project_id, owner_id, None, model, expected_revision=model_revision)
            started = perf_counter()
            result = modeler.validate_model(project_id, owner_id, None)
            elapsed_ms = (perf_counter() - started) * 1_000
            print(
                f"tables={table_count} rows_per_table={rows_per_table} "
                f"columns_per_table={COLUMNS_PER_TABLE} input_bytes={input_bytes} "
                f"confirmed_relationships={min(5, table_count - 1)} elapsed_ms={elapsed_ms:.1f} "
                f"errors={result['counts']['error']} warnings={result['counts']['warning']}"
            )
        finally:
            projects.delete_project(project_id, owner_id, None)


if __name__ == "__main__":
    run()