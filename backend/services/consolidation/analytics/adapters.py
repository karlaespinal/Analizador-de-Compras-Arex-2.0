"""Interfaz interna común para motores tabulares autorizados."""

from __future__ import annotations

from typing import Protocol

import pandas as pd


class AnalyticsExecutionAdapter(Protocol):
    """Operaciones tabulares mínimas que necesita el planificador semántico."""

    name: str

    def project(self, frame: pd.DataFrame, columns: list[str]) -> pd.DataFrame: ...

    def filter(self, frame: pd.DataFrame, mask: pd.Series) -> pd.DataFrame: ...

    def left_join(
        self,
        left: pd.DataFrame,
        right: pd.DataFrame,
        left_keys: list[str],
        right_keys: list[str],
    ) -> pd.DataFrame: ...

    def group(self, frame: pd.DataFrame, columns: list[str]): ...


class PandasExecutionAdapter:
    """Implementación de referencia; delega tipos y agregaciones a Pandas."""

    name = "pandas"

    def project(self, frame: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
        return frame.loc[:, columns] if columns else frame.iloc[:, 0:0]

    def filter(self, frame: pd.DataFrame, mask: pd.Series) -> pd.DataFrame:
        return frame.loc[mask]

    def left_join(
        self,
        left: pd.DataFrame,
        right: pd.DataFrame,
        left_keys: list[str],
        right_keys: list[str],
    ) -> pd.DataFrame:
        return left.merge(
            right,
            how="left",
            left_on=left_keys,
            right_on=right_keys,
            sort=False,
            validate="many_to_one",
        )

    def group(self, frame: pd.DataFrame, columns: list[str]):
        return frame.groupby(columns, dropna=False, sort=False, observed=True)


PANDAS_ADAPTER = PandasExecutionAdapter()