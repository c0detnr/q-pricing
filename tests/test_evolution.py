"""Evolution API webhook receiver testleri.

Tüm webhook -> DB -> pipeline akışı mock'lanmıştır.
"""

from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ingestion.evolution import (
    _extract_text_from_message,
    _run_pipeline,
    _send_whatsapp_reply,
    is_evolution_enabled,
    reply_to_staging_message,
    router,
)
from src.pipeline import ProcessOutcome


def _build_app() -> TestClient:
    """Test için izole FastAPI uygulaması."""
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


# ---------------------------------------------------------------------------
# Text extraction
# ---------------------------------------------------------------------------


class TestExtractText:
    def test_conversation(self):
        assert _extract_text_from_message({"conversation": "Merhaba"}) == "Merhaba"

    def test_extended_text(self):
        msg = {"extendedTextMessage": {"text": "Fiyat mesajı"}}
        assert _extract_text_from_message(msg) == "Fiyat mesajı"

    def test_image_caption(self):
        msg = {"imageMessage": {"caption": "Görsel alt yazı"}}
        assert _extract_text_from_message(msg) == "Görsel alt yazı"

    def test_document_caption(self):
        msg = {"documentMessage": {"caption": "PDF açıklama"}}
        assert _extract_text_from_message(msg) == "PDF açıklama"

    def test_unknown_format_returns_empty(self):
        assert _extract_text_from_message({"unknownKey": "x"}) == ""

    def test_non_dict_returns_empty(self):
        assert _extract_text_from_message("string") == ""


# ---------------------------------------------------------------------------
# Webhook payload şeması
# ---------------------------------------------------------------------------


def _make_payload(
    remote_jid: str = "120363411910229892@g.us",
    text: str = "Tedarikçi firma: X",
    from_me: bool = False,
    event: str = "messages.upsert",
    message_id: str | None = "BAE5E90A1C2D1234",
    message_type: str = "conversation",
) -> dict:
    """Tipik bir Evolution webhook payload'u oluştur."""
    return {
        "event": event,
        "instance": "q-pricing",
        "data": {
            "key": {
                "remoteJid": remote_jid,
                "fromMe": from_me,
                "id": message_id,
            },
            "pushName": "Mehmet",
            "message": {"conversation": text},
            "messageType": message_type,
            "messageTimestamp": 1703001234,
        },
        "sender": remote_jid,
        "server_url": "http://192.168.1.205",
        "apikey": "AC3A93FF081E-405D-81DA-3B4B7524E43D",
    }


# ---------------------------------------------------------------------------
# Endpoint akışı
# ---------------------------------------------------------------------------


class TestWebhookEndpoint:
    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_messages_upsert_inserts_and_dispatches(
        self, mock_insert, mock_process
    ):
        """messages.upsert event'i: staging'e insert + pipeline tetiklenir."""
        client = _build_app()
        resp = client.post("/evolution/webhook", json=_make_payload())
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "accepted"
        assert data["staging_id"] == 99
        assert data["is_new"] is True
        assert data["remoteJid"] == "120363411910229892@g.us"

        # staging_messages INSERT source_message_id ile çağrıldı
        sql, params = mock_insert.call_args.args
        assert "INSERT INTO staging_messages" in sql
        assert "source_message_id" in sql
        assert params[0] == "BAE5E90A1C2D1234"
        assert params[1] == "120363411910229892@g.us"
        assert params[4] == "Tedarikçi firma: X"

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_from_me_is_accepted(self, mock_insert, mock_process):
        """fromMe mesajları kabul edilir — gruptaki herkes fiyat gönderebilir.

        Evolution `_extract_text_from_message` semantiği: kendi gönderdiğimiz
        mesajlar da WhatsApp tarafından webhook'a yansır. Grupta kendimiz de
        fiyat yazabileceğimiz için fromMe filtre UYGULANMAZ; sadece mesaj
        içeriği (metin doluluğu, grup JID filtresi) kontrol edilir.
        """
        client = _build_app()
        resp = client.post("/evolution/webhook", json=_make_payload(from_me=True))
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "accepted"
        mock_insert.assert_called_once()

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_from_me_outbound_notification_is_ignored(
        self, mock_insert, mock_process
    ):
        """Uygulamanın WhatsApp'a attığı bildirim webhook döngüsü yaratmamalı."""
        client = _build_app()
        resp = client.post(
            "/evolution/webhook",
            json=_make_payload(
                from_me=True,
                text="✅ Eklendi  id:#20899",
                message_id="OUTBOUND-1",
            ),
        )

        assert resp.status_code == 200
        assert resp.json() == {
            "status": "ignored",
            "reason": "outbound notification",
        }
        mock_insert.assert_not_called()
        mock_process.assert_not_called()

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_unknown_event_is_ignored(self, mock_insert, mock_process):
        client = _build_app()
        payload = _make_payload(event="connection.update")
        resp = client.post("/evolution/webhook", json=payload)
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ignored"
        assert data["event"] == "connection.update"

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_empty_text_is_ignored(self, mock_insert, mock_process):
        client = _build_app()
        resp = client.post(
            "/evolution/webhook",
            json=_make_payload(text="   "),
        )
        assert resp.status_code == 200
        assert resp.json() == {"status": "ignored", "reason": "empty text"}

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_group_filter_blocks_unallowed_jid(self, mock_insert, mock_process):
        client = _build_app()
        with patch(
            "src.db.config.settings.evolution_group_jids",
            "111111@g.us,222222@g.us",
        ):
            resp = client.post(
                "/evolution/webhook",
                json=_make_payload(remote_jid="999999@g.us"),
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ignored"
        assert data["reason"] == "group not allowed"
        mock_insert.assert_not_called()

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_group_filter_allows_listed_jid(self, mock_insert, mock_process):
        client = _build_app()
        with patch(
            "src.db.config.settings.evolution_group_jids",
            "120363411910229892@g.us,222222@g.us",
        ):
            resp = client.post(
                "/evolution/webhook",
                json=_make_payload(remote_jid="120363411910229892@g.us"),
            )
        assert resp.status_code == 200
        assert resp.json()["status"] == "accepted"

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_extended_text_message(self, mock_insert, mock_process):
        client = _build_app()
        payload = _make_payload(message_type="extendedTextMessage")
        payload["data"]["message"] = {"extendedTextMessage": {"text": "uzun mesaj"}}
        resp = client.post("/evolution/webhook", json=payload)
        assert resp.status_code == 200
        assert resp.json()["status"] == "accepted"
        # text parametresi "uzun mesaj"
        sql, params = mock_insert.call_args.args
        assert params[4] == "uzun mesaj"

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.fetch_one", return_value={"isim": "SATIŞ OĞUZHAN"})
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_participant_number_stores_human_readable_sender_in_both_fields(
        self, mock_insert, mock_fetch, mock_process,
    ):
        """ERP'deki isim, staging sender_name ve instance_id alanlarına yazılır."""
        client = _build_app()
        payload = _make_payload()
        payload["data"]["key"]["participant"] = "905551112233@s.whatsapp.net"

        resp = client.post("/evolution/webhook", json=payload)

        assert resp.status_code == 200
        mock_fetch.assert_called_once_with(
            "SELECT isim FROM ERP.wp_mesaj_hesaplar WHERE number = %s LIMIT 1",
            ("905551112233",),
        )
        _, params = mock_insert.call_args.args
        assert params[2:4] == ("SATIŞ OĞUZHAN", "SATIŞ OĞUZHAN")

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.fetch_one", return_value={"isim": "Emirix"})
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_root_sender_fallback_resolves_group_sender_when_participant_missing(
        self, mock_insert, mock_fetch, mock_process,
    ):
        """participant boşken root sender içindeki telefon ERP eşleşmesini sağlar."""
        client = _build_app()
        payload = _make_payload()
        payload["sender"] = "905443816590@s.whatsapp.net"

        resp = client.post("/evolution/webhook", json=payload)

        assert resp.status_code == 200
        mock_fetch.assert_called_once_with(
            "SELECT isim FROM ERP.wp_mesaj_hesaplar WHERE number = %s LIMIT 1",
            ("905443816590",),
        )
        _, params = mock_insert.call_args.args
        assert params[2:4] == ("Emirix", "Emirix")

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_listener_instance_is_not_stored_as_sender(self, mock_insert, mock_process):
        """Webhook'u alan merkezi instance gönderici kimliği değildir."""
        client = _build_app()

        resp = client.post("/evolution/webhook", json=_make_payload())

        assert resp.status_code == 200
        _, params = mock_insert.call_args.args
        assert params[2:4] == (None, None)

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_key_id_missing_fallback_to_timestamp(self, mock_insert, mock_process):
        client = _build_app()
        payload = _make_payload(message_id=None)
        payload["data"]["key"]["id"] = None
        resp = client.post("/evolution/webhook", json=payload)
        assert resp.status_code == 200
        sql, params = mock_insert.call_args.args
        assert params[0] == "120363411910229892@g.us:1703001234"

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.fetch_one")
    @patch("src.ingestion.evolution.execute_insert")
    def test_idempotent_duplicate_does_not_reprocess(
        self, mock_insert, mock_fetch_one, mock_process
    ):
        """UNIQUE ihlali: mevcut satır döndürülür, pipeline yeniden çalışmaz."""
        # INSERT'i UNIQUE ihlaline uğrat, fetch_one mevcut ID'yi döndürsün
        mock_insert.side_effect = Exception("Duplicate entry for key 'source_message_id'")
        mock_fetch_one.return_value = {"id": 42}
        client = _build_app()
        resp = client.post("/evolution/webhook", json=_make_payload())
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "accepted"
        assert data["staging_id"] == 42
        assert data["is_new"] is False
        # Tekrar pipeline tetiklenmedi
        mock_process.assert_not_called()

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_invalid_json_returns_400(self, mock_insert, mock_process):
        client = _build_app()
        resp = client.post(
            "/evolution/webhook",
            content=b"not-json",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 400

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_invalid_schema_returns_400(self, mock_insert, mock_process):
        client = _build_app()
        resp = client.post("/evolution/webhook", json={"event": "x"})  # data eksik
        assert resp.status_code == 400


class TestRunPipeline:
    """Arka plan pipeline sonucunun reply kapısı testleri."""

    @patch("src.ingestion.evolution._send_outcome_reply")
    @patch("src.ingestion.evolution._process_staging_record")
    def test_invalid_mock_outcome_does_not_send_reply(self, mock_process, mock_send):
        """Mock/bozuk sonuç gerçek WhatsApp mesajına dönüşmemeli."""
        mock_process.return_value = MagicMock()

        _run_pipeline(42, "Ham mesaj", "120363@g.us", "MSG-42")

        mock_send.assert_not_called()

    @patch("src.ingestion.evolution._send_outcome_reply")
    @patch("src.ingestion.evolution._process_staging_record")
    def test_valid_outcome_sends_reply(self, mock_process, mock_send):
        """Geçerli ProcessOutcome kaynak mesaja reply üretmeli."""
        outcome = ProcessOutcome(staging_id=42, status="inserted", erp_fid=20899)
        mock_process.return_value = outcome

        _run_pipeline(42, "Ham mesaj", "120363@g.us", "MSG-42")

        mock_send.assert_called_once_with(
            outcome,
            "120363@g.us",
            "MSG-42",
            source_message_text="Ham mesaj",
        )


# ---------------------------------------------------------------------------
# Secret doğrulama
# ---------------------------------------------------------------------------


class TestWebhookSecret:
    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_no_secret_configured_passes(self, mock_insert, mock_process):
        client = _build_app()
        with patch(
            "src.db.config.settings.evolution_webhook_secret",
            "",
        ):
            resp = client.post("/evolution/webhook", json=_make_payload())
        assert resp.status_code == 200

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_secret_match_passes(self, mock_insert, mock_process):
        client = _build_app()
        with patch(
            "src.db.config.settings.evolution_webhook_secret",
            "s3cr3t",
        ):
            resp = client.post(
                "/evolution/webhook",
                json=_make_payload(),
                headers={"x-webhook-secret": "s3cr3t"},
            )
        assert resp.status_code == 200

    @patch("src.ingestion.evolution._process_staging_record")
    @patch("src.ingestion.evolution.execute_insert", return_value=99)
    def test_secret_mismatch_401(self, mock_insert, mock_process):
        client = _build_app()
        with patch(
            "src.db.config.settings.evolution_webhook_secret",
            "s3cr3t",
        ):
            resp = client.post(
                "/evolution/webhook",
                json=_make_payload(),
                headers={"x-webhook-secret": "wrong"},
            )
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# Mount guard
# ---------------------------------------------------------------------------


class TestIsEvolutionEnabled:
    @patch("src.db.config.settings.evolution_enabled", True)
    @patch("src.db.config.settings.evolution_url", "http://x")
    @patch("src.db.config.settings.evolution_api_key", "k")
    @patch("src.db.config.settings.evolution_instance_name", "i")
    def test_all_set_true(self):
        assert is_evolution_enabled() is True

    @patch("src.db.config.settings.evolution_enabled", False)
    @patch("src.db.config.settings.evolution_url", "http://x")
    @patch("src.db.config.settings.evolution_api_key", "k")
    @patch("src.db.config.settings.evolution_instance_name", "i")
    def test_disabled_false(self):
        assert is_evolution_enabled() is False

    @patch("src.db.config.settings.evolution_enabled", True)
    @patch("src.db.config.settings.evolution_url", "")
    @patch("src.db.config.settings.evolution_api_key", "k")
    @patch("src.db.config.settings.evolution_instance_name", "i")
    def test_missing_url_false(self):
        assert is_evolution_enabled() is False


class TestWhatsAppReply:
    """Evolution reply payload ve staging lookup testleri."""

    @patch("src.ingestion.evolution.httpx.Client")
    @patch("src.ingestion.evolution.is_evolution_enabled", return_value=True)
    def test_send_uses_context7_quoted_schema(self, mock_enabled, mock_client):
        response = MagicMock(status_code=200)
        mock_client.return_value.__enter__.return_value.post.return_value = response

        sent = _send_whatsapp_reply(
            "120363411910229892@g.us",
            "✅ Eklendi",
            "BAE5E90A1C2D1234",
            "Orijinal fiyat mesajı",
        )

        assert sent is True
        _, kwargs = mock_client.return_value.__enter__.return_value.post.call_args
        assert kwargs["json"]["quoted"] == {
            "key": {"id": "BAE5E90A1C2D1234"},
            "message": {"conversation": "Orijinal fiyat mesajı"},
        }

    @patch("src.ingestion.evolution.httpx.Client")
    @patch("src.ingestion.evolution.is_evolution_enabled", return_value=True)
    def test_missing_real_message_id_sends_without_quote(self, mock_enabled, mock_client):
        response = MagicMock(status_code=200)
        mock_client.return_value.__enter__.return_value.post.return_value = response

        assert _send_whatsapp_reply("120363@g.us", "Bilgi", None, "Orijinal") is True

        _, kwargs = mock_client.return_value.__enter__.return_value.post.call_args
        assert "quoted" not in kwargs["json"]

    @patch("src.ingestion.evolution._send_whatsapp_reply", return_value=True)
    @patch("src.ingestion.evolution.fetch_one")
    def test_reply_to_staging_loads_whatsapp_source(self, mock_fetch, mock_send):
        mock_fetch.return_value = {
            "source_remote_jid": "120363@g.us",
            "source_message_id": "MSG-123",
            "raw_text": "Ham mesaj",
        }

        assert reply_to_staging_message(42, "✅ Onaylandı") is True
        mock_send.assert_called_once_with(
            "120363@g.us", "✅ Onaylandı", "MSG-123", "Ham mesaj",
        )
