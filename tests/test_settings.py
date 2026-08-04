"""SettingsService testleri.

SettingsService CRUD işlemleri ve Evolution'a özel yardımcı
metotların fallback davranışını test eder.
"""

import json
from unittest.mock import patch

from src.db.config import settings as env_settings
from src.settings.service import SettingsService


def _make_service() -> SettingsService:
    """Her test için yeni bir servis örneği."""
    return SettingsService()


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


@patch("src.settings.service.fetch_one", return_value={"value": '"emir"'})
def test_get_existing(mock_fetch):
    svc = _make_service()
    assert svc.get("evolution.instance_name") == "emir"
    mock_fetch.assert_called_once_with(
        "SELECT `value` FROM settings WHERE `key` = %s",
        ("evolution.instance_name",),
    )


@patch("src.settings.service.fetch_one", return_value=None)
def test_get_missing_returns_none(mock_fetch):
    svc = _make_service()
    assert svc.get("nonexistent") is None


@patch("src.settings.service.execute_insert")
def test_set_string(mock_insert):
    svc = _make_service()
    svc.set("evolution.instance_name", "emir")
    mock_insert.assert_called_once()
    args = mock_insert.call_args[0]
    assert "INSERT INTO settings" in args[0]
    assert args[1][0] == "evolution.instance_name"


@patch("src.settings.service.execute_insert")
def test_set_list(mock_insert):
    svc = _make_service()
    svc.set("evolution.group_jids", ["jid1@c.us", "jid2@c.us"])
    args = mock_insert.call_args[0]
    assert json.loads(args[1][1]) == ["jid1@c.us", "jid2@c.us"]


@patch("src.settings.service.fetch_all")
def test_get_all(mock_fetch_all):
    mock_fetch_all.return_value = [
        {"key": "evolution.instance_name", "value": '"emir"'},
        {"key": "evolution.group_jids", "value": '["jid1@c.us"]'},
    ]
    svc = _make_service()
    result = svc.get_all()
    assert result == {
        "evolution.instance_name": "emir",
        "evolution.group_jids": ["jid1@c.us"],
    }


# ---------------------------------------------------------------------------
# Evolution yardımcıları — fallback davranışı
# ---------------------------------------------------------------------------


@patch("src.settings.service.fetch_one", return_value=None)
def test_get_evolution_url_fallback(mock_fetch, monkeypatch):
    monkeypatch.setattr(env_settings, "evolution_url", "http://fallback:8080")
    svc = _make_service()
    assert svc.get_evolution_url() == "http://fallback:8080"


@patch("src.settings.service.fetch_one", return_value={"value": '"http://db:8080"'})
def test_get_evolution_url_from_db(mock_fetch, monkeypatch):
    monkeypatch.setattr(env_settings, "evolution_url", "http://fallback:8080")
    svc = _make_service()
    assert svc.get_evolution_url() == "http://db:8080"


@patch("src.settings.service.fetch_one", return_value=None)
def test_get_group_jids_fallback_from_env(mock_fetch, monkeypatch):
    monkeypatch.setattr(env_settings, "evolution_group_jids", "jid1@c.us,jid2@c.us")
    svc = _make_service()
    assert svc.get_group_jids() == ["jid1@c.us", "jid2@c.us"]


@patch("src.settings.service.fetch_one", return_value={"value": '["dbjid@c.us"]'})
def test_get_group_jids_from_db_overrides_env(mock_fetch, monkeypatch):
    monkeypatch.setattr(env_settings, "evolution_group_jids", "envjid@c.us")
    svc = _make_service()
    assert svc.get_group_jids() == ["dbjid@c.us"]


@patch("src.settings.service.fetch_one", return_value=None)
def test_get_instance_name_fallback(mock_fetch, monkeypatch):
    monkeypatch.setattr(env_settings, "evolution_instance_name", "env-instance")
    svc = _make_service()
    assert svc.get_instance_name() == "env-instance"


@patch("src.settings.service.fetch_one", return_value={"value": '"db-instance"'})
def test_get_instance_name_from_db(mock_fetch, monkeypatch):
    monkeypatch.setattr(env_settings, "evolution_instance_name", "env-instance")
    svc = _make_service()
    assert svc.get_instance_name() == "db-instance"


@patch("src.settings.service.fetch_one", return_value=None)
def test_is_evolution_enabled_from_env(mock_fetch, monkeypatch):
    monkeypatch.setattr(env_settings, "evolution_api_key", "env-key")
    monkeypatch.setattr(env_settings, "evolution_url", "http://x")
    monkeypatch.setattr(env_settings, "evolution_instance_name", "env-instance")
    svc = _make_service()
    assert svc.is_evolution_enabled() is True


@patch("src.settings.service.fetch_one", return_value=None)
def test_is_evolution_enabled_false_when_key_missing(mock_fetch, monkeypatch):
    monkeypatch.setattr(env_settings, "evolution_api_key", "")
    monkeypatch.setattr(env_settings, "evolution_url", "http://x")
    monkeypatch.setattr(env_settings, "evolution_instance_name", "env-instance")
    svc = _make_service()
    assert svc.is_evolution_enabled() is False


# ---------------------------------------------------------------------------
# Setter'lar
# ---------------------------------------------------------------------------


@patch("src.settings.service.SettingsService.set")
def test_set_instance_name(mock_set):
    svc = _make_service()
    svc.set_instance_name("test-instance")
    mock_set.assert_called_once_with("evolution.instance_name", "test-instance")


@patch("src.settings.service.SettingsService.set")
def test_set_group_jids_cleans_empty(mock_set):
    svc = _make_service()
    svc.set_group_jids(["jid1@c.us", "", "  ", "jid2@c.us"])
    mock_set.assert_called_once_with("evolution.group_jids", ["jid1@c.us", "jid2@c.us"])
