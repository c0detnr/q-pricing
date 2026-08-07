"""src.erp.writer modülü için testler.

Kur dönüşümü + USD standardı testleri. DB ve HTTP çağrıları mock'lanır.
"""

from unittest.mock import patch

from mysql.connector import Error as MySQLError
import pytest

from src.erp import writer
from src.extraction.schema import DurumTipi, HammaddeMesaji, ParaBirimi
from src.matching.models import EntityType


@pytest.fixture(autouse=True)
def _reset_kur_cache():
    """Her test öncesi modül cache'ini sıfırla."""
    writer._kur_cache.clear()
    yield
    writer._kur_cache.clear()


# ---------- _convert_to_usd ----------

class TestConvertToUsd:
    """Saf dönüşüm fonksiyonu testleri."""

    def test_usd_passes_through(self):
        """USD fiyat dönüşümsüz geçer."""
        fiyat_usd, usd, eur = writer._convert_to_usd(1.50, "USD", 47.4, 54.5)
        assert fiyat_usd == 1.50
        assert usd == 47.4
        assert eur == 54.5

    def test_tl_converts_via_usd_kur(self):
        """TL fiyat usd_kur'a bölünür."""
        # 200 TL, usd_kur=47 → ~4.26 USD
        fiyat_usd, _, _ = writer._convert_to_usd(200.0, "TL", 47.0, 54.0)
        assert fiyat_usd == pytest.approx(4.2553, rel=1e-3)

    def test_tl_lowercase_tr(self):
        """'tr' lowercase kısaltması da çalışır."""
        fiyat_usd, _, _ = writer._convert_to_usd(47.0, "tr", 47.0, 54.0)
        assert fiyat_usd == pytest.approx(1.0)

    def test_tl_enum_try(self):
        """ParaBirimi.TRY enum değeri çalışır."""
        fiyat_usd, _, _ = writer._convert_to_usd(100.0, "TRY", 50.0, 55.0)
        assert fiyat_usd == pytest.approx(2.0)

    def test_eur_converts_via_parity(self):
        """EUR: eur_kur / usd_kur paritesi ile çarpılır."""
        # 1 EUR, eur_kur=54, usd_kur=47 → 1 * 54/47 ≈ 1.1489 USD
        fiyat_usd, _, _ = writer._convert_to_usd(1.0, "EUR", 47.0, 54.0)
        assert fiyat_usd == pytest.approx(1.1489, rel=1e-3)

    def test_eur_lowercase_euro(self):
        """'euro' yazımı da çalışır."""
        # 2 EUR, eur_kur=54, usd_kur=47 → 2 * 54/47 ≈ 2.2979 USD
        fiyat_usd, _, _ = writer._convert_to_usd(2.0, "euro", 47.0, 54.0)
        assert fiyat_usd == pytest.approx(2.2979, rel=1e-3)

    def test_none_fiyat_returns_none(self):
        """Fiyat None ise USD de None döner."""
        fiyat_usd, usd, eur = writer._convert_to_usd(None, "USD", 47.0, 54.0)
        assert fiyat_usd is None
        assert usd == 47.0
        assert eur == 54.0

    def test_unknown_para_birimi_passes_through(self):
        """Tanımsız para birimi (örn: 'gbp') olduğu gibi yazılır."""
        fiyat_usd, _, _ = writer._convert_to_usd(5.0, "gbp", 47.0, 54.0)
        assert fiyat_usd == 5.0

    def test_none_para_birimi_passes_through(self):
        """Para birimi None ise fiyat_usd = fiyat."""
        fiyat_usd, _, _ = writer._convert_to_usd(3.0, None, 47.0, 54.0)
        assert fiyat_usd == 3.0

    def test_tl_with_zero_usd_kur_falls_back(self):
        """usd_kur=0 ise dönüşüm yapılmaz, fiyat_usd = fiyat."""
        fiyat_usd, usd, eur = writer._convert_to_usd(100.0, "TL", 0.0, 54.0)
        assert fiyat_usd == 100.0
        assert usd == 0.0

    def test_eur_with_zero_eur_kur_falls_back(self):
        """EUR dönüşümünde eur_kur=0 ise fallback."""
        fiyat_usd, _, _ = writer._convert_to_usd(2.0, "EUR", 47.0, 0.0)
        assert fiyat_usd == 2.0

    def test_uppercase_normalized(self):
        """Büyük harf normalizasyonu."""
        fiyat_usd, _, _ = writer._convert_to_usd(100.0, "USD", 47.0, 54.0)
        assert fiyat_usd == 100.0


# ---------- Vade ("pesin") mantığı ----------


class TestVadePesin:
    """ERP.fiyat_alma.vade sütununa ödeme şekli 'Peşin' ise 'pesin' yazılmalı."""

    @patch("src.erp.writer._get_erp_firma_id", return_value="1")
    @patch("src.erp.writer.execute_insert")
    @patch("src.erp.writer.fetch_one", return_value={"max_fid": 100})
    def test_pesin_yazilir(self, mock_fetch_one, mock_insert, mock_firma):
        """odeme_sekli='Peşin' → vade='pesin'."""
        from src.erp.writer import write_to_erp_fiyat_alma

        extracted = HammaddeMesaji(
            durum=DurumTipi.ALINMADI,
            tedarikci_firma_raw="Test",
            urun_raw="Test",
            fiyat=1.0,
            para_birimi=ParaBirimi.USD,
            odeme_sekli="Peşin",
        )
        match_results = {
            "tedarikci": _mr(1, "Test"),
            "hammadde": _mr(2, "Test"),
        }
        write_to_erp_fiyat_alma(extracted, match_results, staging_message_id=1)
        # İlk INSERT ERP.fiyat_alma; sonraki ERP.fiyat_alma_gonderim.
        params = mock_insert.call_args_list[0].args[1]
        # INSERT sırası: ... vade ... (13. parametre, 0-indexed 12)
        assert params[12] == "pesin"

    @patch("src.erp.writer._get_erp_firma_id", return_value="1")
    @patch("src.erp.writer.execute_insert")
    @patch("src.erp.writer.fetch_one", return_value={"max_fid": 100})
    def test_pesin_uppercase_ve_bosluk(self, mock_fetch_one, mock_insert, mock_firma):
        """'PEŞİN', ' pesin  ', 'PESIN' gibi varyasyonlar da 'pesin' yazılmalı."""
        from src.erp.writer import write_to_erp_fiyat_alma

        for val in ["PEŞİN", " pesin  ", "PESIN", "Peşin Ödeme"]:
            extracted = HammaddeMesaji(
                durum=DurumTipi.ALINMADI,
                tedarikci_firma_raw="Test",
                urun_raw="Test",
                fiyat=1.0,
                para_birimi=ParaBirimi.USD,
                odeme_sekli=val,
            )
            match_results = {
                "tedarikci": _mr(1, "Test"),
                "hammadde": _mr(2, "Test"),
            }
            write_to_erp_fiyat_alma(extracted, match_results, staging_message_id=1)
            params = mock_insert.call_args_list[0].args[1]
            assert params[12] == "pesin", f"{val!r} için pesin yazılmadı"

    @patch("src.erp.writer._get_erp_firma_id", return_value="1")
    @patch("src.erp.writer.execute_insert")
    @patch("src.erp.writer.fetch_one", return_value={"max_fid": 100})
    def test_pesin_degilse_gun_sayisi_yazilir(
        self, mock_fetch_one, mock_insert, mock_firma
    ):
        """Ödeme 'peşin' değilse fiyat_gecerlilik_gun yazılmalı."""
        from src.erp.writer import write_to_erp_fiyat_alma

        extracted = HammaddeMesaji(
            durum=DurumTipi.ALINMADI,
            tedarikci_firma_raw="Test",
            urun_raw="Test",
            fiyat=1.0,
            para_birimi=ParaBirimi.USD,
            odeme_sekli="30 gün vade",
            fiyat_gecerlilik_gun=30,
        )
        match_results = {
            "tedarikci": _mr(1, "Test"),
            "hammadde": _mr(2, "Test"),
        }
        write_to_erp_fiyat_alma(extracted, match_results, staging_message_id=1)
        params = mock_insert.call_args_list[0].args[1]
        assert params[12] == "30"


def _mr(entity_id: int, name: str):
    from src.matching.models import MatchAction, MatchResult
    return MatchResult(
        entity_type=EntityType.HAMMADDE,
        extracted_text="test",
        extracted_text_normalized="test",
        action=MatchAction.AUTO_ACCEPT,
        matched_entity_id=entity_id,
        matched_entity_name=name,
        confidence=1.0,
    )


# ---------- _fetch_kur ----------

class TestFetchKur:
    """Kur cache + API çağrısı testleri."""

    def test_successful_fetch_caches(self):
        """Başarılı API çağrısı cache'e yazar, ikinci çağrıda HTTP yok."""
        mock_response = _mock_kur_response(47.4305, 54.5822)

        with patch.object(writer.httpx, "get", return_value=mock_response) as mock_get:
            usd1, eur1 = writer._fetch_kur()
            usd2, eur2 = writer._fetch_kur()

        assert (usd1, eur1) == (47.4305, 54.5822)
        assert (usd2, eur2) == (47.4305, 54.5822)
        # İkinci çağrı cache'den geldi, HTTP yapılmadı
        assert mock_get.call_count == 1

    def test_http_error_returns_zero(self):
        """HTTP hatası (4xx/5xx) → (0, 0)."""
        import httpx

        mock_response = _mock_kur_response(47.0, 54.0, status_code=500)
        mock_response.raise_for_status.side_effect = httpx.HTTPStatusError(
            "500", request=None, response=mock_response,
        )

        with patch.object(writer.httpx, "get", return_value=mock_response):
            usd, eur = writer._fetch_kur()

        assert usd == 0.0
        assert eur == 0.0

    def test_timeout_returns_zero(self):
        """Timeout → (0, 0)."""
        import httpx

        with patch.object(
            writer.httpx, "get",
            side_effect=httpx.TimeoutException("timeout"),
        ):
            usd, eur = writer._fetch_kur()

        assert usd == 0.0
        assert eur == 0.0

    def test_malformed_response_returns_zero(self):
        """Beklenen key yoksa (0, 0)."""
        mock_response = _mock_kur_raw({"wrong_key": {"0": "1.0"}})

        with patch.object(writer.httpx, "get", return_value=mock_response):
            usd, eur = writer._fetch_kur()

        assert usd == 0.0
        assert eur == 0.0

    def test_ttl_expiry_re_fetches(self):
        """TTL (1 saat) aşılınca API tekrar çağrılır."""
        from datetime import datetime, timedelta

        mock_v1 = _mock_kur_response(40.0, 50.0)
        mock_v2 = _mock_kur_response(48.0, 55.0)

        base_time = datetime(2026, 8, 3, 10, 0, 0)

        with patch.object(writer.httpx, "get", side_effect=[mock_v1, mock_v2]):
            with patch.object(writer.datetime, "datetime") as mock_dt:
                # İlk çağrı: base_time
                mock_dt.now.return_value = base_time
                mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
                usd1, eur1 = writer._fetch_kur()

                # 59 dakika sonra: cache hala geçerli
                mock_dt.now.return_value = base_time + timedelta(minutes=59)
                usd2, eur2 = writer._fetch_kur()

                # 61 dakika sonra: cache stale, tekrar fetch
                mock_dt.now.return_value = base_time + timedelta(minutes=61)
                usd3, eur3 = writer._fetch_kur()

        assert (usd1, eur1) == (40.0, 50.0)
        assert (usd2, eur2) == (40.0, 50.0)  # cache
        assert (usd3, eur3) == (48.0, 55.0)  # yeniden çekildi


# ---------- write_to_erp_fiyat_alma entegrasyon ----------

class TestWriteToErpFiyatAlmaUsd:
    """write_to_erp_fiyat_alma INSERT tuple değerleri USD standardına uygun mu?"""

    def _make_extracted(
        self, fiyat=1.50, para_birimi=ParaBirimi.USD,
    ) -> HammaddeMesaji:
        return HammaddeMesaji(
            durum=DurumTipi.ALINMADI,
            fiyat=fiyat,
            para_birimi=para_birimi,
            birim="kg",
        )

    def _match(self, entity_id=1, name="Test", entity_type=EntityType.TEDARIKCI):
        from src.matching.models import MatchAction, MatchResult

        return MatchResult(
            entity_type=entity_type,
            extracted_text="x",
            extracted_text_normalized="x",
            action=MatchAction.AUTO_ACCEPT,
            confidence=1.0,
            matched_entity_id=entity_id,
            matched_entity_name=name,
        )

    def _capture_insert_tuple(self):
        """execute_insert çağrısının tuple argümanını yakala."""
        captured = {}

        def fake_execute(sql, params):
            if "INSERT INTO ERP.fiyat_alma (" in sql:
                captured["sql"] = sql
                captured["params"] = params
            return 12345

        return captured, fake_execute

    def test_usd_message_writes_usd(self):
        """USD mesaj → fiyat_usd = fiyat, para_birimi='usd'."""
        extracted = self._make_extracted(fiyat=1.50, para_birimi=ParaBirimi.USD)
        match_results = {
            "tedarikci": self._match(1, "Ted A", EntityType.TEDARIKCI),
            "hammadde": self._match(2, "Ham A", EntityType.HAMMADDE),
        }
        captured, fake = self._capture_insert_tuple()

        with patch.object(writer, "_fetch_kur", return_value=(47.0, 54.0)), \
             patch.object(writer, "_get_next_fid", return_value=99999), \
             patch.object(writer, "_get_erp_firma_id", return_value="1"), \
             patch.object(writer, "execute_insert", side_effect=fake):
            writer.write_to_erp_fiyat_alma(extracted, match_results, 1)

        params = captured["params"]
        # params indexleri: 8=orj_fiyat, 9=fiyat, 10=para_birimi, son-2=eur_kur, son-1=usd_kur
        assert params[8] == 1.50  # orj_fiyat
        assert params[9] == 1.50  # fiyat_usd
        assert params[10] == "usd"
        assert params[-2] == 54.0  # eur_kur
        assert params[-1] == 47.0  # usd_kur

    def test_tl_message_converts_to_usd(self):
        """TL mesaj → fiyat_usd küçük değer."""
        extracted = self._make_extracted(fiyat=200.0, para_birimi=ParaBirimi.TRY)
        match_results = {
            "tedarikci": self._match(1, entity_type=EntityType.TEDARIKCI),
            "hammadde": self._match(2, entity_type=EntityType.HAMMADDE),
        }
        captured, fake = self._capture_insert_tuple()

        with patch.object(writer, "_fetch_kur", return_value=(47.0, 54.0)), \
             patch.object(writer, "_get_next_fid", return_value=99999), \
             patch.object(writer, "_get_erp_firma_id", return_value="1"), \
             patch.object(writer, "execute_insert", side_effect=fake):
            writer.write_to_erp_fiyat_alma(extracted, match_results, 1)

        params = captured["params"]
        assert params[8] == 200.0  # orj_fiyat (ham TL)
        assert params[9] == pytest.approx(4.2553, rel=1e-3)  # USD
        assert params[10] == "tl"
        assert params[-2] == 54.0
        assert params[-1] == 47.0

    def test_eur_message_converts_to_usd(self):
        """EUR mesaj → USD'ye çevrilir."""
        extracted = self._make_extracted(fiyat=1.0, para_birimi=ParaBirimi.EUR)
        match_results = {
            "tedarikci": self._match(1, entity_type=EntityType.TEDARIKCI),
            "hammadde": self._match(2, entity_type=EntityType.HAMMADDE),
        }
        captured, fake = self._capture_insert_tuple()

        with patch.object(writer, "_fetch_kur", return_value=(47.0, 54.0)), \
             patch.object(writer, "_get_next_fid", return_value=99999), \
             patch.object(writer, "_get_erp_firma_id", return_value="1"), \
             patch.object(writer, "execute_insert", side_effect=fake):
            writer.write_to_erp_fiyat_alma(extracted, match_results, 1)

        params = captured["params"]
        assert params[8] == 1.0  # orj_fiyat (ham EUR)
        assert params[9] == pytest.approx(1.1489, rel=1e-3)  # USD (1 EUR * 54/47)
        assert params[10] == "euro"

    def test_kur_zero_falls_back(self):
        """Kur=0 senaryosu: fiyat_usd = fiyat (ham)."""
        extracted = self._make_extracted(fiyat=200.0, para_birimi=ParaBirimi.TRY)
        match_results = {
            "tedarikci": self._match(1, entity_type=EntityType.TEDARIKCI),
            "hammadde": self._match(2, entity_type=EntityType.HAMMADDE),
        }
        captured, fake = self._capture_insert_tuple()

        with patch.object(writer, "_fetch_kur", return_value=(0.0, 0.0)), \
             patch.object(writer, "_get_next_fid", return_value=99999), \
             patch.object(writer, "_get_erp_firma_id", return_value="1"), \
             patch.object(writer, "execute_insert", side_effect=fake):
            writer.write_to_erp_fiyat_alma(extracted, match_results, 1)

        params = captured["params"]
        assert params[9] == 200.0  # ham TL olduğu gibi yazıldı
        assert params[-1] == 0.0  # usd_kur

    def test_none_fiyat_no_kur_fetch(self):
        """fiyat=None ise kur çekilmez."""
        extracted = self._make_extracted(fiyat=None, para_birimi=None)
        match_results = {
            "tedarikci": self._match(1, entity_type=EntityType.TEDARIKCI),
            "hammadde": self._match(2, entity_type=EntityType.HAMMADDE),
        }
        _, fake = self._capture_insert_tuple()

        with patch.object(writer, "_fetch_kur") as mock_kur, \
             patch.object(writer, "_get_next_fid", return_value=99999), \
             patch.object(writer, "_get_erp_firma_id", return_value="1"), \
             patch.object(writer, "execute_insert", side_effect=fake):
            writer.write_to_erp_fiyat_alma(extracted, match_results, 1)

        mock_kur.assert_not_called()

    def test_sender_isim_writes_to_both_erp_sender_fields(self):
        """Staging'deki insan okunur isim iki ERP gönderici alanına yazılır."""
        extracted = self._make_extracted()
        match_results = {
            "tedarikci": self._match(1, entity_type=EntityType.TEDARIKCI),
            "hammadde": self._match(2, entity_type=EntityType.HAMMADDE),
        }
        captured, fake = self._capture_insert_tuple()

        with patch.object(writer, "_fetch_kur", return_value=(47.0, 54.0)), \
             patch.object(writer, "_get_next_fid", return_value=99999), \
             patch.object(writer, "_get_erp_firma_id", return_value="1"), \
             patch.object(
                 writer,
                 "fetch_one",
                 return_value={"sender_name": "SATIŞ OĞUZHAN", "instance_id": "listener"},
             ), \
             patch.object(writer, "execute_insert", side_effect=fake):
            writer.write_to_erp_fiyat_alma(extracted, match_results, 1)

        params = captured["params"]
        # ayol eklendi → sender alanları 19:21'den 20:22'ye kaydı
        assert params[20:22] == ("SATIŞ OĞUZHAN", "SATIŞ OĞUZHAN")


class TestSatinAlindiVeAyol:
    """satin_alindi ve ayol kolonlarının duruma göre doğru yazılması."""

    def _extracted(self, durum: DurumTipi) -> HammaddeMesaji:
        return HammaddeMesaji(
            durum=durum,
            fiyat=1.50,
            para_birimi=ParaBirimi.USD,
            birim="kg",
            alinan_miktar=220.0,
            alinan_adet=4,
        )

    def _capture(self):
        captured = {}

        def fake_execute(sql, params):
            if "INSERT INTO ERP.fiyat_alma (" in sql:
                captured["params"] = params
            return 12345

        return captured, fake_execute

    def _patches(self):
        return [
            patch.object(writer, "_fetch_kur", return_value=(47.0, 54.0)),
            patch.object(writer, "_get_next_fid", return_value=99999),
            patch.object(writer, "_get_erp_firma_id", return_value="1"),
        ]

    def _match_results(self):
        from src.matching.models import MatchAction, MatchResult

        return {
            "tedarikci": MatchResult(
                entity_type=EntityType.TEDARIKCI,
                extracted_text="x",
                extracted_text_normalized="x",
                action=MatchAction.AUTO_ACCEPT,
                confidence=1.0,
                matched_entity_id=11,
                matched_entity_name="Ted A",
            ),
            "hammadde": MatchResult(
                entity_type=EntityType.HAMMADDE,
                extracted_text="x",
                extracted_text_normalized="x",
                action=MatchAction.AUTO_ACCEPT,
                confidence=1.0,
                matched_entity_id=22,
                matched_entity_name="Ham A",
            ),
        }

    def test_alindi_sets_satin_alindi_1_ayol_0(self):
        """alindi → satin_alindi=1, ayol=0; stok girişi tetiklenir."""
        captured, fake = self._capture()
        with self._patches()[0], self._patches()[1], self._patches()[2], \
             patch.object(writer, "_stok_girisi_yap") as mock_stok, \
             patch.object(writer, "execute_insert", side_effect=fake):
            writer.write_to_erp_fiyat_alma(
                self._extracted(DurumTipi.ALINDI),
                self._match_results(),
                staging_message_id=1,
            )

        assert captured["params"][17] == "1"  # satin_alindi
        assert captured["params"][18] == "0"  # ayol
        mock_stok.assert_called_once()

    def test_alindi_yolda_sets_satin_alindi_1_ayol_1_no_stok(self):
        """alindi_yolda → satin_alindi=1, ayol=1; stok girişi YAPILMAZ."""
        captured, fake = self._capture()
        with self._patches()[0], self._patches()[1], self._patches()[2], \
             patch.object(writer, "_stok_girisi_yap") as mock_stok, \
             patch.object(writer, "execute_insert", side_effect=fake):
            writer.write_to_erp_fiyat_alma(
                self._extracted(DurumTipi.ALINDI_YOLDA),
                self._match_results(),
                staging_message_id=1,
            )

        assert captured["params"][17] == "1"  # satin_alindi
        assert captured["params"][18] == "1"  # ayol
        mock_stok.assert_not_called()

    def test_alinmadi_sets_satin_alindi_0_ayol_0(self):
        """alinmadi → satin_alindi=0, ayol=0; stok girişi yok."""
        extracted = HammaddeMesaji(
            durum=DurumTipi.ALINMADI,
            fiyat=1.50,
            para_birimi=ParaBirimi.USD,
            birim="kg",
        )
        captured, fake = self._capture()
        with self._patches()[0], self._patches()[1], self._patches()[2], \
             patch.object(writer, "_stok_girisi_yap") as mock_stok, \
             patch.object(writer, "execute_insert", side_effect=fake):
            writer.write_to_erp_fiyat_alma(
                extracted, self._match_results(), staging_message_id=1,
            )

        assert captured["params"][17] == "0"
        assert captured["params"][18] == "0"
        mock_stok.assert_not_called()

    def test_alindi_yolda_requires_miktar_adet(self):
        """alindi_yolda durumunda miktar/adet eksikse ValueError fırlatılır.

        Validasyon `write_to_erp` seviyesindedir (henüz INSERT yapılmadan önce),
        bu yüzden test public wrapper'ı çağırır.
        """
        from src.erp.writer import write_to_erp

        extracted = HammaddeMesaji(
            durum=DurumTipi.ALINDI_YOLDA,
            fiyat=1.50,
            para_birimi=ParaBirimi.USD,
            birim="kg",
            alinan_miktar=None,
            alinan_adet=None,
        )
        with patch.object(writer, "_fetch_kur", return_value=(47.0, 54.0)):
            with pytest.raises(ValueError, match="miktar/adet eksik"):
                write_to_erp(
                    extracted, self._match_results(), staging_message_id=1,
                )


class TestFiyatAlmaGonderim:
    """Fiyat kaydı oluşturulunca gönderim kuyruğuna eklenmesini test eder."""

    def _extracted(self) -> HammaddeMesaji:
        return HammaddeMesaji(
            durum=DurumTipi.ALINMADI,
            fiyat=1.50,
            para_birimi=ParaBirimi.USD,
            birim="kg",
        )

    def _match_results(self):
        from src.matching.models import MatchAction, MatchResult

        def match(entity_id: int, entity_type: EntityType) -> MatchResult:
            return MatchResult(
                entity_type=entity_type,
                extracted_text="x",
                extracted_text_normalized="x",
                action=MatchAction.AUTO_ACCEPT,
                confidence=1.0,
                matched_entity_id=entity_id,
                matched_entity_name="Test",
            )

        return {
            "tedarikci": match(11, EntityType.TEDARIKCI),
            "hammadde": match(22, EntityType.HAMMADDE),
        }

    def test_successful_price_write_enqueues_pending_delivery(self):
        """Fiyat insert'inden sonra fid ve hammadde ile kuyruk kaydı yazılır."""
        inserts = []

        def capture_insert(sql, params):
            inserts.append((sql, params))
            return 1

        with patch.object(writer, "_fetch_kur", return_value=(47.0, 54.0)), \
             patch.object(writer, "_get_next_fid", return_value=99999), \
             patch.object(writer, "_get_erp_firma_id", return_value="1"), \
             patch.object(writer, "execute_insert", side_effect=capture_insert):
            writer.write_to_erp_fiyat_alma(self._extracted(), self._match_results(), 1)

        queue_sql, queue_params = inserts[1]
        assert "INSERT INTO ERP.fiyat_alma_gonderim" in queue_sql
        assert queue_params == (99999, 22, 0)

    def test_price_write_failure_does_not_enqueue_delivery(self):
        """Fiyat insert'i hata verirse gönderim insert'i denenmez."""
        with patch.object(writer, "_fetch_kur", return_value=(47.0, 54.0)), \
             patch.object(writer, "_get_next_fid", return_value=99999), \
             patch.object(writer, "_get_erp_firma_id", return_value="1"), \
             patch.object(writer, "execute_insert", side_effect=MySQLError("fiyat yazılamadı")) as insert:
            with pytest.raises(MySQLError):
                writer.write_to_erp_fiyat_alma(
                    self._extracted(), self._match_results(), 1,
                )

        assert insert.call_count == 1

    def test_delivery_failure_preserves_price_write(self, caplog):
        """Kuyruk hatası fiyat yazımını geri almaz ve uyarı loglar."""
        with patch.object(writer, "_fetch_kur", return_value=(47.0, 54.0)), \
             patch.object(writer, "_get_next_fid", return_value=99999), \
             patch.object(writer, "_get_erp_firma_id", return_value="1"), \
             patch.object(
                 writer,
                 "execute_insert",
                 side_effect=[1, MySQLError("kuyruk yazılamadı")],
             ) as insert:
            fid, _ = writer.write_to_erp_fiyat_alma(
                self._extracted(), self._match_results(), 1,
            )

        assert fid == 99999
        assert insert.call_count == 2
        assert "Fiyat gönderim kuyruğuna yazılamadı" in caplog.text


class TestStokGirisi:
    """Satın alınan miktarın ERP stok yan etkileri."""

    def test_kg_stok_insert_and_hareketler(self):
        inserts = []
        updates = []

        with patch.object(writer, "fetch_one", return_value=None), \
             patch.object(writer, "execute_insert", side_effect=lambda sql, params: inserts.append((sql, params)) or 1), \
             patch.object(writer, "execute_update", side_effect=lambda sql, params: updates.append((sql, params)) or 1):
            writer._stok_girisi_yap(2, 3, 4, 165.0, "kg", 7, writer.datetime.date(2026, 8, 4), 99)

        assert updates[0][1] == (4, 3)
        assert inserts[0][1] == (2, 660.0, 660.0, 660.0)
        assert inserts[1][1][1:4] == (99, 660.0, 2)
        assert inserts[2][1] == (2, writer.datetime.date(2026, 8, 4), 7, "fid:99", 660.0, 100, 99)

    def test_lt_uses_density_result(self):
        rows = iter([{"kg": 594.0}, {"urun_id": 2}])
        inserts = []
        updates = []

        with patch.object(writer, "fetch_one", side_effect=lambda *args: next(rows)), \
             patch.object(writer, "execute_insert", side_effect=lambda sql, params: inserts.append((sql, params)) or 1), \
             patch.object(writer, "execute_update", side_effect=lambda sql, params: updates.append((sql, params)) or 1):
            writer._stok_girisi_yap(2, None, 4, 165.0, "lt", 7, writer.datetime.date(2026, 8, 4), 99)

        assert updates[0][1] == (594.0, 594.0, 594.0, 2)
        assert inserts[0][1][2] == 594.0


# ---------- Yardımcılar ----------

def _mock_kur_response(usd: float, eur: float, status_code: int = 200):
    """httpx.Response benzeri mock — status_code + json()."""
    mock = _mock_kur_raw({"usd": {"0": str(usd)}, "eur": {"0": str(eur)}})
    return mock


def _mock_kur_raw(data: dict):
    """httpx.Response mock factory."""
    from unittest.mock import MagicMock

    response = MagicMock()
    response.status_code = 200
    response.json.return_value = data
    response.raise_for_status = MagicMock()
    return response
