"""Evolution API webhook kayıt yardımcısı.

Q-pricing sunucusu ayağa kalktıktan sonra Evolution API'ye "şu instance için
şu URL'e MESSAGES_UPSERT event'lerini yönlendir" demek için bir kez çalıştırılır.

Kullanım:
    uv run python -m src.ingestion.evolution_setup

Bu script:
    1. .env'den EVOLUTION_URL / EVOLUTION_API_KEY / EVOLUTION_INSTANCE_NAME okur
    2. POST /webhook/set/{instance} ile webhook'u yazar
    3. Başarı kontrolü yapar
"""

import logging
import sys

import httpx

from src.db.config import settings

logger = logging.getLogger(__name__)


def setup_webhook(webhook_url: str) -> bool:
    """Evolution API'de instance için webhook yapılandırması yaz.

    Args:
        webhook_url: Evolution'ın POST atacağı tam URL (örn. https://q-pricing/api/evolution/webhook)

    Returns:
        True başarılı, False hata.
    """
    if (
        not settings.evolution_url
        or not settings.evolution_api_key
        or not settings.evolution_instance_name
    ):
        logger.error(
            "Evolution config eksik: EVOLUTION_URL / EVOLUTION_API_KEY / "
            "EVOLUTION_INSTANCE_NAME dolu olmalı"
        )
        return False

    endpoint = (
        f"{settings.evolution_url.rstrip('/')}/webhook/set/"
        f"{settings.evolution_instance_name}"
    )

    payload = {
        "webhook": {
            "enabled": True,
            "url": webhook_url,
            "webhookByEvents": False,
            "webhookBase64": False,
            "events": [
                "MESSAGES_UPSERT",
                "MESSAGES_UPDATE",
                "MESSAGES_DELETE",
                "CONNECTION_UPDATE",
            ],
        }
    }

    headers = {"apikey": settings.evolution_api_key, "Content-Type": "application/json"}

    try:
        with httpx.Client(timeout=30) as client:
            resp = client.post(endpoint, json=payload, headers=headers)
            resp.raise_for_status()
    except httpx.HTTPError as exc:
        logger.error("Evolution webhook kayıt hatası: %s", exc)
        return False

    data = resp.json() if resp.content else {}
    logger.info(
        "Evolution webhook kayıt başarılı: instance=%s url=%s response=%s",
        settings.evolution_instance_name,
        webhook_url,
        data,
    )
    return True


def main() -> None:
    """CLI giriş noktası."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    if len(sys.argv) < 2:
        print("Kullanım: python -m src.ingestion.evolution_setup <webhook_url>")
        print("Örnek:  python -m src.ingestion.evolution_setup http://192.168.1.10:8000/evolution/webhook")
        sys.exit(1)
    ok = setup_webhook(sys.argv[1])
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
