"""Türkçe karakter + ayraç normalizasyonu.

PRD §9.1 Adım 1: Hem gelen metni hem DB'deki isimleri aynı fonksiyonla normalize edin.
"""

import re
import unicodedata

# Türkçe karakter eşleme tablosu (büyük/küçük hassasiyeti olmadan)
_TR_MAP = str.maketrans(
    {
        "İ": "i",
        "ı": "i",
        "I": "i",
        "Ş": "s",
        "ş": "s",
        "Ç": "c",
        "ç": "c",
        "Ğ": "g",
        "ğ": "g",
        "Ü": "u",
        "ü": "u",
        "Ö": "o",
        "ö": "o",
    }
)

# Normalizasyon sırasında kaldırılacak ayraç karakterleri.
# Ayrı bir set'te tanımlı; re.compile'da tek karakter sınıfında birleşir.
_AYRAC_CHARS = (
    r"\s"     # whitespace (space, tab, newline)
    r"\-"     # tire/isare
    r"\/"     # slash
    r"\."     # nokta
    r"\,"     # virgul
    r"\:"     # iki nokta
    r"\;"     # noktali virgul
    r"\_"     # alt cizgi
    r"\{"     # kume parantez
    r"\}"
    r"\("
    r"\)"
    r"\["
    r"\]"
    r"\""     # cift tirnak
    r"\'"     # tek tirnak
    r"\&"     # ve isareti
    r"\%"     # yuzde
    r"\–"     # uzun tire
    r"\—"     # em tire
    r"\u2013" # unicode en dash
    r"\u2014" # unicode em dash
)
_AYRAC_RE = re.compile(f"[{_AYRAC_CHARS}]+")

# ERP'de "pasif" sayılan entity isimlerinin normalize edilmiş başlangıç kalıpları.
# Eski/işlem dışı kayıtlar hiçbir eşleştirme katmanında (alias, fuzzy, LLM) aday olmamalı.
_EXCLUDED_PREFIXES = ("eski", "iptal")


def normalize(text: str) -> str:
    """Türkçe karakterleri sadeleştir, küçük harfe çevir, ayraçları kaldır.

    Adımlar:
        1. Türkçe karakterleri ASCII karşılıklarına çevir (İ→i, ı→i, ş→s, …)
        2. Kalan Unicode aksanları da sadeleştir (NFKD + strip combining marks)
        3. Boşluk, tire, nokta, virgül, parantez vb. tüm ayraçları kaldır
        4. Art arda birden çok ayraç varsa tek geçişte temizle

    Örnekler:
        >>> normalize("ZA-UX Kimya")
        'zauxkimya'
        >>> normalize("HİCRİ ERCİLİ")
        'hicriercili'
        >>> normalize("Farma Gliserin")
        'farmagliserin'
        >>> normalize("İstanbul")
        'istanbul'
        >>> normalize("Fosforik Asit %85 Teknik")
        'fosforikasit85teknik'
    """
    # 1. Türkçe karakter eşlemesi
    result = text.translate(_TR_MAP)

    # 2. Kalan Unicode aksanları sadeleştir (ör: é → e)
    nfkd = unicodedata.normalize("NFKD", result)
    result = "".join(c for c in nfkd if not unicodedata.combining(c))

    # 3. Küçük harfe çevir
    result = result.lower()

    # 4. Ayraçları kaldır
    result = _AYRAC_RE.sub("", result)

    return result


def _normalize_letters(text: str) -> str:
    """Türkçe karakter/aksan sadeleştir + küçük harfe çevir, ayraçları koru.

    `is_excluded_entity_name` kelime sınırı için ayraçları kullanır; bu yüzden
    ayraç temizleme adımı uygulanmaz.
    """
    result = text.translate(_TR_MAP)
    nfkd = unicodedata.normalize("NFKD", result)
    result = "".join(c for c in nfkd if not unicodedata.combining(c))
    return result.lower()


def is_excluded_entity_name(name: str) -> bool:
    """Entity adının eşleştirme dışı bırakılması gerekip gerekmediğini döndür.

    ERP'deki "ESKİ" veya "İPTAL" ile başlayan kayıtlar (ve Türkçe karakter /
    büyük-küçük harf / baştaki boşluk varyasyonları) hiçbir eşleştirme
    katmanında aday gösterilmemelidir. "Eskimo" gibi devamı farklı kelimeler
    bu kuralın dışındadır; eşleşme için başlangıçtaki "ESKİ/İPTAL" tam
    kelime olarak bitmeli (sınır: boşluk, ayraç, tire ya da string sonu).

    Args:
        name: ERP'den veya extraction'dan gelen ham veya normalize edilmiş isim.

    Returns:
        ``True`` eğer isim "eski" / "iptal" kelimesiyle başlıyorsa.
    """
    if not name:
        return False
    # Ayraçları koruyarak normalize et; sınır tespiti için önemli.
    name_norm = _normalize_letters(name).lstrip()
    for prefix in _EXCLUDED_PREFIXES:
        if name_norm == prefix:
            return True
        if name_norm.startswith(prefix):
            tail_char = name_norm[len(prefix):len(prefix) + 1]
            # Kelime sınırı: sonraki karakter harf/rakam değilse "eski" kelimesi tamam.
            if not tail_char or not tail_char.isalnum():
                return True
    return False
