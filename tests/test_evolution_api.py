"""Evolution API listeleme fonksiyonları testleri (fetch_instances, fetch_groups).

httpx.Client mock'lanır; gerçek ağ çağrısı yapılmaz.
"""

from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException

from src.ingestion.evolution import fetch_groups, fetch_instances


def _mock_http_get(status_code: int, payload=None, raise_error: Exception | None = None):
    """httpx.Client().get() çağrısını mock'la."""
    mock_response = MagicMock()
    mock_response.status_code = status_code
    mock_response.json.return_value = payload if payload is not None else {}

    mock_client = MagicMock()
    if raise_error:
        mock_client.__enter__.return_value.get.side_effect = raise_error
    else:
        mock_client.__enter__.return_value.get.return_value = mock_response

    return mock_client


# ---------------------------------------------------------------------------
# fetch_instances
# ---------------------------------------------------------------------------


@patch("src.ingestion.evolution.settings_service.get_evolution_url", return_value="http://evo:8080")
@patch("src.ingestion.evolution.settings_service.get_evolution_api_key", return_value="secret-key")
def test_fetch_instances_ok(mock_key, mock_url):
    payload = [
        {"instance": {"instanceName": "emir", "status": "open", "owner": "123@s.whatsapp.net"}},
        {"instance": {"instanceName": "test", "status": "close", "owner": "456@s.whatsapp.net"}},
    ]
    with patch("src.ingestion.evolution.httpx.Client", return_value=_mock_http_get(200, payload)):
        result = fetch_instances()

    assert len(result) == 2
    assert result[0]["instanceName"] == "emir"
    assert result[1]["status"] == "close"


@patch("src.ingestion.evolution.settings_service.get_evolution_url", return_value="http://evo:8080")
@patch("src.ingestion.evolution.settings_service.get_evolution_api_key", return_value="secret-key")
def test_fetch_instances_dict_wrapper(mock_key, mock_url):
    payload = {
        "instances": [
            {"instanceName": "emir", "status": "open"},
        ]
    }
    with patch("src.ingestion.evolution.httpx.Client", return_value=_mock_http_get(200, payload)):
        result = fetch_instances()

    assert len(result) == 1
    assert result[0]["instanceName"] == "emir"


@patch("src.ingestion.evolution.settings_service.get_evolution_url", return_value="http://evo:8080")
@patch("src.ingestion.evolution.settings_service.get_evolution_api_key", return_value="secret-key")
def test_fetch_instances_unauthorized(mock_key, mock_url):
    with patch("src.ingestion.evolution.httpx.Client", return_value=_mock_http_get(401)):
        with pytest.raises(HTTPException) as exc:
            fetch_instances()
    assert exc.value.status_code == 502


@patch("src.ingestion.evolution.settings_service.get_evolution_url", return_value="http://evo:8080")
@patch("src.ingestion.evolution.settings_service.get_evolution_api_key", return_value="secret-key")
def test_fetch_instances_connection_error(mock_key, mock_url):
    with patch(
        "src.ingestion.evolution.httpx.Client",
        return_value=_mock_http_get(0, raise_error=httpx.ConnectError("down")),
    ):
        with pytest.raises(HTTPException) as exc:
            fetch_instances()
    assert exc.value.status_code == 502
    assert "ulaşılamadı" in str(exc.value.detail)


# ---------------------------------------------------------------------------
# fetch_groups
# ---------------------------------------------------------------------------


@patch("src.ingestion.evolution.settings_service.get_evolution_url", return_value="http://evo:8080")
@patch("src.ingestion.evolution.settings_service.get_evolution_api_key", return_value="secret-key")
def test_fetch_groups_ok(mock_key, mock_url):
    payload = [
        {"groupJid": "1203630294395013@g.us", "subject": "Hammadde Fiyatları"},
        {"groupJid": "120363123456789@g.us", "subject": "Test Grubu"},
    ]
    with patch("src.ingestion.evolution.httpx.Client", return_value=_mock_http_get(200, payload)):
        result = fetch_groups("emir")

    assert len(result) == 2
    assert result[0]["groupJid"] == "1203630294395013@g.us"
    assert result[0]["subject"] == "Hammadde Fiyatları"


@patch("src.ingestion.evolution.settings_service.get_evolution_url", return_value="http://evo:8080")
@patch("src.ingestion.evolution.settings_service.get_evolution_api_key", return_value="secret-key")
def test_fetch_groups_empty(mock_key, mock_url):
    with patch("src.ingestion.evolution.httpx.Client", return_value=_mock_http_get(200, [])):
        result = fetch_groups("emir")
    assert result == []


@patch("src.ingestion.evolution.settings_service.get_evolution_url", return_value="http://evo:8080")
@patch("src.ingestion.evolution.settings_service.get_evolution_api_key", return_value="secret-key")
def test_fetch_groups_forbidden(mock_key, mock_url):
    with patch("src.ingestion.evolution.httpx.Client", return_value=_mock_http_get(403)):
        with pytest.raises(HTTPException) as exc:
            fetch_groups("emir")
    assert exc.value.status_code == 502
