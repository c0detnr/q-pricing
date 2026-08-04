"""src/extraction/extractor.py için unit testler.

OpenRouter HTTP katmanı mock'lanır; gerçek API'ye bağlanılmaz.
Boş içerik, geçersiz JSON, beklenmedik response shape senaryoları.
"""

from unittest.mock import MagicMock, patch

import httpx
import pytest
from pydantic import ValidationError

from src.extraction.extractor import (
    ExtractionError,
    _call_openrouter,
    _extract_json_object,
    extract_from_message,
)


def _mock_response(payload: dict) -> MagicMock:
    """httpx response mock'u: raise_for_status + json() destekler."""
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = payload
    return resp


@patch("src.extraction.extractor.httpx.Client")
def test_call_openrouter_happy_path(mock_client_cls):
    """Geçerli JSON content → dict döner."""
    mock_client = MagicMock()
    mock_client_cls.return_value.__enter__.return_value = mock_client
    mock_client.post.return_value = _mock_response(
        {"choices": [{"message": {"content": '{"durum": "alinmadi"}'}}]}
    )

    result = _call_openrouter("test mesaj")
    assert result == {"durum": "alinmadi"}


@patch("src.extraction.extractor.httpx.Client")
def test_call_openrouter_empty_content_raises_extraction_error(mock_client_cls):
    """Boş content → ExtractionError (retry'lenebilir)."""
    mock_client = MagicMock()
    mock_client_cls.return_value.__enter__.return_value = mock_client
    mock_client.post.return_value = _mock_response(
        {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]}
    )

    with pytest.raises(ExtractionError, match="içerik boş"):
        _call_openrouter("test mesaj")


@patch("src.extraction.extractor.httpx.Client")
def test_call_openrouter_whitespace_only_content_raises(mock_client_cls):
    """Sadece boşluk içeren content → ExtractionError."""
    mock_client = MagicMock()
    mock_client_cls.return_value.__enter__.return_value = mock_client
    mock_client.post.return_value = _mock_response(
        {"choices": [{"message": {"content": "   \n  "}}]}
    )

    with pytest.raises(ExtractionError, match="içerik boş"):
        _call_openrouter("test mesaj")


@patch("src.extraction.extractor.httpx.Client")
def test_call_openrouter_missing_choices_raises(mock_client_cls):
    """choices yok → ExtractionError."""
    mock_client = MagicMock()
    mock_client_cls.return_value.__enter__.return_value = mock_client
    mock_client.post.return_value = _mock_response({"error": "rate limit"})

    with pytest.raises(ExtractionError, match="'choices' yok"):
        _call_openrouter("test mesaj")


@patch("src.extraction.extractor.httpx.Client")
def test_call_openrouter_invalid_json_raises_extraction_error(mock_client_cls):
    """Geçersiz JSON → ExtractionError (retry'lenebilir)."""
    mock_client = MagicMock()
    mock_client_cls.return_value.__enter__.return_value = mock_client
    mock_client.post.return_value = _mock_response(
        {"choices": [{"message": {"content": "not json at all"}}]}
    )

    with pytest.raises(ExtractionError, match="JSON parse hatası"):
        _call_openrouter("test mesaj")


@patch("src.extraction.extractor.httpx.Client")
def test_call_openrouter_http_error_propagates(mock_client_cls):
    """4xx/5xx → httpx.HTTPStatusError propagate (retry'lenebilir)."""
    mock_client = MagicMock()
    mock_client_cls.return_value.__enter__.return_value = mock_client
    resp = MagicMock()
    resp.raise_for_status.side_effect = httpx.HTTPStatusError(
        "500 Server Error",
        request=httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions"),
        response=httpx.Response(500),
    )
    mock_client.post.return_value = resp

    with pytest.raises(httpx.HTTPStatusError):
        _call_openrouter("test mesaj")


@patch("src.extraction.extractor.httpx.Client")
def test_call_openrouter_refusal_logged_in_warning(mock_client_cls, caplog):
    """Refusal varsa log mesajında görünmeli."""
    import logging

    mock_client = MagicMock()
    mock_client_cls.return_value.__enter__.return_value = mock_client
    mock_client.post.return_value = _mock_response(
        {
            "choices": [
                {
                    "message": {
                        "content": "",
                        "refusal": "policy violation",
                    },
                    "finish_reason": "content_filter",
                }
            ]
        }
    )

    with caplog.at_level(logging.WARNING, logger="src.extraction.extractor"):
        with pytest.raises(ExtractionError):
            _call_openrouter("test mesaj")

    assert any("refusal" in rec.message for rec in caplog.records)


# ---------- _extract_json_object (LLM çıktısını kurtarma) ----------


def test_extract_json_object_plain():
    """Sadece JSON object → olduğu gibi."""
    assert _extract_json_object('{"a": 1}') == '{"a": 1}'


def test_extract_json_object_with_markdown_fence():
    """```json ... ``` bloğu → içi."""
    raw = 'İşte sonuç:\n```json\n{"a": 1, "b": 2}\n```\nUmarım işe yarar.'
    assert _extract_json_object(raw) == '{"a": 1, "b": 2}'


def test_extract_json_object_with_bare_fence():
    """Dil belirtilmeden ``` ... ``` bloğu → içi."""
    raw = "```\n{\"a\": 1}\n```"
    assert _extract_json_object(raw) == '{"a": 1}'


def test_extract_json_object_with_surrounding_text():
    """Başında/sonunda açıklama metni → ilk '{' - son '}' arası."""
    raw = 'Tabii ki, işte JSON: {"a": 1, "b": "hello"} umarım bu işinize yarar.'
    assert _extract_json_object(raw) == '{"a": 1, "b": "hello"}'


def test_extract_json_object_handles_escaped_quotes():
    """String içindeki escaped quote balanced-brace scan'ı yanıltmamalı."""
    raw = r'Önce şunu yazayım: {"msg": "He said \"hi\"", "ok": true} bitti.'
    result = _extract_json_object(raw)
    assert result is not None
    # Parse edilebilir olmalı
    import json as _json

    parsed = _json.loads(result)
    assert parsed["msg"] == 'He said "hi"'
    assert parsed["ok"] is True


def test_extract_json_object_no_brace_returns_none():
    """Hiç '{' yoksa None."""
    assert _extract_json_object("hiç json yok") is None


def test_extract_json_object_unclosed_returns_none():
    """'{' var ama kapanmıyorsa None."""
    assert _extract_json_object('{"a": 1,') is None


def test_extract_json_object_empty_returns_none():
    """Boş string → None."""
    assert _extract_json_object("") is None
    assert _extract_json_object("   ") is None


# ---------- _call_openrouter: markdown fence kurtarma ----------


@patch("src.extraction.extractor.httpx.Client")
def test_call_openrouter_recovers_from_markdown_fence(mock_client_cls):
    """LLM ```json ... ``` ile dönerse parse başarılı olmalı."""
    mock_client = MagicMock()
    mock_client_cls.return_value.__enter__.return_value = mock_client
    mock_client.post.return_value = _mock_response(
        {
            "choices": [
                {
                    "message": {
                        "content": 'İşte sonuç:\n```json\n{"durum": "alinmadi"}\n```'
                    }
                }
            ]
        }
    )

    result = _call_openrouter("test")
    assert result == {"durum": "alinmadi"}


@patch("src.extraction.extractor.httpx.Client")
def test_call_openrouter_recovers_from_surrounding_text(mock_client_cls):
    """LLM açıklama metniyle sarılı JSON dönerse parse başarılı olmalı."""
    mock_client = MagicMock()
    mock_client_cls.return_value.__enter__.return_value = mock_client
    mock_client.post.return_value = _mock_response(
        {
            "choices": [
                {
                    "message": {
                        "content": 'Tabii: {"durum": "alindi", "fiyat": 2.5} bu kadar.'
                    }
                }
            ]
        }
    )

    result = _call_openrouter("test")
    assert result["durum"] == "alindi"
    assert result["fiyat"] == 2.5


@patch("src.extraction.extractor.httpx.Client")
def test_call_openrouter_truly_broken_json_still_raises(mock_client_cls):
    """Gerçekten parse edilemez içerik → ExtractionError (mevcut davranış)."""
    mock_client = MagicMock()
    mock_client_cls.return_value.__enter__.return_value = mock_client
    # Düzgün açılmış ama parse edilemez
    mock_client.post.return_value = _mock_response(
        {"choices": [{"message": {"content": '{"a": @@@}'}}]}
    )

    with pytest.raises(ExtractionError, match="JSON parse hatası"):
        _call_openrouter("test")


# ---------- extract_from_message: re-prompt fallback ----------


@patch("src.extraction.extractor._call_openrouter")
def test_extract_from_message_happy_path_no_repair(mock_call):
    """Geçerli yanıt → re-prompt çağrılmaz."""
    mock_call.return_value = {"durum": "alinmadi", "fiyat": 1.88}

    result = extract_from_message("test")

    assert result.durum.value == "alinmadi"
    assert result.fiyat == 1.88
    assert mock_call.call_count == 1


@patch("src.extraction.extractor._call_openrouter_with_repair")
@patch("src.extraction.extractor._call_openrouter")
def test_extract_from_message_schema_error_triggers_repair(
    mock_call, mock_repair
):
    """Pydantic validation başarısız → re-prompt fallback çağrılır."""
    # İlk çağrı: schema'ya uymayan dict (örn. yanlış enum)
    mock_call.return_value = {"durum": "yok_artik_boyle_bir_durum", "fiyat": 1.0}
    # Repair çağrısı: geçerli dict
    mock_repair.return_value = {"durum": "alinmadi", "fiyat": 1.0}

    result = extract_from_message("test")

    assert result.durum.value == "alinmadi"
    assert mock_call.call_count == 1
    assert mock_repair.call_count == 1


@patch("src.extraction.extractor._call_openrouter")
def test_extract_from_message_network_error_does_not_trigger_repair(mock_call):
    """Network/ExtractionError (Pydantic DEĞİL) → re-prompt'a düşmez, propagate."""
    mock_call.side_effect = ExtractionError("OpenRouter içerik boş")

    with pytest.raises(ExtractionError, match="içerik boş"):
        extract_from_message("test")

    assert mock_call.call_count == 1  # re-prompt YOK


@patch("src.extraction.extractor._call_openrouter_with_repair")
@patch("src.extraction.extractor._call_openrouter")
def test_extract_from_message_repair_also_fails_raises(
    mock_call, mock_repair
):
    """İlk + repair de başarısız → Pydantic ValidationError yükselir."""
    mock_call.return_value = {"durum": "gecersiz_deger"}
    mock_repair.return_value = {"durum": "yine_gecersiz"}

    with pytest.raises(ValidationError):
        extract_from_message("test")

    assert mock_call.call_count == 1
    assert mock_repair.call_count == 1
