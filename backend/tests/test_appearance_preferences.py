from __future__ import annotations

from backend.schemas.appearance import AppearancePreferences
from backend.services import appearance


class _Result:
    def __init__(self, data):
        self.data = data


class _Postgrest:
    def auth(self, _token):
        return None


class _AppearanceQuery:
    def __init__(self, store):
        self.store = store
        self.filters = {}
        self.values = None

    def select(self, _columns):
        return self

    def eq(self, column, value):
        self.filters[column] = value
        return self

    def limit(self, _count):
        return self

    def upsert(self, values, on_conflict):
        assert on_conflict == "usuario_id"
        self.values = values
        return self

    def execute(self):
        if self.values is not None:
            self.store[self.values["usuario_id"]] = self.values
            return _Result([self.values])
        row = self.store.get(self.filters["usuario_id"])
        selected = ("font_family", "base_size_px", "advanced_analysis_visible")
        return _Result([{key: row[key] for key in selected}] if row else [])


class _Client:
    def __init__(self, store):
        self.store = store
        self.postgrest = _Postgrest()

    def table(self, name):
        assert name == "preferencias_apariencia"
        return _AppearanceQuery(self.store)


def test_appearance_preferences_are_isolated_by_user(monkeypatch):
    store = {}
    client = _Client(store)
    monkeypatch.setattr(appearance, "get_supabase_credentials", lambda: ("https://supabase.test", "anon"))
    monkeypatch.setattr(appearance, "_create_client", lambda _credentials: client)

    user_a = {"id": "user-a", "access_token": "token-a"}
    user_b = {"id": "user-b", "access_token": "token-b"}
    saved_a = appearance.save_appearance(
        user_a, AppearancePreferences(font_family="Roboto", base_size_px=18, advanced_analysis_visible=True),
    )

    assert saved_a == {"font_family": "Roboto", "base_size_px": 18, "advanced_analysis_visible": True}
    assert appearance.read_appearance(user_a) == saved_a
    assert appearance.read_appearance(user_b) == AppearancePreferences().model_dump()

    appearance.save_appearance(
        user_b, AppearancePreferences(font_family="Lato", base_size_px=12, advanced_analysis_visible=False),
    )
    assert appearance.read_appearance(user_a) == saved_a
    assert appearance.read_appearance(user_b) == {
        "font_family": "Lato", "base_size_px": 12, "advanced_analysis_visible": False,
    }


def test_appearance_schema_restricts_font_names_and_size_steps():
    preferences = AppearancePreferences(font_family="System Default", base_size_px=20, advanced_analysis_visible=True)
    assert preferences.base_size_px == 20
    assert preferences.advanced_analysis_visible is True

    for invalid in (
        {"font_family": "Comic Sans"},
        {"base_size_px": 17},
        {"font_family": "Inter", "unexpected": True},
    ):
        try:
            AppearancePreferences.model_validate(invalid)
        except Exception:
            continue
        raise AssertionError(f"El esquema aceptó una preferencia inválida: {invalid}")
