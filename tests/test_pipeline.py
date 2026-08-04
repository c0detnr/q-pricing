"""pipeline/ ve erp/ modülleri için testler.

Tüm DB ve LLM çağrıları mock'lanmıştır.
"""

import datetime
from unittest.mock import patch

import pytest

from src.extraction.schema import DurumTipi, HammaddeMesaji
from src.matching.models import (
    EntityType,
    MatchAction,
    MatchCandidate,
    MatchResult,
)

# =========================================================================
# ERP Writer Testleri
# =========================================================================


class TestErpWriter:
    """write_to_erp fonksiyonu testleri."""

    @patch("src.erp.writer._get_erp_firma_id", return_value="1")
    @patch("src.erp.writer.execute_insert")
    @patch("src.erp.writer.fetch_one", return_value={"max_fid": 100})
    def test_fiyat_alma_insert_sets_alinma_tarihi(
        self, mock_fetch_one, mock_insert, mock_get_firma_id
    ):
        """ERP liste filtresinde kullanılan alinma_tarihi insert sırasında dolmalı."""
        from src.erp.writer import write_to_erp_fiyat_alma

        extracted = HammaddeMesaji(
            durum=DurumTipi.ALINMADI,
            tedarikci_firma_raw="Test Tedarik",
            urun_raw="Test Urun",
            fiyat=1.88,
        )
        match_results = {
            "tedarikci": MatchResult(
                entity_type=EntityType.TEDARIKCI,
                extracted_text="Test Tedarik",
                extracted_text_normalized="testtedarik",
                action=MatchAction.AUTO_ACCEPT,
                confidence=0.95,
                matched_entity_id=42,
                matched_entity_name="Test Tedarik",
            ),
            "hammadde": MatchResult(
                entity_type=EntityType.HAMMADDE,
                extracted_text="Test Urun",
                extracted_text_normalized="testurun",
                action=MatchAction.AUTO_ACCEPT,
                confidence=0.95,
                matched_entity_id=55,
                matched_entity_name="Test Urun",
            ),
        }

        write_to_erp_fiyat_alma(extracted, match_results, staging_message_id=1)

        sql, params = mock_insert.call_args_list[0].args
        assert "al_sat_tarih, alinma_tarih" in sql
        assert params[2] == 42  # Tedarikçi eşleşmesinden gelen ERP.tedarikciler.tid
        assert params[3] == datetime.date.today()
        assert params[4] == datetime.date.today()
        assert params[5] == 55

    @patch("src.erp.writer.execute_insert")
    @patch("src.erp.writer.execute_update")
    @patch("src.erp.writer.fetch_one")
    def test_write_success(self, mock_fetch_one, mock_update, mock_insert):
        """Başarılı ERP yazma."""
        from src.erp.writer import write_to_erp

        mock_fetch_one.return_value = None  # tedarikçi/hammadde/ambalaj yok → oluşturulacak
        mock_insert.return_value = 100  # fiyat_kaydi=100

        extracted = HammaddeMesaji(
            durum=DurumTipi.ALINMADI,
            tedarikci_firma_raw="Test Tedarik",
            urun_raw="Test Urun",
            fiyat=1.88,
            ambalaj_raw="IBC",
        )
        match_results = {
            "tedarikci": MatchResult(
                entity_type=EntityType.TEDARIKCI,
                extracted_text="Test Tedarik",
                extracted_text_normalized="testtedarik",
                action=MatchAction.AUTO_ACCEPT,
                confidence=0.95,
                matched_entity_id=42,
                matched_entity_name="Test Tedarik",
            ),
            "hammadde": MatchResult(
                entity_type=EntityType.HAMMADDE,
                extracted_text="Test Urun",
                extracted_text_normalized="testurun",
                action=MatchAction.AUTO_ACCEPT,
                confidence=0.95,
                matched_entity_id=55,
                matched_entity_name="Test Urun",
            ),
            "ambalaj": MatchResult(
                entity_type=EntityType.AMBALAJ,
                extracted_text="IBC",
                extracted_text_normalized="ibc",
                action=MatchAction.AUTO_ACCEPT,
                confidence=0.95,
                matched_entity_id=66,
                matched_entity_name="IBC",
            ),
        }

        local_id, erp_fid, stok_atlandi = write_to_erp(
            extracted, match_results, staging_message_id=1,
        )

        assert local_id == 100
        assert stok_atlandi is False
        mock_update.assert_called_once_with(
            "UPDATE staging_messages SET status = 'inserted', erp_record_id = %s WHERE id = %s",
            (100, 1),
        )

    @patch("src.erp.writer.execute_insert")
    @patch("src.erp.writer.execute_update")
    @patch("src.erp.writer.fetch_one")
    def test_write_missing_tedarikci(self, mock_fetch_one, mock_update, mock_insert):
        """Tedarikçi eşleşmesi yoksa ValueError fırlatılmalı."""
        from src.erp.writer import write_to_erp

        extracted = HammaddeMesaji(durum=DurumTipi.ALINMADI)
        match_results = {}

        with pytest.raises(ValueError, match="Tedarikçi eşleşmesi zorunludur"):
            write_to_erp(extracted, match_results, staging_message_id=1)

    @patch("src.erp.writer.execute_insert")
    @patch("src.erp.writer.execute_update")
    @patch("src.erp.writer.fetch_one")
    def test_write_db_error(self, mock_fetch_one, mock_update, mock_insert):
        """DB hatası durumunda write_to_erp exception fırlatır."""
        from src.erp.writer import write_to_erp

        mock_fetch_one.return_value = {"id": 42}
        mock_insert.side_effect = Exception("DB bağlantı hatası")

        extracted = HammaddeMesaji(
            durum=DurumTipi.ALINMADI,
            tedarikci_firma_raw="Test",
            urun_raw="Test",
        )
        match_results = {
            "tedarikci": MatchResult(
                entity_type=EntityType.TEDARIKCI,
                extracted_text="Test",
                extracted_text_normalized="test",
                action=MatchAction.AUTO_ACCEPT,
                confidence=0.95,
                matched_entity_id=42,
            ),
            "hammadde": MatchResult(
                entity_type=EntityType.HAMMADDE,
                extracted_text="Test",
                extracted_text_normalized="test",
                action=MatchAction.AUTO_ACCEPT,
                confidence=0.95,
                matched_entity_id=55,
            ),
        }

        with pytest.raises(Exception, match="DB bağlantı hatası"):
            write_to_erp(extracted, match_results, staging_message_id=1)


def test_format_outcome_message_reports_skipped_stock():
    """Fiyat kaydı başarılı olsa da eksik miktar stok uyarısı üretir."""
    from src.pipeline import ProcessOutcome, _format_outcome_message

    outcome = ProcessOutcome(
        staging_id=42,
        status="inserted",
        erp_fid=20883,
        stok_atlandi=True,
    )

    assert _format_outcome_message(outcome) == (
        "✅ Eklendi  id:#20883  ⛔ Miktar verisi olmadığı için giriş yapılamadı"
    )


_FIRMA_ISIMLERI_SAMPLE = [
    {"firma_isim_id": 1, "firma_isim": "MZ",
     "unvan": "MEGAZİRVE DERİ TEKS. OTO EML.MÜŞ END. ZİRA. VE İNŞ. KİM. TUR. SAN. TİC. LTD. ŞTİ"},
    {"firma_isim_id": 2, "firma_isim": "MB",
     "unvan": "MARS BARC KİMYA PAZARLAMA SANAYİ TİCARET LTD ŞTİ"},
    {"firma_isim_id": 3, "firma_isim": "ARN", "unvan": "ARON PAZARLAMA SANAYİ VE TİC. AŞ."},
    {"firma_isim_id": 5, "firma_isim": "LX",
     "unvan": "LUX PAZARLAMA İHRACAT İTHALAT AŞ."},
    {"firma_isim_id": 8, "firma_isim": "REX",
     "unvan": "REX PAZARLAMA İTHALAT İHRACAT AŞ."},
]


def _reset_firma_cache():
    """Testler arası module-level cache'i temizle."""
    from src.erp import writer

    writer._firma_isimleri_cache = None


class TestGetErpFirmaId:
    """_get_erp_firma_id firma_isimleri tablosunu gerçekten sorgular."""

    def setup_method(self):
        _reset_firma_cache()

    def teardown_method(self):
        _reset_firma_cache()

    @patch("src.erp.writer.fetch_all")
    def test_short_code_lowercase(self, mock_fetch_all):
        """Kısa firma kodu (mz → 1) normalize edilerek eşleşmeli."""
        from src.erp.writer import _get_erp_firma_id

        mock_fetch_all.return_value = _FIRMA_ISIMLERI_SAMPLE

        assert _get_erp_firma_id("mz") == "1"
        assert _get_erp_firma_id("MZ") == "1"
        assert _get_erp_firma_id("  mz  ") == "1"

    @patch("src.erp.writer.fetch_all")
    def test_short_code_other_firms(self, mock_fetch_all):
        """Diğer firma kodları (mb, arn, lx, rex) doğru ID'lere eşlenmeli."""
        from src.erp.writer import _get_erp_firma_id

        mock_fetch_all.return_value = _FIRMA_ISIMLERI_SAMPLE

        assert _get_erp_firma_id("rex") == "8"
        assert _get_erp_firma_id("REX") == "8"
        assert _get_erp_firma_id("arn") == "3"
        assert _get_erp_firma_id("lx") == "5"
        assert _get_erp_firma_id("mb") == "2"

    @patch("src.erp.writer.fetch_all")
    def test_full_unvan_match(self, mock_fetch_all):
        """Tam ünvan (REX PAZARLAMA İTHALAT İHRACAT AŞ.) normalize edilip eşleşmeli.

        DB unvanı: "REX PAZARLAMA İTHALAT İHRACAT AŞ." → normalize "rexpazarlamaihlalatihracatas"
        """
        from src.erp.writer import _get_erp_firma_id

        mock_fetch_all.return_value = _FIRMA_ISIMLERI_SAMPLE

        assert _get_erp_firma_id("REX PAZARLAMA İTHALAT İHRACAT AŞ.") == "8"
        # Sıra DB'deki ünvanla aynı olmalı (İTHALAT önce)
        assert _get_erp_firma_id("rex pazarlama ithalat ihracat a.ş.") == "8"
        # Ayraç (tire, /, .) kaldırma + Türkçe karakter sadeleştirme
        assert _get_erp_firma_id("Rex-Pazarlama/İthalat-İhracat A.Ş.") == "8"

    @patch("src.erp.writer.fetch_all")
    def test_turkish_chars_normalized(self, mock_fetch_all):
        """Türkçe karakterler (İ→i, ı→i, ş→s, ğ→g) normalize edilerek tam ünvan eşleşmeli.

        DB firma_isim'leri (MZ, MB, ARN, LX, REX) İngilizce; ünvanlar ise tam
        Türkçe ünvanı içeriyor. Girdi olarak tam Türkçe ünvan gönderilince
        normalize sonrası birebir eşleşir.
        """
        from src.erp.writer import _get_erp_firma_id

        mock_fetch_all.return_value = _FIRMA_ISIMLERI_SAMPLE

        # Türkçe ş/İ → s/i dönüşümüyle ünvan eşleşmesi
        assert _get_erp_firma_id("REX PAZARLAMA İTHALAT İHRACAT A.Ş.") == "8"
        # MEGAZİRVE ünvanı (nokta, &, & gibi ayraçlar kaldırılır)
        full_unvan_1 = (
            "MEGAZİRVE DERİ TEKS. OTO EML.MÜŞ END. ZİRA. VE İNŞ. KİM. "
            "TUR. SAN. TİC. LTD. ŞTİ"
        )
        assert _get_erp_firma_id(full_unvan_1) == "1"

    @patch("src.erp.writer.fetch_all")
    def test_unknown_returns_default(self, mock_fetch_all):
        """Bilinmeyen firma → warning + varsayılan ID '1' dönmeli."""
        from src.erp.writer import _get_erp_firma_id

        mock_fetch_all.return_value = _FIRMA_ISIMLERI_SAMPLE

        wr_logger = __import__("src.erp.writer", fromlist=["logger"]).logger
        with patch.object(wr_logger, "warning") as mock_warn:
            result = _get_erp_firma_id("TANIMSIZ FIRMA XYZ")

        assert result == "1"
        mock_warn.assert_called_once()
        assert "eşleşmedi" in mock_warn.call_args[0][0]

    @patch("src.erp.writer.fetch_all")
    def test_empty_or_none_returns_default(self, mock_fetch_all):
        """Boş/None → varsayılan ID, DB'ye sorgu atılmamalı."""
        from src.erp.writer import _get_erp_firma_id

        assert _get_erp_firma_id(None) == "1"
        assert _get_erp_firma_id("") == "1"
        assert _get_erp_firma_id("   ") == "1"
        mock_fetch_all.assert_not_called()

    @patch("src.erp.writer.fetch_all")
    def test_cache_avoids_repeat_query(self, mock_fetch_all):
        """Aynı process içinde birden çok çağrıda DB yalnız 1 kez sorgulanmalı."""
        from src.erp.writer import _get_erp_firma_id

        mock_fetch_all.return_value = _FIRMA_ISIMLERI_SAMPLE

        _get_erp_firma_id("mz")
        _get_erp_firma_id("rex")
        _get_erp_firma_id("LX")

        assert mock_fetch_all.call_count == 1

    @patch("src.erp.writer.fetch_all")
    def test_db_query_uses_correct_table_and_filter(self, mock_fetch_all):
        """fetch_all doğru tablo + WHERE filtresiyle çağrılmalı."""
        from src.erp.writer import _get_erp_firma_id

        mock_fetch_all.return_value = []
        _get_erp_firma_id("foo")

        mock_fetch_all.assert_called_once()
        query = mock_fetch_all.call_args.args[0]
        assert "ERP.firma_isimleri" in query
        assert "firma_isim_id" in query
        assert "firma_isim" in query
        assert "unvan" in query
        # fetch_all default parametre () — kontrolü opsiyonel
        params = mock_fetch_all.call_args.args[1] if len(mock_fetch_all.call_args.args) > 1 else ()
        assert params == ()


# =========================================================================
# Pipeline Testleri
# =========================================================================


class TestPipeline:
    """process_pending_messages ve _process_staging_record testleri."""

    @patch("src.pipeline.fetch_all")
    @patch("src.pipeline._process_staging_record")
    def test_no_pending_messages(self, mock_process, mock_fetch_all):
        """Pending mesaj yoksa 0 dönmeli."""
        from src.pipeline import process_pending_messages

        mock_fetch_all.return_value = []

        result = process_pending_messages()
        assert result == 0
        mock_process.assert_not_called()

    @patch("src.pipeline.fetch_all")
    @patch("src.pipeline._process_staging_record")
    def test_process_pending(self, mock_process, mock_fetch_all):
        """Pending mesajlar sırayla işlenmeli."""
        from src.pipeline import process_pending_messages

        mock_fetch_all.return_value = [
            {"id": 1, "raw_text": "mesaj 1"},
            {"id": 2, "raw_text": "mesaj 2"},
        ]

        result = process_pending_messages(limit=5)
        assert result == 2
        assert mock_process.call_count == 2

    def test_ignored_outcome_skips_whatsapp_reply(self):
        """Fiyat dışı mesaj → WhatsApp reply gönderilmemeli.

        prefilter 'ignored' döndüğünde _send_outcome_reply Evolution API'yi
        hiç çağırmamalı. Bu sessiz davranış, kullanıcıya yanıltıcı
        '⛔ Eklenemedi' bildirimi gitmesini engeller.
        """
        from src.pipeline import ProcessOutcome, _send_outcome_reply

        outcome = ProcessOutcome(staging_id=42, status="ignored")

        with patch(
            "src.ingestion.evolution._send_whatsapp_reply",
        ) as mock_send:
            _send_outcome_reply(
                outcome,
                "120363@g.us",
                "MSG-42",
                source_message_text="Günaydın",
            )

        mock_send.assert_not_called()

    def test_inserted_outcome_still_sends_reply(self):
        """Fiyat mesajı başarıyla işlendiyse WhatsApp reply gönderilmeli.

        `_send_outcome_reply` yalnızca `ignored` durumunda sessiz kalır;
        `inserted` ve diğer durumlarda bildirim metni kullanıcıya iletilir.
        """
        from src.pipeline import ProcessOutcome, _send_outcome_reply

        outcome = ProcessOutcome(staging_id=42, status="inserted", erp_record_id=99)

        with patch(
            "src.ingestion.evolution._send_whatsapp_reply",
        ) as mock_send:
            _send_outcome_reply(
                outcome,
                "120363@g.us",
                "MSG-42",
                source_message_text="Fiyat mesajı",
            )

        mock_send.assert_called_once()
        args = mock_send.call_args.args
        assert args[0] == "120363@g.us"
        assert args[1].startswith("✅ Eklendi")
        assert args[2] == "MSG-42"
        assert args[3] == "Fiyat mesajı"

    @patch("src.pipeline.memory_store")
    @patch("src.pipeline.save_alias")
    @patch("src.pipeline.prefilter_and_update")
    @patch("src.pipeline.extract_from_message")
    @patch("src.pipeline.match_field")
    @patch("src.pipeline.write_to_erp")
    @patch("src.pipeline.execute_update")
    @patch("src.pipeline.execute_insert")
    def test_process_auto_accept(
        self,
        mock_insert,
        mock_update,
        mock_write_erp,
        mock_match_field,
        mock_extract,
        mock_save_alias,
        mock_prefilter,
        mock_memory,
    ):
        """Tüm alanlar AUTO_ACCEPT ise ERP'ye yazılmalı."""
        from src.pipeline import _process_staging_record

        # Mock extraction
        mock_extract.return_value = HammaddeMesaji(
            durum=DurumTipi.ALINMADI,
            tedarikci_firma_raw="ZA-UX Kimya",
            urun_raw="Farma Gliserin",
            ambalaj_raw="IBC",
            fiyat=1.88,
        )

        # Mock matching - hepsi auto_accept
        def _match_side_effect(entity_type, text):
            if entity_type == EntityType.TEDARIKCI:
                return MatchResult(
                    entity_type=entity_type,
                    extracted_text=text,
                    extracted_text_normalized="zauxkimya",
                    action=MatchAction.AUTO_ACCEPT,
                    confidence=0.95,
                    matched_entity_id=1,
                    matched_entity_name="ZA-UX Kimya",
                )
            elif entity_type == EntityType.HAMMADDE:
                return MatchResult(
                    entity_type=entity_type,
                    extracted_text=text,
                    extracted_text_normalized="farmagliserin",
                    action=MatchAction.AUTO_ACCEPT,
                    confidence=0.95,
                    matched_entity_id=10,
                    matched_entity_name="Farma Gliserin",
                )
            else:
                return MatchResult(
                    entity_type=entity_type,
                    extracted_text=text,
                    extracted_text_normalized="ibc",
                    action=MatchAction.AUTO_ACCEPT,
                    confidence=0.95,
                    matched_entity_id=20,
                    matched_entity_name="IBC",
                )

        mock_match_field.side_effect = _match_side_effect
        mock_write_erp.return_value = 100
        mock_prefilter.return_value = "pending"

        _process_staging_record({"id": 1, "raw_text": "test mesaj"})

        # ERP'ye yazma çağrılmış olmalı
        mock_write_erp.assert_called_once()
        # Status 'inserted' set edilmeli (write_to_erp içinde)
        # Pipeline'da review set edilmemeli
        # (write_to_erp zaten status'u 'inserted' yapar)

    @patch("src.pipeline.memory_store")
    @patch("src.pipeline.save_alias")
    @patch("src.pipeline.prefilter_and_update")
    @patch("src.pipeline.extract_from_message")
    @patch("src.pipeline.match_field")
    @patch("src.pipeline.write_to_erp")
    @patch("src.pipeline.execute_update")
    @patch("src.pipeline.execute_insert")
    def test_process_review(
        self,
        mock_insert,
        mock_update,
        mock_write_erp,
        mock_match_field,
        mock_extract,
        mock_save_alias,
        mock_prefilter,
        mock_memory,
    ):
        """Herhangi bir alan REVIEW ise review kuyruğuna eklenmeli."""
        from src.pipeline import _process_staging_record

        mock_extract.return_value = HammaddeMesaji(
            durum=DurumTipi.ALINMADI,
            tedarikci_firma_raw="Bilinmeyen Firma",
            urun_raw="Farma Gliserin",
            fiyat=1.88,
        )

        def _match_side_effect(entity_type, text):
            if entity_type == EntityType.TEDARIKCI:
                return MatchResult(
                    entity_type=entity_type,
                    extracted_text=text,
                    extracted_text_normalized="bilinmeyenfirma",
                    action=MatchAction.NEW_ENTITY,
                    confidence=0.3,
                    matched_entity_id=None,
                    candidates=[
                        MatchCandidate(
                            entity_id=1, entity_name="ZA-UX Kimya",
                            entity_name_normalized="zauxkimya", fuzzy_score=30.0,
                        ),
                    ],
                )
            else:
                return MatchResult(
                    entity_type=entity_type,
                    extracted_text=text,
                    extracted_text_normalized="farmagliserin",
                    action=MatchAction.AUTO_ACCEPT,
                    confidence=0.95,
                    matched_entity_id=10,
                    matched_entity_name="Farma Gliserin",
                )

        mock_match_field.side_effect = _match_side_effect
        mock_prefilter.return_value = "pending"

        _process_staging_record({"id": 1, "raw_text": "test mesaj"})

        # ERP'ye yazma çağrılmamalı
        mock_write_erp.assert_not_called()
        # review kuyruğuna INSERT yapılmış olmalı (candidates var)
        mock_insert.assert_called_once()
