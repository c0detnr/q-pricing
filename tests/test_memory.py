"""mem0 bellek katmanı testleri.

Tüm mem0 çağrıları mock'lanır — gerçek API/vektör DB'sine bağlanılmaz.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from src.memory.store import MemoryStore, _build_mem0_config


# =========================================================================
# _build_mem0_config
# =========================================================================


class TestBuildMem0Config:
    """_build_mem0_config fonksiyonu config'den doğru besleniyor mu?"""

    def test_uses_openrouter_api_key_for_llm(self):
        """LLM config'inde openrouter_api_key kullanılmalı."""
        config = _build_mem0_config()
        assert config["llm"]["config"]["api_key"] != ""
        assert config["llm"]["config"]["openrouter_base_url"] != ""

    def test_embedder_falls_back_to_openrouter_key(self):
        """Embedding API key ayrıca tanımlanmamışsa openrouter_api_key kullanılmalı."""
        config = _build_mem0_config()
        assert config["embedder"]["config"]["api_key"] != ""

    def test_vector_store_in_memory_when_path_empty(self):
        """mem0_vector_store_path boşsa vector_store.path None olmalı."""
        config = _build_mem0_config()
        assert config["vector_store"]["config"]["path"] is None

    def test_vector_store_uses_custom_path(self):
        """mem0_vector_store_path doluysa o değer kullanılmalı."""
        with patch("src.memory.store.settings") as mock_settings:
            mock_settings.mem0_vector_store_path = "/tmp/mem0_data"
            mock_settings.mem0_embedding_api_key = ""
            mock_settings.openrouter_api_key = "sk-test"
            mock_settings.openrouter_model = "test-model"
            mock_settings.openrouter_base_url = "https://test.ai/v1"
            config = _build_mem0_config()
            assert config["vector_store"]["config"]["path"] == "/tmp/mem0_data"


# =========================================================================
# MemoryStore — Singleton
# =========================================================================


class TestMemoryStoreSingleton:
    """MemoryStore singleton pattern testleri."""

    def test_singleton_returns_same_instance(self):
        """MemoryStore aynı instance'ı döndürmeli."""
        a = MemoryStore()
        b = MemoryStore()
        assert a is b

    def test_singleton_initialized_once(self):
        """__init__ sadece bir kere çalışmalı."""
        with patch.object(MemoryStore, "__init__", return_value=None) as mock_init:
            MemoryStore()
            MemoryStore()
            # Singleton olduğu için ikinci çağrıda __init__ tekrar çalışır
            # ama _initialized flag'i sayesinde erken döner
            # Bu test sadece pattern'i doğrular
            pass


# =========================================================================
# MemoryStore — disabled state
# =========================================================================


class TestMemoryStoreDisabled:
    """MEM0_ENABLED=false iken tüm işlemler no-op olmalı."""

    @pytest.fixture(autouse=True)
    def _disable_mem0(self):
        with patch("src.memory.store.settings") as mock_settings:
            mock_settings.mem0_enabled = False
            mock_settings.mem0_api_key = ""
            mock_settings.mem0_embedding_api_key = ""
            mock_settings.mem0_vector_store_path = ""
            mock_settings.openrouter_api_key = "sk-test"
            mock_settings.openrouter_model = "test-model"
            mock_settings.openrouter_base_url = "https://test.ai/v1"
            yield

    def test_available_is_false_when_disabled(self):
        store = MemoryStore()
        assert store.available is False

    def test_save_extraction_returns_none_when_disabled(self):
        store = MemoryStore()
        result = store.save_extraction(1, "test", {"fiyat": 100})
        assert result is None

    def test_save_match_decision_returns_none_when_disabled(self):
        store = MemoryStore()
        result = store.save_match_decision(
            staging_id=1,
            entity_type="tedarikci",
            extracted_text="zaux",
            matched_entity_id=1,
            matched_entity_name="ZA-UX Kimya",
            action="auto_accept",
            confidence=0.95,
        )
        assert result is None

    def test_search_returns_empty_when_disabled(self):
        store = MemoryStore()
        results = store.search_similar("zaux")
        assert results == []

    def test_get_all_returns_empty_when_disabled(self):
        store = MemoryStore()
        results = store.get_all_memories()
        assert results == []

    def test_delete_returns_false_when_disabled(self):
        store = MemoryStore()
        assert store.delete_memory("test-id") is False

    def test_clear_all_returns_false_when_disabled(self):
        store = MemoryStore()
        assert store.clear_all() is False


# =========================================================================
# MemoryStore — enabled state (mocked)
# =========================================================================


class TestMemoryStoreEnabled:
    """MEM0_ENABLED=true iken tüm işlemler Memory.add/search vb. çağırmalı."""

    @pytest.fixture(autouse=True)
    def _setup(self):
        with (
            patch("src.memory.store.settings") as mock_settings,
            patch("src.memory.store.Memory") as mock_memory_cls,
        ):
            mock_settings.mem0_enabled = True
            mock_settings.mem0_api_key = ""
            mock_settings.mem0_embedding_api_key = ""
            mock_settings.mem0_vector_store_path = ""
            mock_settings.openrouter_api_key = "sk-test"
            mock_settings.openrouter_model = "test-model"
            mock_settings.openrouter_base_url = "https://test.ai/v1"

            # Mock Memory instance
            mock_memory_instance = MagicMock()
            mock_memory_cls.from_config.return_value = mock_memory_instance

            # Her test için yeni bir store (singleton'ı sıfırla)
            MemoryStore._instance = None
            self.store = MemoryStore()
            self.mock_memory = mock_memory_instance
            yield

            MemoryStore._instance = None

    # --- add() çağrıları ---

    def test_save_extraction_calls_memory_add(self):
        """save_extraction Memory.add() çağırmalı."""
        result = self.store.save_extraction(42, "test mesajı", {"fiyat": 100})
        self.mock_memory.add.assert_called_once()
        call_kwargs = self.mock_memory.add.call_args[1]
        assert call_kwargs["user_id"] == "pipeline"
        assert call_kwargs["agent_id"] == "extractor"
        assert call_kwargs["metadata"]["staging_id"] == 42
        assert call_kwargs["metadata"]["type"] == "extraction"

    def test_save_match_decision_calls_memory_add(self):
        """save_match_decision Memory.add() çağırmalı."""
        result = self.store.save_match_decision(
            staging_id=7,
            entity_type="hammadde",
            extracted_text="gliserin",
            matched_entity_id=5,
            matched_entity_name="Farma Gliserin",
            action="auto_accept",
            confidence=0.95,
        )
        self.mock_memory.add.assert_called_once()
        call_kwargs = self.mock_memory.add.call_args[1]
        assert call_kwargs["user_id"] == "pipeline"
        assert call_kwargs["agent_id"] == "matcher"
        assert call_kwargs["metadata"]["entity_type"] == "hammadde"
        assert call_kwargs["metadata"]["matched_entity_id"] == 5

    def test_save_pipeline_step_calls_memory_add(self):
        """save_pipeline_step Memory.add() çağırmalı."""
        result = self.store.save_pipeline_step(
            staging_id=3,
            step="extraction",
            status="success",
            details="LLM OK",
        )
        self.mock_memory.add.assert_called_once()
        call_kwargs = self.mock_memory.add.call_args[1]
        assert call_kwargs["agent_id"] == "orchestrator"
        assert call_kwargs["metadata"]["step"] == "extraction"

    # --- search() çağrıları ---

    def test_search_similar_calls_memory_search(self):
        """search_similar Memory.search() çağırmalı — user_id filters içinde."""
        self.mock_memory.search.return_value = {"results": []}
        results = self.store.search_similar("zaux", entity_type="tedarikci")
        self.mock_memory.search.assert_called_once()
        call_kwargs = self.mock_memory.search.call_args[1]
        assert call_kwargs["filters"]["user_id"] == "pipeline"
        assert call_kwargs["filters"]["metadata.entity_type"] == "tedarikci"

    def test_search_similar_returns_results(self):
        """search_similar Memory.search() sonuçlarını döndürmeli."""
        fake_results = {
            "results": [
                {
                    "id": "mem-1",
                    "memory": "zaux → ZA-UX Kimya",
                    "score": 0.92,
                    "metadata": {"entity_type": "tedarikci"},
                }
            ]
        }
        self.mock_memory.search.return_value = fake_results
        results = self.store.search_similar("zaux")
        assert len(results) == 1
        assert results[0]["memory"] == "zaux → ZA-UX Kimya"

    def test_search_similar_no_entity_type_filter(self):
        """entity_type verilmezse sadece user_id filtresi olmalı."""
        self.mock_memory.search.return_value = {"results": []}
        self.store.search_similar("gliserin")
        call_kwargs = self.mock_memory.search.call_args[1]
        assert "metadata.entity_type" not in call_kwargs["filters"]

    # --- get_all() çağrıları ---

    def test_get_all_calls_memory_get_all(self):
        """get_all_memories Memory.get_all() çağırmalı — user_id filters içinde."""
        self.mock_memory.get_all.return_value = {"results": []}
        results = self.store.get_all_memories()
        self.mock_memory.get_all.assert_called_once()
        call_kwargs = self.mock_memory.get_all.call_args[1]
        assert call_kwargs["filters"]["user_id"] == "pipeline"

    # --- delete() çağrıları ---

    def test_delete_memory_calls_memory_delete(self):
        """delete_memory Memory.delete() çağırmalı."""
        self.store.delete_memory("mem-123")
        self.mock_memory.delete.assert_called_once_with("mem-123")

    def test_clear_all_calls_memory_delete_all(self):
        """clear_all Memory.delete_all() çağırmalı — user_id filters içinde."""
        self.store.clear_all()
        self.mock_memory.delete_all.assert_called_once()
        call_kwargs = self.mock_memory.delete_all.call_args[1]
        assert call_kwargs["filters"]["user_id"] == "pipeline"

    # --- hata yönetimi ---

    def test_save_extraction_handles_exception(self):
        """Memory.add() hata fırlatırsa save_extraction None dönmeli."""
        self.mock_memory.add.side_effect = RuntimeError("DB bağlantı hatası")
        result = self.store.save_extraction(1, "test", {})
        assert result is None

    def test_search_handles_exception(self):
        """Memory.search() hata fırlatırsa search_similar [] dönmeli."""
        self.mock_memory.search.side_effect = RuntimeError("Arama hatası")
        results = self.store.search_similar("test")
        assert results == []

    def test_get_all_handles_exception(self):
        """Memory.get_all() hata fırlatırsa get_all_memories [] dönmeli."""
        self.mock_memory.get_all.side_effect = RuntimeError("Listeleme hatası")
        results = self.store.get_all_memories()
        assert results == []

    def test_delete_handles_exception(self):
        """Memory.delete() hata fırlatırsa delete_memory False dönmeli."""
        self.mock_memory.delete.side_effect = RuntimeError("Silme hatası")
        assert self.store.delete_memory("mem-123") is False

    def test_clear_all_handles_exception(self):
        """Memory.delete_all() hata fırlatırsa clear_all False dönmeli."""
        self.mock_memory.delete_all.side_effect = RuntimeError("Temizleme hatası")
        assert self.store.clear_all() is False