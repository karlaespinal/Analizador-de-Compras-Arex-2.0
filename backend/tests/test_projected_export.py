from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import load_workbook

from backend.services.projected_export import write_projected_xlsx


def test_xlsx_export_splits_rows_and_columns_without_losing_data(tmp_path: Path) -> None:
    dataframe = pd.DataFrame({
        "Código": [f"SKU-{index}" for index in range(6)],
        "Descripción": [f"Artículo {index}" for index in range(6)],
        "Stock": list(range(10, 16)),
    })
    positions = np.array([5, 3, 1, 4, 2])
    output = tmp_path / "proyectado.xlsx"

    write_projected_xlsx(dataframe, positions, output, rows_per_sheet=2, columns_per_sheet=2)

    workbook = load_workbook(output, read_only=True, data_only=True)
    try:
        assert len(workbook.sheetnames) == 6
        expected_codes = ["SKU-5", "SKU-3", "SKU-1", "SKU-4", "SKU-2"]
        actual_codes = []
        actual_stocks = []
        for sheet_name in workbook.sheetnames:
            sheet = workbook[sheet_name]
            rows = list(sheet.iter_rows(values_only=True))
            headers = rows[0]
            if "Código" in headers:
                code_index = headers.index("Código")
                actual_codes.extend(row[code_index] for row in rows[1:])
            if "Stock" in headers:
                stock_index = headers.index("Stock")
                actual_stocks.extend(row[stock_index] for row in rows[1:])
        assert actual_codes == expected_codes
        assert actual_stocks == [15, 13, 11, 14, 12]
    finally:
        workbook.close()
