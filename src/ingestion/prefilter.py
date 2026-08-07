"""Modül 2: Ön Filtre / Sınıflandırma (PRD §7).

Her mesajı LLM'e göndermek maliyetli ve gereksizdir. Bu modül, basit bir
anahtar kelime kontrolü ile mesajın fiyat/alım şablonu olup olmadığını
belirler. Şablon dışı mesajlar (sohbet, "tamamdır", "günaydın" vb.) LLM'e
gönderilmeden elenir, staging_messages'da 'ignored' olarak işaretlenir.
"""

import logging
import re

logger = logging.getLogger(__name__)

# Şablon anahtar kelimeleri — mesajda bunlardan en az MIN_MATCH adet
# geçiyorsa "fiyat mesajı" olarak kabul edilir.
# PRD §7: "Tedarikçi firma", "Ürün", "Fiyat", "Ambalaj" gibi en az 3 şablon anahtarı
_TEMPLATE_KEYWORDS: list[str] = [
    "tedarikçi firma",
    "tedarikci firma",
    "ürün",
    "urun",
    "fiyat",
    "ambalaj",
    "alındı",
    "alindi",
    "alındı yolda",
    "alindi yolda",
    "alınmadı",
    "alinmadi",
    "usd kg",
    "euro kg",
    "tl kg",
    "teslim yeri",
    "ödeme şekli",
    "odeme sekli",
    "geçerlilik",
    "gecerlilik",
    "müşteri",
    "musteri",
    "menşei",
    "mensei",
]

# Bir mesajın "fiyat mesajı" sayılması için kaç farklı keyword eşleşmeli
DEFAULT_MIN_MATCH: int = 3

# Checkbox karakteri (elden yazılmış veya kopyalanmış)
_CHECKBOX_CHARS = re.compile(r"[xX✓✔✗✘☑]")


def _count_keyword_matches(text: str) -> int:
    """Mesaj metninde şablon anahtar kelimelerinden kaç tanesinin geçtiğini say.

    Büyük/küçük harf duyarsız, tam kelime eşleşmesi aranır (alt kelime
    eşleşmesini önlemek için kelime sınırları kullanılır).

    Args:
        text: Ham mesaj metni.

    Returns:
        Eşleşen farklı keyword sayısı.
    """
    text_lower = text.lower()
    matched = set()

    for keyword in _TEMPLATE_KEYWORDS:
        # Kelime sınırları içinde ara (örn. "fiyat" "fiyatlandırma" ile eşleşmesin)
        pattern = re.compile(rf"\b{re.escape(keyword)}\b")
        if pattern.search(text_lower):
            matched.add(keyword)

    return len(matched)


def _has_checkbox_marker(text: str) -> bool:
    """Mesajda checkbox işareti (x, X, ✓ vb.) geçiyor mu?

    Şablon mesajlarında "Alındı: x", "Usd kg: x" gibi işaretler bulunur.
    Bu, sohbet mesajlarından ayırt etmek için ek bir sinyaldir.
    """
    return bool(_CHECKBOX_CHARS.search(text))


def classify_message(text: str, min_match: int = DEFAULT_MIN_MATCH) -> str:
    """Bir mesajın fiyat/alım mesajı olup olmadığını sınıflandır.

    PRD §7'deki ön filtre mantığı:
      - Anahtar kelime kontrolü: en az `min_match` farklı şablon anahtarı
        geçiyor mu? (örn. Tedarikçi firma, Ürün, Fiyat, Ambalaj)
      - Ek sinyal: checkbox işareti (x/✓) var mı?
      - Her iki koşul da sağlanıyorsa → 'pending' (LLM'e gönderilecek)
      - Değilse → 'ignored' (elenir)

    Args:
        text: Ham mesaj metni.
        min_match: Fiyat mesajı sayılması için gereken minimum keyword sayısı.

    Returns:
        'pending' veya 'ignored'
    """
    if not text or not text.strip():
        logger.debug("Boş mesaj -> ignored")
        return "ignored"

    keyword_count = _count_keyword_matches(text)
    has_checkbox = _has_checkbox_marker(text)

    logger.debug(
        "Ön filtre: text_len=%d keyword_match=%d has_checkbox=%s",
        len(text), keyword_count, has_checkbox,
    )

    # Karar: en az `min_match` keyword + checkbox işareti
    # (checkbox kontrolü, sohbet mesajlarının yanlışlıkla geçmesini önler)
    if keyword_count >= min_match and has_checkbox:
        logger.info(
            "Mesaj fiyat mesajı olarak sınıflandırıldı: "
            "keyword_match=%d has_checkbox=%s",
            keyword_count, has_checkbox,
        )
        return "pending"

    # İkinci bir tolerans: çok fazla keyword varsa (≥ 5), checkbox olmasa da
    # fiyat mesajı olabilir (örn. checkbox'lar silinmiş/kopyalanmamış olabilir)
    if keyword_count >= 5:
        logger.info(
            "Mesaj fiyat mesajı olarak sınıflandırıldı (yüksek keyword skoru): "
            "keyword_match=%d",
            keyword_count,
        )
        return "pending"

    logger.info(
        "Mesaj elendi (fiyat mesajı değil): keyword_match=%d has_checkbox=%s",
        keyword_count, has_checkbox,
    )
    return "ignored"


def prefilter_and_update(text: str, staging_id: int) -> str:
    """Ön filtreyi çalıştır ve staging_messages kaydını güncelle.

    Bu fonksiyon hem sınıflandırma yapar hem de sonucu veritabanına yazar.
    Pipeline içinde doğrudan kullanılmak üzere tasarlanmıştır.

    Args:
        text: Ham mesaj metni.
        staging_id: staging_messages tablosundaki kayıt ID'si.

    Returns:
        Sınıflandırma sonucu: 'pending' veya 'ignored'
    """
    from src.db.connection import execute_update

    result = classify_message(text)
    execute_update(
        "UPDATE staging_messages SET status = %s WHERE id = %s",
        (result, staging_id),
    )
    logger.debug(
        "Ön filtre sonucu kaydedildi: staging_id=%d status=%s",
        staging_id, result,
    )
    return result
