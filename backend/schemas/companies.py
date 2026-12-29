"""Esquemas de administración multiempresa."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator


class CompanyMemberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    role_code: Literal["admin_empresa", "analista", "usuario_estandar"]

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.strip().casefold()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", normalized):
            raise ValueError("Escribe un correo electrónico válido.")
        return normalized


class CompanyMemberUpdateRequest(CompanyMemberRequest):
    active: bool


class GlobalBlockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    blocked: StrictBool
