"""Modül 2: Ön Filtre / Sınıflandırma testleri.

PRD §7'deki ön filtre mantığının doğru çalıştığını doğrular.
"""

import pytest

from src.ingestion.prefilter import (
    DEFAULT_MIN_MATCH,
    _count_keyword_matches,
    _has_checkbox_marker,
    classify_message,
)


class TestCountKeywordMatches:
    """_count_keyword_matches birim testleri."""

    def test_tam_sablon_mesaji(self):
        """Tam şablon mesajı — tüm keyword'ler geçmeli."""
        text = (
            "Tedarikçi Firma: ZA-UX Kimya\n"
            "Ürün: Farma Gliserin\n"
            "Fiyat: 1,88\n"
            "Ambalaj: IBC\n"
            "Alındı: x\n"
            "Usd kg: x"
        )
        count = _count_keyword_matches(text)
        assert count >= DEFAULT_MIN_MATCH

    def test_sohbet_mesaji(self):
        """Sohbet mesajı — hiç keyword eşleşmemeli."""
        text = "Günaydın arkadaşlar, bugünkü toplantı saat kaçta?"
        assert _count_keyword_matches(text) == 0

    def test_tekil_yanit(self):
        """Tek kelimelik yanıt — keyword eşleşmesi olmamalı."""
        assert _count_keyword_matches("Tamamdır") == 0
        assert _count_keyword_matches("Ok") == 0
        assert _count_keyword_matches("Teşekkürler") == 0

    def test_buyuk_kucuk_harf_duyarsiz(self):
        """Büyük/küçük harf duyarsız çalışmalı."""
        # Not: İ (büyük noktalı I) Python default locale'de
        # lower() ile i+combining dot'a dönüşür; burada I (noktasız)
        # kullanıyoruz çünkü normalize işlemi keyword listesinde zaten
        # ASCII karşılıklarıyla yapılıyor.
        text = "TEDARIKCI FIRMA: Test\nURUN: Test\nFIYAT: 1.00"
        assert _count_keyword_matches(text) >= 3

    def test_alt_kelime_eslesmez(self):
        """Alt kelime eşleşmesi olmamalı (örn. 'fiyat' 'fiyatlandırma' ile eşleşmemeli)."""
        text = "Bugün fiyatlandırma toplantısı yapılacak."
        # "fiyat" kelimesi "fiyatlandırma" içinde geçse bile \b sınırı nedeniyle eşleşmez
        count = _count_keyword_matches(text)
        assert count == 0

    def test_turkce_karakter_alternatifleri(self):
        """Türkçe karakter alternatifleri de eşleşmeli."""
        text = "tedarikci firma: Test\nurun: Test\nfiyat: 1.00"
        assert _count_keyword_matches(text) >= 3


class TestHasCheckboxMarker:
    """_has_checkbox_marker birim testleri."""

    @pytest.mark.parametrize("marker", ["x", "X", "✓", "✔", "✗", "✘", "☑"])
    def test_checkbox_varken(self, marker):
        """Checkbox işareti varsa True dönmeli."""
        text = f"Alındı: {marker}"
        assert _has_checkbox_marker(text)

    def test_checkbox_yokken(self):
        """Checkbox işareti yoksa False dönmeli."""
        text = "Bu bir sohbet mesajıdır."
        assert not _has_checkbox_marker(text)

    def test_bos_metin(self):
        """Boş metinde False dönmeli."""
        assert not _has_checkbox_marker("")


class TestClassifyMessage:
    """classify_message fonksiyonu entegrasyon testleri."""

    def test_tam_sablon_pending(self):
        """Tam şablon mesajı 'pending' dönmeli."""
        text = (
            "Tedarikçi Firma: ZA-UX Kimya\n"
            "Ürün: Farma Gliserin\n"
            "Fiyat: 1,88\n"
            "Ambalaj: IBC\n"
            "Alındı: x\n"
            "Usd kg: x"
        )
        assert classify_message(text) == "pending"

    def test_eksik_keyword_ignored(self):
        """Yetersiz keyword → 'ignored'."""
        text = "Fiyat: 1,88 (sohbet mesajı, keyword yok)"
        assert classify_message(text) == "ignored"

    def test_sohbet_ignored(self):
        """Sohbet mesajı → 'ignored'."""
        assert classify_message("Günaydın") == "ignored"
        assert classify_message("Tamamdır") == "ignored"
        assert classify_message("Teşekkür ederim") == "ignored"

    def test_yuksek_keyword_toleransi(self):
        """5+ keyword varsa checkbox olmasa da 'pending' dönmeli."""
        text = (
            "Tedarikçi Firma: Test\n"
            "Ürün: Test\n"
            "Fiyat: 1,00\n"
            "Ambalaj: Test\n"
            "Teslim Yeri: Istanbul\n"
            "Ödeme Şekli: Peşin"
        )
        assert classify_message(text) == "pending"

    def test_bos_mesaj_ignored(self):
        """Boş mesaj → 'ignored'."""
        assert classify_message("") == "ignored"
        assert classify_message("   ") == "ignored"
        assert classify_message("\n\n") == "ignored"

    def test_min_match_ozellestirilebilir(self):
        """min_match parametresi özelleştirilebilmeli."""
        text = "Tedarikçi Firma: Test\nÜrün: Test\nFiyat: 1,00"
        # 3 keyword + checkbox yok → varsayılan 3 eşik değerinde pending
        # (checkbox sinyali yoksa 5+ gerekir)
        # 3 keyword var ama checkbox yok → 5+ koşulu sağlanmaz → ignored
        assert classify_message(text, min_match=4) == "ignored"
        assert classify_message(text, min_match=3) == "ignored"  # checkbox yok

    def test_gercek_mesaj_ornekleri(self):
        """Gerçekçi mesaj örnekleri."""
        # PRD'deki Örnek #1 gibi bir mesaj
        ornek1 = (
            "Tedarikçi firma: ZA-UX Kimya\n"
            "Alıcı firma: Kendi Firmamız\n"
            "Ürün: Farma Gliserin\n"
            "Marka: Emery\n"
            "Menşei: İtalya\n"
            "Fiyat: 1,88\n"
            "Usd kg: x\n"
            "Euro kg:\n"
            "TL kg:\n"
            "Kdv Hariç: x\n"
            "Alındı:\n"
            "Alınmadı: x\n"
            "Ambalaj: IBC\n"
            "Ambalaj kg: 1000\n"
            "Teslim yeri: Ankara Depo\n"
            "Ödeme şekli: 45 gün\n"
            "Fiyat geçerlilik gün: 7\n"
            "Müşteri: Mustafa Konya için alındı"
        )
        assert classify_message(ornek1) == "pending"

        # Şablon dışı sohbet
        assert classify_message("Tamam ben hallederim.") == "ignored"
        assert classify_message("Yarın saat 10'da toplantı var.") == "ignored"


class TestPrefilterEdgeCases:
    """Edge case'ler."""

    def test_url_icerikli_mesaj(self):
        """URL içeren mesajlar şablon değilse ignored olmalı."""
        text = "https://example.com/resmi"
        assert classify_message(text) == "ignored"

    def test_karisik_icerik(self):
        """Kısmen keyword içeren ama yetersiz mesajlar ignored olmalı."""
        text = "Fiyat konusunda anlaştık mı?"
        assert classify_message(text) == "ignored"

    def test_sadece_checkbox(self):
        """Sadece checkbox işareti olan mesaj ignored olmalı (keyword yok)."""
        text = "x"
        assert classify_message(text) == "ignored"
