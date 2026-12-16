"""Esquemas de estado del servicio."""

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str