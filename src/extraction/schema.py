"""PRD §8.3: LLM çıktısı için Pydantic şemaları."""

from enum import Enum
from typing import Optional

from pydantic import BaseModel


class ParaBirimi(str, Enum):
    """Fiyatın para birimi."""
    USD = "USD"
    EUR = "EUR"
    TRY = "TRY"


class DurumTipi(str, Enum):
    """Mesajdaki alım durumu."""
    ALINDI = "alindi"                # satın alma gerçekleşti
    ALINDI_YOLDA = "alindi_yolda"    # satın alındı ama henüz yolda (irsaliye yok)
    ALINMADI = "alinmadi"            # sadece fiyat teklifi
    BELIRSIZ = "belirsiz"            # checkbox'lar boş/işaretsiz -> insan onayına düşer


class HammaddeMesaji(BaseModel):
    """LLM'den dönmesi beklenen yapılandırılmış mesaj şeması."""
    durum: DurumTipi
    tedarikci_firma_raw: Optional[str] = None
    alici_firma_raw: Optional[str] = None
    urun_raw: Optional[str] = None
    marka: Optional[str] = None
    mensei: Optional[str] = None           # "Yerli" / "İthal" vb.
    fiyat: Optional[float] = None
    para_birimi: Optional[ParaBirimi] = None
    # "kg" / "lt" / "adet" / "m3" — Usd/Euro/TL satırındaki birimden çıkarılır
    birim: Optional[str] = None
    kdv_haric: bool = True
    ambalaj_raw: Optional[str] = None
    ambalaj_kg: Optional[float] = None
    alinan_miktar: Optional[float] = None  # ambalaj başına alınan miktar
    alinan_adet: Optional[int] = None      # alınan ambalaj adedi
    teslim_yeri: Optional[str] = None
    odeme_sekli: Optional[str] = None
    fiyat_gecerlilik_gun: Optional[int] = None
    musteri_adi_raw: Optional[str] = None
    belirsiz_alanlar: list[str] = []   # LLM'in emin olamadığı alanların listesi
