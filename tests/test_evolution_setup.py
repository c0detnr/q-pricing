"""Evolution API webhook setup script testleri."""

from unittest.mock import MagicMock, patch

import httpx

from src.ingestion.evolution_setup import setup_webhook


class TestSetupWebhook:
    @patch("src.ingestion.evolution_setup.settings.evolution_instance_name", "i")
    @patch("src.ingestion.evolution_setup.settings.evolution_api_key", "k")
    @patch("src.ingestion.evolution_setup.settings.evolution_url", "http://x")
    def test_missing_config_returns_false(self):
        with patch(
            "src.ingestion.evolution_setup.settings.evolution_url",
            "",
        ):
            assert setup_webhook("http://y/hook") is False

    @patch("src.ingestion.evolution_setup.settings.evolution_instance_name", "my-bot")
    @patch("src.ingestion.evolution_setup.settings.evolution_api_key", "KEY")
    @patch("src.ingestion.evolution_setup.settings.evolution_url", "http://192.168.1.205")
    def test_success(self):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.content = b'{"message": "webhook set"}'
        mock_response.json.return_value = {"message": "webhook set"}
        mock_response.raise_for_status = MagicMock()

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__.return_value.post.return_value = mock_response
            mock_client_cls.return_value = mock_client

            ok = setup_webhook("http://q-pricing.local/evolution/webhook")

        assert ok is True
        # POST URL ve payload kontrol
        mock_client.__enter__.return_value.post.assert_called_once()
        call_args = mock_client.__enter__.return_value.post.call_args
        assert call_args.args[0] == "http://192.168.1.205/webhook/set/my-bot"
        body = call_args.kwargs["json"]
        assert "webhook" in body, "v2 API 'webhook' nested object bekliyor"
        assert body["webhook"]["url"] == "http://q-pricing.local/evolution/webhook"
        assert "MESSAGES_UPSERT" in body["webhook"]["events"]
        assert call_args.kwargs["headers"]["apikey"] == "KEY"

    @patch("src.ingestion.evolution_setup.settings.evolution_instance_name", "i")
    @patch("src.ingestion.evolution_setup.settings.evolution_api_key", "k")
    @patch("src.ingestion.evolution_setup.settings.evolution_url", "http://x")
    def test_http_error_returns_false(self):
        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__.return_value.post.side_effect = (
                httpx.HTTPError("boom")
            )
            mock_client_cls.return_value = mock_client
            assert setup_webhook("http://y/hook") is False

    @patch("src.ingestion.evolution_setup.settings.evolution_instance_name", "i")
    @patch("src.ingestion.evolution_setup.settings.evolution_api_key", "k")
    @patch("src.ingestion.evolution_setup.settings.evolution_url", "http://x/")
    def test_url_trailing_slash_stripped(self):
        """URL'in trailing slash'i normalize edilmeli."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.content = b""
        mock_response.json.return_value = {}
        mock_response.raise_for_status = MagicMock()

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__.return_value.post.return_value = mock_response
            mock_client_cls.return_value = mock_client
            setup_webhook("http://y/hook")

        call_args = mock_client.__enter__.return_value.post.call_args
        assert call_args.args[0] == "http://x/webhook/set/i"
