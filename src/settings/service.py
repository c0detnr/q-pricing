"""Settings Service — key/value JSON tablosu üzerinden ayar yönetimi.

Settings tablosu .env değerlerini override eder. Kayıt varsa DB'den,
yoksa .env'den okunur. Restart gerekmez, değişiklik anında geçerli olur.
"""

import json
import logging
from typing import Any

from src.db.config import settings as env_settings
from src.db.connection import execute_insert, fetch_all, fetch_one

logger = logging.getLogger(__name__)


class SettingsService:
    """Genel key/value ayar yönetimi.

    Kullanım:
        svc = SettingsService()
        val = svc.get("evolution.instance_name")
        svc.set("evolution.group_jids", ["jid1@c.us", "jid2@c.us"])
    """

    # ------------------------------------------------------------------
    # Temel CRUD
    # ------------------------------------------------------------------

    def get(self, key: str) -> Any | None:
        """Bir ayarı döndür. Yoksa None.

        DB hatası (tablo yok, bağlantı sorunu) durumunda sessizce None döner
        — böylece migration çalıştırılmamış ortamda .env fallback çalışır.
        """
        try:
            row = fetch_one("SELECT `value` FROM settings WHERE `key` = %s", (key,))
        except Exception:
            logger.debug("Settings tablosu okunamadı (henüz migration yok?): key=%s", key)
            return None
        if row is None:
            return None
        return json.loads(row["value"])

    def set(self, key: str, value: Any) -> None:
        """Bir ayarı kaydet (INSERT OR REPLACE)."""
        encoded = json.dumps(value, ensure_ascii=False)
        execute_insert(
            "INSERT INTO settings (`key`, `value`) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE `value` = VALUES(`value`)",
            (key, encoded),
        )
        logger.info("Settings güncellendi: %s = %s", key, encoded[:120])

    def get_all(self) -> dict[str, Any]:
        """Tüm settings'leri sözlük olarak döndür."""
        rows = fetch_all("SELECT `key`, `value` FROM settings")
        return {r["key"]: json.loads(r["value"]) for r in rows}

    def delete(self, key: str) -> None:
        """Bir ayarı sil (varsayılan .env değerine dön)."""
        from src.db.connection import execute_update
        execute_update("DELETE FROM settings WHERE `key` = %s", (key,))
        logger.info("Settings silindi: %s (fallback .env)", key)

    # ------------------------------------------------------------------
    # Evolution spesifik yardımcılar
    # ------------------------------------------------------------------

    def get_evolution_url(self) -> str:
        """Evolution API base URL. Settings'ten, yoksa .env'den."""
        val = self.get("evolution.url")
        if val:
            return str(val)
        return env_settings.evolution_url

    def get_evolution_api_key(self) -> str:
        """Evolution API key. Settings'ten, yoksa .env'den."""
        val = self.get("evolution.api_key")
        if val:
            return str(val)
        return env_settings.evolution_api_key

    def get_instance_name(self) -> str | None:
        """Seçili instance adı. Settings'ten, yoksa .env'den."""
        val = self.get("evolution.instance_name")
        if val:
            return str(val)
        return env_settings.evolution_instance_name or None

    def get_group_jids(self) -> list[str]:
        """Seçili grup JID'leri. Settings'ten, yoksa .env'den parse eder."""
        val = self.get("evolution.group_jids")
        if val is not None and isinstance(val, list):
            return [jid.strip() for jid in val if jid.strip()]
        # .env fallback: virgülle ayrılmış string
        raw = env_settings.evolution_group_jids.strip()
        if not raw:
            return []
        return [jid.strip() for jid in raw.split(",") if jid.strip()]

    def set_instance_name(self, name: str) -> None:
        """Instance adını kaydet."""
        self.set("evolution.instance_name", name)

    def set_group_jids(self, jids: list[str]) -> None:
        """Grup JID'lerini kaydet."""
        clean = [j.strip() for j in jids if j.strip()]
        self.set("evolution.group_jids", clean)

    def is_evolution_enabled(self) -> bool:
        """Evolution API aktif mi? Settings'ten, yoksa .env'den."""
        url = self.get_evolution_url()
        api_key = self.get_evolution_api_key()
        instance_name = self.get_instance_name()
        return bool(url and api_key and instance_name)


# Singleton instance
settings_service = SettingsService()
