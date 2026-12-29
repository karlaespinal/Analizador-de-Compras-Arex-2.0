"""Contratos de preferencias de apariencia por usuario."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


FontFamily = Literal[
    "Inter",
    "Roboto",
    "Open Sans",
    "Lato",
    "Nunito Sans",
    "Source Sans 3",
    "Arial",
    "System Default",
]
FontSize = Literal[12, 13, 14, 15, 16, 18, 20]


class AppearancePreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    font_family: FontFamily = "Inter"
    base_size_px: FontSize = 14
    advanced_analysis_visible: bool = False
