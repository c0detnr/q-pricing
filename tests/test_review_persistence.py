"""
Review onayı + auto_accept sonrası kalıcı alias önbelleği testleri.

Senaryo: insan bir kez "bize yeni gelen tedarikçi" metnini onayladığında,
bir sonraki mesajda aynı (veya normalize eşdeğer) metin gelince fuzzy+LLM
akışına düşmeden, alias tablosundan anında AUTO_ACCEPT olarak eşleşmeli.

2 katmanlı test:
  - `src/pipeline._save_match_result`  → AUTO_ACCEPT'leri alias'a yazar
  - `src/web.app.resolve_review`      → onay anında alias'a yazar
  - `src/matching.matcher.match_field` → alias varsa fuzzy/LLM atlanır

Tüm DB çağrıları mock'lanmıştır.
"""

import asyncio
import json
from unittest.mock import patch

from src.extraction.schema import DurumTipi, HammaddeMesaji
from src.matching.matcher import match_field
from src.matching.models import EntityType, MatchAction, MatchCandidate, MatchResult

# ---------------------------------------------------------------------------
# Pipeline: AUTO_ACCEPT → alias persist
# ---------------------------------------------------------------------------


class TestPipelineAutoAcceptPersistsAlias:
    """`_save_match_result` AUTO_ACCEPT olan her eşleşmeyi alias'a yazmalı."""

    @patch("src.pipeline.save_alias")
    @patch("src.pipeline.memory_store")
    @patch("src.pipeline.prefilter_and_update")
    @patch("src.pipeline.extract_from_message")
    @patch("src.pipeline.match_field")
    @patch("src.pipeline.write_to_erp")
    @patch("src.pipeline.execute_update")
    @patch("src.pipeline.execute_insert")
    def test_auto_accept_writes_alias_for_each_field(
        self,
        mock_insert,
        mock_update,
        mock_write_erp,
        mock_match_field,
        mock_extract,
        mock_prefilter,
        mock_memory,
        mock_save_alias,
    ):
        """3 alan da AUTO_ACCEPT → 3 ayrı save_alias çağrısı."""
        from src.pipeline import _process_staging_record

        mock_extract.return_value = HammaddeMesaji(
            durum=DurumTipi.ALINMADI,
            tedarikci_firma_raw="ZA-UX Kimya",
            urun_raw="Farma Gliserin",
            ambalaj_raw="IBC",
            fiyat=1.88,
        )

        def _match(entity_type, text):
            return MatchResult(
                entity_type=entity_type,
                extracted_text=text,
                extracted_text_normalized=text.lower(),
                action=MatchAction.AUTO_ACCEPT,
                confidence=0.95,
                matched_entity_id=1,
                matched_entity_name=text,
            )

        mock_match_field.side_effect = _match
        mock_write_erp.return_value = (100, 20899, False)
        mock_prefilter.return_value = "pending"

        outcome = _process_staging_record({"id": 1, "raw_text": "test"})
        assert outcome.status == "inserted"

        # tedarikci + hammadde + ambalaj → 3 alias kaydı
        assert mock_save_alias.call_count == 3

    @patch("src.pipeline.save_alias")
    @patch("src.pipeline.memory_store")
    @patch("src.pipeline.prefilter_and_update")
    @patch("src.pipeline.extract_from_message")
    @patch("src.pipeline.match_field")
    @patch("src.pipeline.write_to_erp")
    @patch("src.pipeline.execute_update")
    @patch("src.pipeline.execute_insert")
    def test_review_action_does_not_write_alias(
        self,
        mock_insert,
        mock_update,
        mock_write_erp,
        mock_match_field,
        mock_extract,
        mock_prefilter,
        mock_memory,
        mock_save_alias,
    ):
        """REVIEW/NEW_ENTITY sonuçları alias'a yazılmamalı — kullanıcı onayı bekler."""
        from src.pipeline import _process_staging_record

        mock_extract.return_value = HammaddeMesaji(
            durum=DurumTipi.ALINMADI,
            tedarikci_firma_raw="Bilinmeyen",
            urun_raw="Farma Gliserin",
            fiyat=1.88,
        )

        def _match(entity_type, text):
            if entity_type == EntityType.TEDARIKCI:
                return MatchResult(
                    entity_type=entity_type,
                    extracted_text=text,
                    extracted_text_normalized="bilinmeyen",
                    action=MatchAction.REVIEW,
                    confidence=0.6,
                    matched_entity_id=5,
                    matched_entity_name="Tahmini Aday",
                    candidates=[
                        MatchCandidate(
                            entity_id=5, entity_name="Tahmini Aday",
                            entity_name_normalized="tahminiada",
                            fuzzy_score=60.0,
                        ),
                    ],
                )
            return MatchResult(
                entity_type=entity_type,
                extracted_text=text,
                extracted_text_normalized=text.lower(),
                action=MatchAction.AUTO_ACCEPT,
                confidence=0.95,
                matched_entity_id=10,
                matched_entity_name=text,
            )

        mock_match_field.side_effect = _match
        mock_prefilter.return_value = "pending"

        _process_staging_record({"id": 1, "raw_text": "test"})

        # Sadece hammadde AUTO_ACCEPT → 1 alias çağrısı, tedarikçi REVIEW → yok
        assert mock_save_alias.call_count == 1
        # Çağrılan alias tedarikçi değil hammadde olmalı
        called_entity_type = mock_save_alias.call_args.kwargs["entity_type"]
        assert called_entity_type == EntityType.HAMMADDE

    @patch("src.pipeline.save_alias")
    @patch("src.pipeline.memory_store")
    @patch("src.pipeline.prefilter_and_update")
    @patch("src.pipeline.extract_from_message")
    @patch("src.pipeline.match_field")
    @patch("src.pipeline.write_to_erp")
    @patch("src.pipeline.execute_update")
    @patch("src.pipeline.execute_insert")
    def test_alias_save_failure_does_not_break_pipeline(
        self,
        mock_insert,
        mock_update,
        mock_write_erp,
        mock_match_field,
        mock_extract,
        mock_prefilter,
        mock_memory,
        mock_save_alias,
    ):
        """Alias DB hatası pipeline'ı çökertmemeli — sadece log yazılır."""
        from src.pipeline import _process_staging_record

        mock_extract.return_value = HammaddeMesaji(
            durum=DurumTipi.ALINMADI,
            tedarikci_firma_raw="ZA-UX Kimya",
            urun_raw="Farma Gliserin",
            fiyat=1.88,
        )
        mock_match_field.return_value = MatchResult(
            entity_type=EntityType.TEDARIKCI,
            extracted_text="ZA-UX Kimya",
            extracted_text_normalized="zauxkimya",
            action=MatchAction.AUTO_ACCEPT,
            confidence=0.95,
            matched_entity_id=1,
            matched_entity_name="ZA-UX Kimya",
        )
        mock_save_alias.side_effect = RuntimeError("DB patladı")
        mock_write_erp.return_value = (100, 20899, False)
        mock_prefilter.return_value = "pending"

        outcome = _process_staging_record({"id": 1, "raw_text": "test"})
        assert outcome.status == "inserted"
        mock_write_erp.assert_called_once()


# ---------------------------------------------------------------------------
# Web: review onayı → alias persist
# ---------------------------------------------------------------------------


class TestResolveReviewPersistsAlias:
    """`resolve_review` approve branch'i kalıcı alias kaydetmeli."""

    @patch("src.web.app.reply_to_staging_message")
    @patch("src.web.app.memory_store")
    @patch("src.web.app.save_alias")
    @patch("src.web.app.write_to_erp_fiyat_alma")
    @patch("src.web.app.execute_update")
    @patch("src.web.app.fetch_one")
    def test_approve_writes_alias_with_normalized_text(
        self,
        mock_fetch_one,
        mock_update,
        mock_write_erp,
        mock_save_alias,
        mock_memory,
        mock_reply,
    ):
        """Onaylanan metin normalize edilip alias'a yazılmalı."""
        from src.web.app import resolve_review

        # İlk fetch_one: review queue satırı
        # İkinci fetch_one: staging_messages (write_to_erp yolu)
        mock_fetch_one.side_effect = [
            {
                "id": 42,
                "staging_message_id": 100,
                "field_type": "tedarikci",
                "extracted_text": "Za-Ux  Kimya",
                "candidate_matches_json": None,
                "resolved_entity_id": None,
            },
            {
                "llm_extraction_json": None,
                "match_result_json": None,
                "status": "review",
            },
        ]

        asyncio.run(
            resolve_review(queue_id=42, action="approve", resolved_entity_id=737)
        )

        mock_save_alias.assert_called_once()
        call = mock_save_alias.call_args
        assert call.kwargs["entity_id"] == 737
        assert call.kwargs["entity_type"] == EntityType.TEDARIKCI
        # "Za-Ux  Kimya" → normalize → "zauxkimya"
        assert call.kwargs["alias_normalized"] == "zauxkimya"
        # Bu test fixture'da llm_extraction_json/match_result_json yok → ERP insert
        # atlanır; reply de yalnız ERP insert sonrası çağrılıyor.
        mock_write_erp.assert_not_called()
        mock_reply.assert_not_called()

    @patch("src.web.app.reply_to_staging_message")
    @patch("src.web.app.memory_store")
    @patch("src.web.app.save_alias")
    @patch("src.web.app.write_to_erp_fiyat_alma")
    @patch("src.web.app.execute_update")
    @patch("src.web.app.fetch_one")
    def test_reject_does_not_write_alias(
        self,
        mock_fetch_one,
        mock_update,
        mock_write_erp,
        mock_save_alias,
        mock_memory,
        mock_reply,
    ):
        """Reddet aksiyonu alias yazmamalı."""
        from src.web.app import resolve_review

        mock_fetch_one.return_value = {
            "id": 42,
            "staging_message_id": 100,
            "field_type": "tedarikci",
            "extracted_text": "Za-Ux",
            "candidate_matches_json": None,
            "resolved_entity_id": None,
        }

        import asyncio

        asyncio.run(resolve_review(queue_id=42, action="reject"))

        mock_save_alias.assert_not_called()
        mock_reply.assert_not_called()

    @patch("src.web.app.reply_to_staging_message")
    @patch("src.web.app.memory_store")
    @patch("src.web.app.save_alias")
    @patch("src.web.app.write_to_erp_fiyat_alma")
    @patch("src.web.app.execute_update")
    @patch("src.web.app.fetch_one")
    def test_approve_without_entity_id_does_not_write_alias(
        self,
        mock_fetch_one,
        mock_update,
        mock_write_erp,
        mock_save_alias,
        mock_memory,
        mock_reply,
    ):
        """Entity seçilmeden onay gönderilirse alias yazılmamalı."""
        from src.web.app import resolve_review

        mock_fetch_one.return_value = {
            "id": 42,
            "staging_message_id": 100,
            "field_type": "tedarikci",
            "extracted_text": "Za-Ux",
            "candidate_matches_json": None,
            "resolved_entity_id": None,
        }

        import asyncio

        asyncio.run(resolve_review(queue_id=42, action="approve", resolved_entity_id=None))

        mock_save_alias.assert_not_called()
        mock_reply.assert_not_called()


class TestResolveReviewSendsWhatsAppReply:
    """ERP insert başarılı review onayı sonrası WhatsApp reply atılmalı."""

    def _resolve_review_payload(
        self,
        extracted: dict,
        match_result: dict,
    ) -> list[dict]:
        return [
            {
                "id": 42,
                "staging_message_id": 100,
                "field_type": "tedarikci",
                "extracted_text": "Za-Ux",
                "candidate_matches_json": None,
                "resolved_entity_id": None,
            },
            {
                "llm_extraction_json": json.dumps(extracted),
                "match_result_json": json.dumps(match_result),
                "status": "review",
            },
        ]

    @patch("src.web.app.reply_to_staging_message")
    @patch("src.web.app.memory_store")
    @patch("src.web.app.save_alias")
    @patch("src.web.app.write_to_erp_fiyat_alma")
    @patch("src.web.app.execute_update")
    @patch("src.web.app.fetch_one")
    def test_approve_with_full_payload_sends_reply(
        self,
        mock_fetch_one,
        mock_update,
        mock_write_erp,
        mock_save_alias,
        mock_memory,
        mock_reply,
    ):

        from src.web.app import resolve_review

        mock_write_erp.return_value = (99999, False)

        extracted = {
            "durum": "alinmadi",
            "tedarikci_firma_raw": "Za-Ux",
            "urun_raw": "Test Urun",
            "fiyat": 1.88,
        }
        match_result = {
            "tedarikci": {
                "extracted_text": "Za-Ux",
                "extracted_text_normalized": "zaux",
                "matched_entity_id": 100,
                "matched_entity_name": "Za-Ux",
            },
            "hammadde": {
                "extracted_text": "Test Urun",
                "extracted_text_normalized": "testurun",
                "matched_entity_id": 55,
                "matched_entity_name": "Test Urun",
            },
        }
        mock_fetch_one.side_effect = self._resolve_review_payload(
            extracted, match_result,
        )

        asyncio.run(
            resolve_review(queue_id=42, action="approve", resolved_entity_id=737)
        )

        mock_write_erp.assert_called_once()
        mock_reply.assert_called_once()
        assert mock_reply.call_args.args[0] == 100
        assert mock_reply.call_args.args[1].startswith("✅")
        # ERP.fiyat_alma.fid default mock değeri 0 olacak; reply bu değeri
        # taşımalı. None da kabul edilir (boş fid durumu).
        assert "id:#" in mock_reply.call_args.args[1]


# ---------------------------------------------------------------------------
# End-to-end: alias varsa fuzzy/LLM atlanır
# ---------------------------------------------------------------------------


class TestAliasBypassesFuzzyAndLlm:
    """`match_field` alias varsa fuzzy/LLM çağırmadan direkt AUTO_ACCEPT dönmeli."""

    def test_alias_hit_skips_fuzzy_and_llm(self):
        with (
            patch("src.matching.matcher.check_alias_exact_match", return_value=42) as _mock_alias,
            patch("src.matching.matcher.get_entities") as mock_get_entities,
            patch("src.matching.matcher.llm_pick_candidate") as mock_llm,
        ):
            result = match_field(EntityType.TEDARIKCI, "zaux")

        assert result.action == MatchAction.AUTO_ACCEPT
        assert result.matched_entity_id == 42
        assert result.confidence == 1.0
        mock_get_entities.assert_not_called()
        mock_llm.assert_not_called()

    def test_subsequent_messages_reuse_persisted_alias(self):
        """Aynı metin farklı varyasyonlarla gelse bile alias tek canonical id'yi
        verir; kullanıcı artık başka bir tedarikçi seçemez."""
        alias_call_log = []

        def _alias(e_type, norm):
            alias_call_log.append(norm)
            return 42

        with (
            patch("src.matching.matcher.check_alias_exact_match", side_effect=_alias),
            patch("src.matching.matcher.get_entities") as mock_get_entities,
            patch("src.matching.matcher.llm_pick_candidate") as mock_llm,
        ):
            # Farklı yazımlarla 3 ayrı mesaj işleniyor
            for variant in ("Za-Ux", "ZA-UX", "zaux kimya"):
                r = match_field(EntityType.TEDARIKCI, variant)
                assert r.matched_entity_id == 42
                assert r.action == MatchAction.AUTO_ACCEPT

        # Her mesajda alias kontrolü yapıldı (mock alias'a düştü)
        assert len(alias_call_log) == 3
        # Hiçbir mesaj fuzzy/LLM'e düşmedi
        mock_get_entities.assert_not_called()
        mock_llm.assert_not_called()
