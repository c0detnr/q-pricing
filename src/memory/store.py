"""mem0 bellek yöneticisi — projenin öğrenen hafıza katmanı.

Kullanım:
    from src.memory.store import memory_store

    # Extraction sonucunu kaydet
    memory_store.save_extraction(staging_id, extracted, raw_text)

    # Eşleştirme kararını kaydet
    memory_store.save_match_decision(
        staging_id, entity_type, extracted_text, matched_entity_id, action,
    )

    # Geçmiş kararları ara
    results = memory_store.search_similar("zaux", entity_type="tedarikci")
"""

import json
import logging
from typing import Any, Optional

from mem0 import Memory

from src.db.config import settings

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# mem0 konfigürasyonu (OSS — self-hosted, no Platform API key needed)
# ---------------------------------------------------------------------------
# LLM: OpenRouter (OpenAI-compatible) — API key settings.openrouter_api_key
# Embedder: OpenAI-compatible — API key settings.mem0_embedding_api_key
# Vector Store: Chroma in-memory (Windows'ta Qdrant /tmp sorunu yok)
#
# API key'ler config'den alinir, .env'de tanimlanmalidir.
# Embedder API key ayri degilse openrouter_api_key kullanilir.


def _build_mem0_config() -> dict[str, Any]:
    """mem0 OSS konfigürasyonunu settings'ten besleyerek oluşturur."""
    embed_api_key = settings.mem0_embedding_api_key or settings.openrouter_api_key
    vector_path = settings.mem0_vector_store_path or None  # None = in-memory

    return {
        "llm": {
            "provider": "openai",
            "config": {
                "model": settings.openrouter_model,
                "api_key": settings.openrouter_api_key,
                "openrouter_base_url": settings.openrouter_base_url,
                "temperature": 0.1,
                "max_tokens": 1000,
            },
        },
        "embedder": {
            "provider": "openai",
            "config": {
                "model": "text-embedding-3-small",
                "api_key": embed_api_key,
            },
        },
        "vector_store": {
            "provider": "chroma",
            "config": {
                "collection_name": "q_pricing_memories",
                "path": vector_path,
            },
        },
        "version": "v1.0",
    }


class MemoryStore:
    """mem0 tabanlı bellek deposu.

    Singleton pattern: bir kere oluşturulur, tüm modüller aynı instance'ı
    kullanır.
    """

    _instance: Optional["MemoryStore"] = None

    def __new__(cls) -> "MemoryStore":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return
        self._initialized = True

        if not settings.mem0_enabled:
            logger.info("mem0 devre dışı (MEM0_ENABLED=false) — bellek katmanı çalışmıyor")
            self._memory = None
            return

        try:
            config = _build_mem0_config()
            self._memory = Memory.from_config(config)
            logger.info(
                "mem0 başlatıldı: model=%s embedder=%s vector_store=%s",
                config["llm"]["config"]["model"],
                config["embedder"]["config"]["model"],
                config["vector_store"]["provider"],
            )
        except Exception:
            logger.exception("mem0 başlatılamadı — bellek katmanı devre dışı")
            self._memory = None

    @property
    def available(self) -> bool:
        """Bellek katmanı kullanılabilir mi?"""
        return self._memory is not None

    # ======================================================================
    # Extraction hafızası
    # ======================================================================

    def save_extraction(
        self,
        staging_id: int,
        raw_text: str,
        extracted_json: dict[str, Any],
        confidence: float = 1.0,
    ) -> Optional[dict[str, Any]]:
        """LLM extraction çıktısını belleğe kaydet.

        Args:
            staging_id: staging_messages ID
            raw_text: Orijinal WhatsApp mesajı
            extracted_json: LLM extraction çıktısı (HammaddeMesaji dict)
            confidence: Extraction güven skoru

        Returns:
            {"results": [...], "relations": [...]} dict veya None
        """
        if not self.available:
            return None

        content = (
            f"Mesaj #{staging_id}: {raw_text[:200]} | "
            f"Çıktı: {json.dumps(extracted_json, ensure_ascii=False)[:300]}"
        )

        try:
            result = self._memory.add(
                content,
                user_id="pipeline",
                agent_id="extractor",
                metadata={
                    "staging_id": staging_id,
                    "type": "extraction",
                    "confidence": confidence,
                },
            )
            logger.debug("Extraction belleğe kaydedildi: staging_id=%d", staging_id)
            return result
        except Exception:
            logger.exception("Extraction bellek kaydı hatası: staging_id=%d", staging_id)
            return None

    # ======================================================================
    # Eşleştirme karar hafızası
    # ======================================================================

    def save_match_decision(
        self,
        staging_id: int,
        entity_type: str,
        extracted_text: str,
        matched_entity_id: Optional[int],
        matched_entity_name: Optional[str],
        action: str,
        confidence: float,
    ) -> Optional[dict[str, Any]]:
        """Entity matching kararını belleğe kaydet.

        Bu, alias tablosunun ötesinde semantik hafıza sağlar:
        "zaux" metninin "ZA-UX Kimya" ile eşleştiğini sadece alias olarak
        değil, anlam benzerliği olarak da hatırlar.

        Args:
            staging_id: staging_messages ID
            entity_type: tedarikci / hammadde / ambalaj
            extracted_text: LLM'in çıkardığı ham metin
            matched_entity_id: Eşleşen entity ID (None = yeni kayıt)
            matched_entity_name: Eşleşen entity adı
            action: auto_accept / review / new_entity
            confidence: Güven skoru (0.0-1.0)

        Returns:
            {"results": [...], "relations": [...]} dict veya None
        """
        if not self.available:
            return None

        content = (
            f"'{extracted_text}' → {matched_entity_name or 'YENİ KAYIT'} "
            f"({entity_type}, staging=#{staging_id}, action={action}, conf={confidence:.2f})"
        )

        try:
            result = self._memory.add(
                content,
                user_id="pipeline",
                agent_id="matcher",
                metadata={
                    "staging_id": staging_id,
                    "type": "match_decision",
                    "entity_type": entity_type,
                    "extracted_text": extracted_text,
                    "matched_entity_id": matched_entity_id,
                    "matched_entity_name": matched_entity_name,
                    "action": action,
                    "confidence": confidence,
                },
            )
            logger.debug(
                "Match kararı belleğe kaydedildi: staging_id=%d %s='%s'",
                staging_id, entity_type, extracted_text,
            )
            return result
        except Exception:
            logger.exception(
                "Match kararı bellek kaydı hatası: staging_id=%d", staging_id,
            )
            return None

    # ======================================================================
    # Pipeline adım hafızası
    # ======================================================================

    def save_pipeline_step(
        self,
        staging_id: int,
        step: str,
        status: str,
        details: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Pipeline adımını belleğe kaydet (audit/izleme)."""
        if not self.available:
            return None

        content = f"Pipeline #{staging_id} adım={step} durum={status}"
        if details:
            content += f" | {details[:200]}"

        try:
            result = self._memory.add(
                content,
                user_id="pipeline",
                agent_id="orchestrator",
                metadata={
                    "staging_id": staging_id,
                    "type": "pipeline_step",
                    "step": step,
                    "status": status,
                },
            )
            return result
        except Exception:
            return None

    # ======================================================================
    # Sorgulama
    # ======================================================================

    def search_similar(
        self,
        query: str,
        entity_type: Optional[str] = None,
        limit: int = 10,
        threshold: float = 0.0,
    ) -> list[dict[str, Any]]:
        """Bellekte anlam benzerliğine göre ara.

        Örnek: "zaux" diye aratıldığında geçmişte "zaux" ile ilgili
        tüm eşleştirme kararlarını ve extraction çıktılarını bulur.

        Args:
            query: Aranacak metin
            entity_type: İsteğe bağlı filtre (tedarikci/hammadde/ambalaj)
            limit: Maksimum sonuç sayısı
            threshold: Minimum benzerlik eşiği (0.0-1.0)

        Returns:
            [{"memory": ..., "metadata": ..., "score": ...}, ...]
        """
        if not self.available:
            return []

        # OSS v3: user_id filters içinde gönderilir
        filters: dict[str, Any] = {"user_id": "pipeline"}
        if entity_type:
            filters["metadata.entity_type"] = entity_type

        try:
            results = self._memory.search(
                query,
                filters=filters,
                limit=limit,
                threshold=threshold,
            )
            return results.get("results", [])
        except Exception:
            logger.exception("Bellek arama hatası: query=%s", query)
            return []

    def get_all_memories(
        self,
        entity_type: Optional[str] = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Tüm belleği getir (filtreleme ile)."""
        if not self.available:
            return []

        # OSS v3: user_id filters içinde gönderilir
        filters: dict[str, Any] = {"user_id": "pipeline"}
        if entity_type:
            filters["metadata.entity_type"] = entity_type

        try:
            results = self._memory.get_all(
                filters=filters,
                limit=limit,
            )
            return results.get("results", [])
        except Exception:
            logger.exception("Bellek listeleme hatası")
            return []

    def delete_memory(self, memory_id: str) -> bool:
        """Tek bir belleği sil."""
        if not self.available:
            return False
        try:
            self._memory.delete(memory_id)
            return True
        except Exception:
            logger.exception("Bellek silme hatası: memory_id=%s", memory_id)
            return False

    def clear_all(self) -> bool:
        """Tüm pipeline belleğini temizle."""
        if not self.available:
            return False
        try:
            # OSS v3: user_id filters içinde gönderilir
            self._memory.delete_all(filters={"user_id": "pipeline"})
            logger.warning("Tüm pipeline belleği temizlendi")
            return True
        except Exception:
            logger.exception("Bellek temizleme hatası")
            return False


# Singleton instance
memory_store = MemoryStore()
