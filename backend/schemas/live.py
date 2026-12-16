"""Contrato de solicitudes para el monitor comercial En vivo."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LiveAnalysisRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    source_type: Literal["dataset", "sql"]
    dataset_id: str | None = Field(default=None, max_length=64)
    connection_id: str | None = Field(default=None, max_length=64)
    schema_name: str | None = Field(default=None, alias="schema", max_length=128)
    table: str | None = Field(default=None, max_length=128)
    date_column: str | None = Field(default=None, max_length=128)
    article_column: str | None = Field(default=None, max_length=128)
    quantity_column: str | None = Field(default=None, max_length=128)
    umbral_pico: float = Field(default=2.0, ge=1.0, le=4.0)
    ventana_dias: Literal[7, 14, 30, 60, 90] = 30
    dias_cobertura: int = Field(default=30, ge=7, le=120)

    @model_validator(mode="after")
    def validate_source(self) -> "LiveAnalysisRequest":
        if self.source_type == "dataset":
            if not self.dataset_id or self.connection_id or self.table:
                raise ValueError("Selecciona una única carga temporal para analizar.")
        elif not self.connection_id or not self.table or self.dataset_id:
            raise ValueError("Selecciona una conexión SQL activa y una tabla o vista.")

        selected_fields = (self.date_column, self.article_column, self.quantity_column)
        if any(selected_fields) and not all(selected_fields):
            raise ValueError("Indica las tres columnas de fecha, artículo y cantidad, o deja que AREX las detecte.")
        return self