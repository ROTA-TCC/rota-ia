from __future__ import annotations

from app.core.config import Settings


def test_settings_parses_csv_lists(monkeypatch):
    monkeypatch.setenv("ROTAS_CORS_ORIGINS", "http://a.test, http://b.test")
    monkeypatch.setenv("ROTAS_OVERPASS_HOSTS", "https://one.test/api,https://two.test/api")
    monkeypatch.setenv("ROTAS_POI_DEFAULT_CATEGORIES", "cafe,park")

    settings = Settings(_env_file=None)

    assert settings.cors_origins == ["http://a.test", "http://b.test"]
    assert settings.overpass_hosts == ["https://one.test/api", "https://two.test/api"]
    assert settings.poi_default_categories == ["cafe", "park"]


def test_settings_parses_json_lists(monkeypatch):
    monkeypatch.setenv("ROTAS_CORS_ORIGINS", '["http://a.test", "http://b.test"]')

    settings = Settings(_env_file=None)

    assert settings.cors_origins == ["http://a.test", "http://b.test"]
